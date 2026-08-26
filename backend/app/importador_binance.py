"""
Importador de historiales de Binance en .xlsx. Soporta DOS formatos y los
detecta automaticamente con solo leer los encabezados del archivo:

1) "Historial de ordenes de spot" (compras/ventas normales):
   Tiempo | Numero de pedido | Par | Tipo | Lado(BUY/SELL) | Precio de la orden |
   Cantidad de la orden | Tiempo | Ejecutado (ej "107IOTA") | Precio medio |
   Total de trading (ej "4.9969USDT") | Estado

2) "Historial de ordenes de Convert" (conversion directa moneda -> USDT,
   que es lo que usas para retirar montos pequeños que Binance no deja
   retirar/vender por debajo de cierto minimo):
   Tiempo | Billetera | Par | Tipo | Vender (ej "0.259 UNI") |
   Comprar (ej "1.15 USDT") | Precio | Precio inverso | Fecha actualizada | Estado

Cada conversion "Vender <MONEDA> -> Comprar USDT" se registra como una
VENTA de esa moneda (igual que si la hubieras vendido en el mercado normal),
para que el calculo de ganancia/perdida FIFO quede exactamente igual de
correcto sin importar si la operacion vino del mercado spot o de Convert.

Si algun dia conviertes AL REVES (ej. USDT -> alguna moneda), se registra
automaticamente como COMPRA de esa moneda.

Se genera un identificador unico por fila (orden_id_binance) para que
al volver a importar el mismo archivo (o uno que se solape) NUNCA se
dupliquen las operaciones.
"""
import re
import hashlib
import openpyxl
from decimal import Decimal
from datetime import datetime
from sqlalchemy.orm import Session

from .models import Operacion, TipoOperacion

NUM_UNIT_RE = re.compile(r"^([\d.,]+)\s*([A-Za-z]+)$")
STABLES = {"USDT", "USDC", "BUSD", "DAI", "FDUSD"}

# Monedas que Binance renombro: la cantidad/costo se combina bajo el nombre NUEVO
# para que el portafolio de una sola moneda quede correcto sin duplicar filas.
# TON paso a llamarse GRAM.
ALIAS_SYMBOLS = {
    "TON": "GRAM",
}


def _normalizar_symbol(symbol: str) -> str:
    symbol = (symbol or "").upper().strip()
    return ALIAS_SYMBOLS.get(symbol, symbol)


def _migrar_simbolos_renombrados(db: Session) -> int:
    """Actualiza operaciones ya guardadas que usen un symbol viejo (ej TON)
    para que queden bajo el symbol nuevo (ej GRAM) y todo el historico cuadre
    bajo una sola moneda. Se ejecuta cada vez que se importa un archivo."""
    total = 0
    for viejo, nuevo in ALIAS_SYMBOLS.items():
        ops = db.query(Operacion).filter(Operacion.symbol == viejo).all()
        for op in ops:
            op.symbol = nuevo
            total += 1
    if total:
        db.commit()
    return total


def _split_number_unit(texto: str):
    """'107IOTA' -> (107.0, 'IOTA')   '4.9969USDT' -> (4.9969, 'USDT')"""
    if texto is None:
        return None, None
    texto = str(texto).strip()
    m = NUM_UNIT_RE.match(texto)
    if not m:
        return None, None
    numero = float(m.group(1).replace(",", ""))
    unidad = m.group(2)
    return numero, unidad


def _importar_spot(ws, header_row_idx, headers, db: Session) -> dict:
    col = {name: idx for idx, name in enumerate(headers)}

    def get(row, name):
        idx = col.get(name)
        if idx is None or idx >= len(row):
            return None
        return row[idx]

    importadas, duplicadas, ignoradas = 0, 0, 0

    for row in ws.iter_rows(min_row=header_row_idx + 1, values_only=True):
        if row is None or all(v is None for v in row):
            continue
        estado = get(row, "Estado")
        if estado and str(estado).strip().lower() != "filled":
            ignoradas += 1
            continue

        par = get(row, "Par")
        lado = get(row, "Lado")
        orden_id = get(row, "Número de pedido") or get(row, "Numero de pedido") or get(row, "Order No.")
        tiempo = get(row, "Tiempo")
        ejecutado_txt = get(row, "Ejecutado²") or get(row, "Ejecutado")
        precio_medio = get(row, "Precio medio")
        total_txt = get(row, "Total de trading³") or get(row, "Total de trading")

        if not par or not lado:
            ignoradas += 1
            continue

        if orden_id is not None:
            existe = db.query(Operacion).filter(Operacion.orden_id_binance == str(orden_id)).first()
            if existe:
                duplicadas += 1
                continue

        cantidad, symbol_base = _split_number_unit(ejecutado_txt)
        total_usdt, moneda_cotizacion = _split_number_unit(total_txt)

        if cantidad is None or symbol_base is None:
            ignoradas += 1
            continue

        try:
            precio_unitario = float(precio_medio) if precio_medio not in (None, "", "0") else (
                (total_usdt / cantidad) if (total_usdt and cantidad) else 0.0
            )
        except (ValueError, TypeError):
            precio_unitario = (total_usdt / cantidad) if (total_usdt and cantidad) else 0.0

        try:
            fecha = tiempo if isinstance(tiempo, datetime) else datetime.strptime(str(tiempo), "%Y-%m-%d %H:%M:%S")
        except Exception:
            fecha = datetime.utcnow()

        tipo = TipoOperacion.COMPRA if str(lado).strip().upper() == "BUY" else TipoOperacion.VENTA

        op = Operacion(
            symbol=_normalizar_symbol(symbol_base),
            par=str(par),
            tipo=tipo,
            cantidad=Decimal(str(cantidad)),
            precio_usdt=Decimal(str(precio_unitario)),
            total_usdt=Decimal(str(total_usdt)) if total_usdt else Decimal(str(cantidad)) * Decimal(str(precio_unitario)),
            comision_usdt=Decimal("0"),
            fecha=fecha,
            origen="BINANCE_IMPORT",
            orden_id_binance=str(orden_id) if orden_id is not None else None,
            notas=f"Importado (spot). Par original: {par}",
        )
        db.add(op)
        importadas += 1

    db.commit()
    return {"importadas": importadas, "duplicadas_omitidas": duplicadas, "filas_ignoradas": ignoradas}


def _importar_convert(ws, header_row_idx, headers, db: Session) -> dict:
    """
    Historial de 'Convert' (conversion directa, ej. para retirar montos
    pequeños que Binance no deja retirar/vender en el mercado normal).

    Cada fila 'Vender X -> Comprar Y':
      - Si Y es una stablecoin (USDT/USDC/...) y X no lo es: es una VENTA de X.
      - Si X es una stablecoin y Y no lo es: es una COMPRA de Y.
      - Si ninguna de las dos es stablecoin (cripto contra cripto): se registran
        DOS movimientos (venta de X y compra de Y) usando el valor en USDT que
        reporta la columna 'Precio' para que el costo quede balanceado.
    """
    col = {name: idx for idx, name in enumerate(headers)}

    def get(row, name):
        idx = col.get(name)
        if idx is None or idx >= len(row):
            return None
        return row[idx]

    importadas, duplicadas, ignoradas = 0, 0, 0

    for row in ws.iter_rows(min_row=header_row_idx + 1, values_only=True):
        if row is None or all(v is None for v in row):
            continue
        estado = get(row, "Estado")
        if estado and str(estado).strip().lower() not in ("successful", "filled"):
            ignoradas += 1
            continue

        tiempo = get(row, "Tiempo")
        vender_txt = get(row, "Vender")
        comprar_txt = get(row, "Comprar")
        precio_txt = get(row, "Precio")  # ej "1 UNI=4.48392 USDT"
        par = get(row, "Par")

        vender_cant, vender_sym = _split_number_unit(vender_txt)
        comprar_cant, comprar_sym = _split_number_unit(comprar_txt)

        if vender_cant is None or comprar_cant is None:
            ignoradas += 1
            continue

        try:
            fecha = tiempo if isinstance(tiempo, datetime) else datetime.strptime(str(tiempo), "%Y-%m-%d %H:%M:%S")
        except Exception:
            fecha = datetime.utcnow()

        # id unico por fila (Convert no trae numero de orden)
        firma = f"CONVERT|{tiempo}|{vender_txt}|{comprar_txt}"
        orden_id = "CV-" + hashlib.sha1(firma.encode("utf-8")).hexdigest()[:16]
        existe = db.query(Operacion).filter(Operacion.orden_id_binance == orden_id).first()
        if existe:
            duplicadas += 1
            continue

        vender_sym_n = _normalizar_symbol(vender_sym)
        comprar_sym_n = _normalizar_symbol(comprar_sym)

        # Intentar sacar el precio de referencia en USDT desde la columna "Precio"
        precio_ref_usdt = None
        if precio_txt:
            m = re.match(r"1\s+([A-Za-z]+)\s*=\s*([\d.,]+)\s*([A-Za-z]+)", str(precio_txt).strip())
            if m:
                base_p, valor_p, cotiz_p = m.group(1).upper(), float(m.group(2).replace(",", "")), m.group(3).upper()
                if cotiz_p in STABLES:
                    precio_ref_usdt = {base_p: valor_p}

        if comprar_sym in STABLES and vender_sym not in STABLES:
            # VENTA de vender_sym
            total_usdt = comprar_cant
            precio_unit = total_usdt / vender_cant if vender_cant else 0
            op = Operacion(
                symbol=vender_sym_n, par=par or f"{vender_sym}{comprar_sym}", tipo=TipoOperacion.VENTA,
                cantidad=Decimal(str(vender_cant)), precio_usdt=Decimal(str(precio_unit)),
                total_usdt=Decimal(str(total_usdt)), comision_usdt=Decimal("0"), fecha=fecha,
                origen="BINANCE_IMPORT", orden_id_binance=orden_id,
                notas="Importado desde Convert (retiro/venta de montos pequeños).",
            )
            db.add(op)
            importadas += 1

        elif vender_sym in STABLES and comprar_sym not in STABLES:
            # COMPRA de comprar_sym
            total_usdt = vender_cant
            precio_unit = total_usdt / comprar_cant if comprar_cant else 0
            op = Operacion(
                symbol=comprar_sym_n, par=par or f"{comprar_sym}{vender_sym}", tipo=TipoOperacion.COMPRA,
                cantidad=Decimal(str(comprar_cant)), precio_usdt=Decimal(str(precio_unit)),
                total_usdt=Decimal(str(total_usdt)), comision_usdt=Decimal("0"), fecha=fecha,
                origen="BINANCE_IMPORT", orden_id_binance=orden_id,
                notas="Importado desde Convert.",
            )
            db.add(op)
            importadas += 1

        else:
            # Cripto contra cripto: dos movimientos, valorados en USDT si se pudo leer el precio de referencia.
            valor_usdt = None
            if precio_ref_usdt and vender_sym.upper() in precio_ref_usdt:
                valor_usdt = precio_ref_usdt[vender_sym.upper()] * vender_cant
            elif precio_ref_usdt and comprar_sym.upper() in precio_ref_usdt:
                valor_usdt = precio_ref_usdt[comprar_sym.upper()] * comprar_cant

            venta = Operacion(
                symbol=vender_sym_n, par=par or f"{vender_sym}{comprar_sym}", tipo=TipoOperacion.VENTA,
                cantidad=Decimal(str(vender_cant)),
                precio_usdt=Decimal(str((valor_usdt / vender_cant) if valor_usdt else 0)),
                total_usdt=Decimal(str(valor_usdt or 0)), comision_usdt=Decimal("0"), fecha=fecha,
                origen="BINANCE_IMPORT", orden_id_binance=orden_id + "-V",
                notas="Importado desde Convert (cripto contra cripto).",
            )
            compra = Operacion(
                symbol=comprar_sym_n, par=par or f"{comprar_sym}{vender_sym}", tipo=TipoOperacion.COMPRA,
                cantidad=Decimal(str(comprar_cant)),
                precio_usdt=Decimal(str((valor_usdt / comprar_cant) if valor_usdt else 0)),
                total_usdt=Decimal(str(valor_usdt or 0)), comision_usdt=Decimal("0"), fecha=fecha,
                origen="BINANCE_IMPORT", orden_id_binance=orden_id + "-C",
                notas="Importado desde Convert (cripto contra cripto).",
            )
            db.add(venta)
            db.add(compra)
            importadas += 2

    db.commit()
    return {"importadas": importadas, "duplicadas_omitidas": duplicadas, "filas_ignoradas": ignoradas}


def importar_binance_xlsx(path: str, db: Session) -> dict:
    wb = openpyxl.load_workbook(path, data_only=True)
    ws = wb.active

    # Detectar automaticamente que tipo de archivo es leyendo la fila de encabezados
    header_row_idx = None
    headers = []
    formato = None
    for i, row in enumerate(ws.iter_rows(values_only=True), start=1):
        valores = [str(v).strip() if v is not None else "" for v in row]
        if "Par" in valores and ("Lado" in valores or "Side" in valores):
            header_row_idx, headers, formato = i, valores, "SPOT"
            break
        if "Vender" in valores and "Comprar" in valores:
            header_row_idx, headers, formato = i, valores, "CONVERT"
            break

    if header_row_idx is None:
        return {"ok": False, "error": "No se reconoce el formato del archivo. Debe ser el 'Historial de ordenes de spot' o el 'Historial de ordenes de Convert' exportado desde Binance."}

    migradas = _migrar_simbolos_renombrados(db)

    if formato == "SPOT":
        resultado = _importar_spot(ws, header_row_idx, headers, db)
    else:
        resultado = _importar_convert(ws, header_row_idx, headers, db)

    return {
        "ok": True,
        "formato_detectado": formato,
        "simbolos_migrados_por_renombre": migradas,
        **resultado,
    }
