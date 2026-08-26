"""
CRM de Criptomonedas - API principal
=====================================
Backend en FastAPI + SQLite. Expone todo lo necesario para el frontend React:

- Registrar operaciones (compra/venta/deposito/retiro) manualmente
- Importar historial de ordenes de Binance (.xlsx)
- Portafolio calculado con FIFO (invertido, cantidad, PnL realizado y no realizado)
- Precios en vivo desde la API PUBLICA de Binance
- PnL diario (para el grafico de ganancias/perdidas por dia, todas las monedas)
- Reportes por rango de fechas (hasta 6 meses o el rango que se pida)
"""
import os
import shutil
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Optional

from fastapi import FastAPI, Depends, HTTPException, UploadFile, File
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from sqlalchemy.orm import Session

from .models import init_db, get_db, Operacion, TipoOperacion, BicicletaOperacion
from . import calculos
from . import binance_client
from .importador_binance import importar_binance_xlsx

app = FastAPI(title="CRM Cripto", description="Portafolio de inversiones cripto", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

init_db()

UPLOAD_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "uploads")
os.makedirs(UPLOAD_DIR, exist_ok=True)


# ---------- Esquemas ----------
class OperacionIn(BaseModel):
    symbol: str
    tipo: TipoOperacion
    cantidad: float
    precio_usdt: float
    comision_usdt: float = 0.0
    fecha: Optional[datetime] = None
    notas: Optional[str] = None


class BicicletaIn(BaseModel):
    compra: float
    venta: float
    tasa_dia: float
    fecha: Optional[datetime] = None
    notas: Optional[str] = None


# ---------- Helpers ----------
def _simbolos_en_uso(db: Session):
    filas = db.query(Operacion.symbol).distinct().all()
    return [f[0] for f in filas]


def _precios_actuales(db: Session) -> dict:
    simbolos = _simbolos_en_uso(db)
    if not simbolos:
        return {}
    return binance_client.obtener_precios_batch(simbolos)


# ---------- Endpoints: Operaciones ----------
@app.post("/api/operaciones")
def crear_operacion(payload: OperacionIn, db: Session = Depends(get_db)):
    total = Decimal(str(payload.cantidad)) * Decimal(str(payload.precio_usdt))
    op = Operacion(
        symbol=payload.symbol.upper().strip(),
        par=f"{payload.symbol.upper().strip()}USDT",
        tipo=payload.tipo,
        cantidad=Decimal(str(payload.cantidad)),
        precio_usdt=Decimal(str(payload.precio_usdt)),
        total_usdt=total,
        comision_usdt=Decimal(str(payload.comision_usdt)),
        fecha=payload.fecha or datetime.utcnow(),
        origen="MANUAL",
        notas=payload.notas,
    )
    db.add(op)
    db.commit()
    db.refresh(op)
    return {"ok": True, "id": op.id}


@app.get("/api/operaciones")
def listar_operaciones(symbol: Optional[str] = None, limite: int = 200, db: Session = Depends(get_db)):
    q = db.query(Operacion).order_by(Operacion.fecha.desc(), Operacion.id.desc())
    if symbol:
        q = q.filter(Operacion.symbol == symbol.upper())
    ops = q.limit(limite).all()
    return [
        {
            "id": o.id,
            "symbol": o.symbol,
            "par": o.par,
            "tipo": o.tipo.value if hasattr(o.tipo, "value") else o.tipo,
            "cantidad": float(o.cantidad),
            "precio_usdt": float(o.precio_usdt),
            "total_usdt": float(o.total_usdt),
            "comision_usdt": float(o.comision_usdt),
            "fecha": o.fecha.isoformat(),
            "origen": o.origen,
            "notas": o.notas,
        }
        for o in ops
    ]


@app.delete("/api/operaciones/{op_id}")
def borrar_operacion(op_id: int, db: Session = Depends(get_db)):
    op = db.query(Operacion).filter(Operacion.id == op_id).first()
    if not op:
        raise HTTPException(404, "Operacion no encontrada")
    db.delete(op)
    db.commit()
    return {"ok": True}


# ---------- Endpoints: Importar Binance ----------
@app.post("/api/importar/binance")
async def importar_binance(archivo: UploadFile = File(...), db: Session = Depends(get_db)):
    if not archivo.filename.lower().endswith((".xlsx", ".xls")):
        raise HTTPException(400, "El archivo debe ser .xlsx o .xls (exportado desde Binance)")
    destino = os.path.join(UPLOAD_DIR, archivo.filename)
    with open(destino, "wb") as f:
        shutil.copyfileobj(archivo.file, f)
    resultado = importar_binance_xlsx(destino, db)
    if not resultado.get("ok"):
        raise HTTPException(400, resultado.get("error", "Error al importar"))
    return resultado


# ---------- Endpoints: Portafolio ----------
@app.get("/api/portafolio")
def portafolio(db: Session = Depends(get_db)):
    precios = _precios_actuales(db)
    monedas = calculos.calcular_portafolio(db, precios)
    resumen = calculos.resumen_general(monedas)
    alertas = calculos.registrar_venta_supera_lotes_flag(db)
    return {
        "monedas": list(monedas.values()),
        "resumen": resumen,
        "alertas_datos_incompletos": alertas,
    }


@app.get("/api/precios/{symbol}")
def precio_moneda(symbol: str):
    precio = binance_client.obtener_precio(symbol)
    variacion = binance_client.obtener_variacion_24h(symbol)
    return {"symbol": symbol.upper(), "precio_usdt": precio, **variacion}


@app.get("/api/klines/{symbol}")
def klines_moneda(symbol: str, tf: str = "1M"):
    data = binance_client.obtener_klines(symbol, tf)
    return {"symbol": symbol.upper(), "data": data}


# ---------- Endpoints: Graficos / Reportes ----------
@app.get("/api/pnl-diario")
def pnl_diario(dias: int = 30, db: Session = Depends(get_db)):
    return calculos.pnl_diario(db, dias=dias)


@app.get("/api/reporte")
def reporte(desde: Optional[str] = None, hasta: Optional[str] = None, db: Session = Depends(get_db)):
    """
    Reporte por rango de fechas (por defecto ultimos 6 meses).
    Devuelve PnL realizado por moneda dentro del rango + serie diaria.
    """
    fecha_hasta = datetime.fromisoformat(hasta) if hasta else datetime.utcnow()
    fecha_desde = datetime.fromisoformat(desde) if desde else (fecha_hasta - timedelta(days=182))

    precios = _precios_actuales(db)
    portafolio_completo = calculos.calcular_portafolio(db, precios)

    ops_rango = (
        db.query(Operacion)
        .filter(Operacion.fecha >= fecha_desde, Operacion.fecha <= fecha_hasta)
        .order_by(Operacion.fecha.asc())
        .all()
    )

    invertido_en_rango = {}
    for o in ops_rango:
        if o.tipo in (TipoOperacion.COMPRA, TipoOperacion.DEPOSITO):
            invertido_en_rango[o.symbol] = invertido_en_rango.get(o.symbol, 0) + float(o.total_usdt)

    # Para el gráfico, pedimos un histórico largo y luego filtramos
    serie_diaria = calculos.pnl_diario(db, dias=400)
    serie_diaria = [d for d in serie_diaria if fecha_desde.strftime("%Y-%m-%d") <= d["fecha"] <= fecha_hasta.strftime("%Y-%m-%d")]

    resumen = calculos.resumen_general(portafolio_completo)

    return {
        "rango": {"desde": fecha_desde.isoformat(), "hasta": fecha_hasta.isoformat()},
        "resumen_actual": resumen,
        "por_moneda": list(portafolio_completo.values()),
        "invertido_en_rango_usdt": invertido_en_rango,
        "serie_diaria": serie_diaria,
        "total_operaciones_en_rango": len(ops_rango),
    }


@app.get("/api/health")
def health():
    return {"status": "ok"}


# ---------- Endpoints: Bicicleta (modulo independiente, no toca cripto) ----------
@app.post("/api/bicicleta")
def crear_bicicleta(payload: BicicletaIn, db: Session = Depends(get_db)):
    if payload.tasa_dia == 0:
        raise HTTPException(400, "La tasa del día no puede ser 0.")

    compra = Decimal(str(payload.compra))
    venta = Decimal(str(payload.venta))
    tasa = Decimal(str(payload.tasa_dia))

    ganancia = venta - compra
    ganancia_usd = ganancia / tasa

    op = BicicletaOperacion(
        compra=compra,
        venta=venta,
        tasa_dia=tasa,
        ganancia=ganancia,
        ganancia_usd=ganancia_usd,
        fecha=payload.fecha or datetime.utcnow(),
        notas=payload.notas,
    )
    db.add(op)
    db.commit()
    db.refresh(op)
    return {"ok": True, "id": op.id}


@app.get("/api/bicicleta")
def listar_bicicleta(limite: int = 300, db: Session = Depends(get_db)):
    ops = db.query(BicicletaOperacion).order_by(BicicletaOperacion.fecha.desc(), BicicletaOperacion.id.desc()).limit(limite).all()
    items = [
        {
            "id": o.id,
            "compra": float(o.compra),
            "venta": float(o.venta),
            "tasa_dia": float(o.tasa_dia),
            "ganancia": float(o.ganancia),
            "ganancia_usd": float(o.ganancia_usd),
            "fecha": o.fecha.isoformat(),
            "notas": o.notas,
        }
        for o in ops
    ]
    resumen = {
        "total_compra": round(sum(i["compra"] for i in items), 8),
        "total_venta": round(sum(i["venta"] for i in items), 8),
        "total_ganancia": round(sum(i["ganancia"] for i in items), 8),
        "total_ganancia_usd": round(sum(i["ganancia_usd"] for i in items), 8),
        "cantidad_operaciones": len(items),
    }
    return {"operaciones": items, "resumen": resumen}


@app.delete("/api/bicicleta/{op_id}")
def borrar_bicicleta(op_id: int, db: Session = Depends(get_db)):
    op = db.query(BicicletaOperacion).filter(BicicletaOperacion.id == op_id).first()
    if not op:
        raise HTTPException(404, "Operación no encontrada")
    db.delete(op)
    db.commit()
    return {"ok": True}