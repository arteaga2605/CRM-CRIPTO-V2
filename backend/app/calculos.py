"""
Motor de calculos financieros del portafolio.

TODO el "cerebro" numerico del sistema vive aqui, tal como pidio el usuario,
para que los calculos queden correctos y consistentes en un solo lugar.

Metodologia: FIFO (Primero en Entrar, Primero en Salir)
---------------------------------------------------------
Cada vez que compras/depositas una moneda, se crea un "lote" con su cantidad
y su precio de costo. Cuando vendes/retiras, se van consumiendo los lotes
mas antiguos primero. Esto permite calcular la ganancia/perdida REALIZADA
de cada venta comparando el precio de venta contra el costo real de ese lote.

Con esto podemos responder exactamente lo que el usuario pidio:
1. Cuanto tengo invertido en cada moneda   -> costo_base (lotes abiertos)
2. Cuanto voy ganando o perdiendo          -> PnL realizado + PnL no realizado
3. Cantidad que tengo en cada moneda       -> suma de cantidades restantes en lotes
4. Ganado/perdido por dia (todas las monedas) -> PnL realizado agrupado por fecha
5-8. Alimentan reportes y graficos

Precision: se usa Decimal con 8 posiciones decimales en todo el pipeline,
igual que trabaja Binance internamente, para evitar errores de redondeo.
"""
from decimal import Decimal, ROUND_DOWN
from collections import defaultdict, deque
from datetime import datetime
from sqlalchemy.orm import Session

from .models import Operacion, Moneda, TipoOperacion

Q8 = Decimal("0.00000001")


def q(value) -> Decimal:
    """Redondea a 8 decimales, como Binance."""
    if value is None:
        return Decimal("0")
    return Decimal(str(value)).quantize(Q8, rounding=ROUND_DOWN)


ENTRADAS = {TipoOperacion.COMPRA, TipoOperacion.DEPOSITO}
SALIDAS = {TipoOperacion.VENTA, TipoOperacion.RETIRO}


def calcular_portafolio(db: Session, precios_actuales: dict) -> dict:
    """
    Recorre TODAS las operaciones en orden cronologico y aplica FIFO
    por cada simbolo para determinar:
      - cantidad_actual
      - costo_base (lo invertido en lo que aun tienes = "cuanto tengo invertido")
      - costo_promedio
      - pnl_realizado (ganancia/perdida ya materializada en ventas)
      - pnl_no_realizado (ganancia/perdida "en papel" segun precio actual)

    precios_actuales: dict symbol -> precio_usdt actual (Decimal o float)
    """
    ops = db.query(Operacion).order_by(Operacion.fecha.asc(), Operacion.id.asc()).all()

    lotes = defaultdict(deque)          # symbol -> deque[[cantidad, precio_unitario]]
    pnl_realizado = defaultdict(Decimal)
    total_invertido_historico = defaultdict(Decimal)  # suma de todas las entradas historicas
    total_comisiones = defaultdict(Decimal)

    for op in ops:
        sym = op.symbol.upper()
        cantidad = q(op.cantidad)
        precio = q(op.precio_usdt)
        comision = q(op.comision_usdt)
        total_comisiones[sym] += comision

        if op.tipo in ENTRADAS:
            if cantidad > 0:
                lotes[sym].append([cantidad, precio])
            total_invertido_historico[sym] += q(op.total_usdt)

        elif op.tipo in SALIDAS:
            restante = cantidad
            ingreso_venta = q(op.total_usdt) if op.total_usdt else (cantidad * precio)
            costo_de_lo_vendido = Decimal("0")

            cola = lotes[sym]
            while restante > 0 and cola:
                lote_cant, lote_precio = cola[0]
                usar = min(lote_cant, restante)
                costo_de_lo_vendido += usar * lote_precio
                lote_cant -= usar
                restante -= usar
                if lote_cant <= 0:
                    cola.popleft()
                else:
                    cola[0][0] = lote_cant

            if restante > 0:
                # Se vendio mas de lo que hay registrado como comprado
                # (ej. datos historicos incompletos). Se asume costo 0 para el excedente
                # y se deja constancia para que el usuario lo revise.
                costo_de_lo_vendido += 0

            pnl_realizado[sym] += (ingreso_venta - costo_de_lo_vendido) - comision

    resultado = {}
    simbolos = set(lotes.keys()) | set(pnl_realizado.keys()) | set(total_invertido_historico.keys())

    for sym in sorted(simbolos):
        cola = lotes[sym]
        cantidad_actual = sum((c for c, p in cola), Decimal("0"))
        costo_base = sum((c * p for c, p in cola), Decimal("0"))
        costo_promedio = (costo_base / cantidad_actual) if cantidad_actual > 0 else Decimal("0")

        precio_actual = Decimal(str(precios_actuales.get(sym, 0) or 0))
        valor_actual = cantidad_actual * precio_actual
        pnl_no_realizado = valor_actual - costo_base

        if cantidad_actual <= Decimal("0.00000001") and costo_base == 0 and pnl_realizado[sym] == 0:
            continue

        resultado[sym] = {
            "symbol": sym,
            "cantidad_actual": float(q(cantidad_actual)),
            "costo_base_usdt": float(q(costo_base)),
            "costo_promedio_usdt": float(q(costo_promedio)),
            "precio_actual_usdt": float(q(precio_actual)),
            "valor_actual_usdt": float(q(valor_actual)),
            "pnl_no_realizado_usdt": float(q(pnl_no_realizado)),
            "pnl_no_realizado_pct": float(q((pnl_no_realizado / costo_base * 100))) if costo_base > 0 else 0.0,
            "pnl_realizado_usdt": float(q(pnl_realizado[sym])),
            "total_invertido_historico_usdt": float(q(total_invertido_historico[sym])),
            "comisiones_usdt": float(q(total_comisiones[sym])),
        }

    return resultado


def resumen_general(portafolio: dict) -> dict:
    """Totales globales de la compañia/portafolio."""
    invertido_actual = sum(m["costo_base_usdt"] for m in portafolio.values())
    valor_actual = sum(m["valor_actual_usdt"] for m in portafolio.values())
    pnl_no_realizado = sum(m["pnl_no_realizado_usdt"] for m in portafolio.values())
    pnl_realizado = sum(m["pnl_realizado_usdt"] for m in portafolio.values())
    comisiones = sum(m["comisiones_usdt"] for m in portafolio.values())

    return {
        "total_invertido_actual_usdt": round(invertido_actual, 8),
        "valor_actual_portafolio_usdt": round(valor_actual, 8),
        "pnl_no_realizado_usdt": round(pnl_no_realizado, 8),
        "pnl_realizado_usdt": round(pnl_realizado, 8),
        "pnl_total_usdt": round(pnl_no_realizado + pnl_realizado, 8),
        "comisiones_totales_usdt": round(comisiones, 8),
        "cantidad_monedas": len(portafolio),
    }


def pnl_diario(db: Session, dias: int = 30) -> list:
    """
    Ganancia/perdida REALIZADA por dia, sumando TODAS las monedas.
    Se recalcula FIFO en orden cronologico igual que calcular_portafolio,
    pero se acumula el resultado de cada venta agrupado por fecha (dia).
    """
    ops = db.query(Operacion).order_by(Operacion.fecha.asc(), Operacion.id.asc()).all()
    lotes = defaultdict(deque)
    pnl_por_dia = defaultdict(Decimal)
    invertido_por_dia = defaultdict(Decimal)

    for op in ops:
        sym = op.symbol.upper()
        cantidad = q(op.cantidad)
        precio = q(op.precio_usdt)
        comision = q(op.comision_usdt)
        dia = op.fecha.strftime("%Y-%m-%d")

        if op.tipo in ENTRADAS:
            if cantidad > 0:
                lotes[sym].append([cantidad, precio])
            invertido_por_dia[dia] += q(op.total_usdt)

        elif op.tipo in SALIDAS:
            restante = cantidad
            ingreso_venta = q(op.total_usdt) if op.total_usdt else (cantidad * precio)
            costo_de_lo_vendido = Decimal("0")
            cola = lotes[sym]
            while restante > 0 and cola:
                lote_cant, lote_precio = cola[0]
                usar = min(lote_cant, restante)
                costo_de_lo_vendido += usar * lote_precio
                lote_cant -= usar
                restante -= usar
                if lote_cant <= 0:
                    cola.popleft()
                else:
                    cola[0][0] = lote_cant
            pnl_por_dia[dia] += (ingreso_venta - costo_de_lo_vendido) - comision

    dias_todos = sorted(set(list(pnl_por_dia.keys()) + list(invertido_por_dia.keys())))
    salida = []
    for d in dias_todos[-dias:]:
        salida.append({
            "fecha": d,
            "pnl_realizado_usdt": float(q(pnl_por_dia.get(d, Decimal("0")))),
            "invertido_usdt": float(q(invertido_por_dia.get(d, Decimal("0")))),
        })
    return salida


def registrar_venta_supera_lotes_flag(db: Session) -> list:
    """Devuelve lista de simbolos donde se vendio/retiro mas de lo comprado/depositado
    (para avisar al usuario que revise datos historicos incompletos)."""
    ops = db.query(Operacion).order_by(Operacion.fecha.asc(), Operacion.id.asc()).all()
    saldo = defaultdict(Decimal)
    alertas = set()
    for op in ops:
        sym = op.symbol.upper()
        cantidad = q(op.cantidad)
        if op.tipo in ENTRADAS:
            saldo[sym] += cantidad
        elif op.tipo in SALIDAS:
            saldo[sym] -= cantidad
            if saldo[sym] < 0:
                alertas.add(sym)
    return sorted(alertas)
