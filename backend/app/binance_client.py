"""
Cliente para la API PUBLICA de Binance (no requiere API Key).
Se usa solo para traer precios de mercado en tiempo real y datos históricos (klines).
"""
import httpx

BASE_URL = "https://api.binance.com"


def obtener_precio(symbol: str) -> float:
    """Precio actual de SYMBOLUSDT. Si symbol ya es USDT/stable, devuelve 1."""
    symbol = symbol.upper()
    if symbol in ("USDT", "USDC", "BUSD", "DAI", "FDUSD"):
        return 1.0
    try:
        r = httpx.get(f"{BASE_URL}/api/v3/ticker/price", params={"symbol": f"{symbol}USDT"}, timeout=8)
        if r.status_code == 200:
            return float(r.json()["price"])
    except Exception:
        pass
    return 0.0


def obtener_precios_batch(symbols: list) -> dict:
    """Trae TODOS los precios de Binance en una sola llamada y filtra los que necesitamos.
    Mucho mas eficiente que pedir uno por uno."""
    symbols = [s.upper() for s in symbols]
    resultado = {s: (1.0 if s in ("USDT", "USDC", "BUSD", "DAI", "FDUSD") else 0.0) for s in symbols}
    pares_buscados = {f"{s}USDT": s for s in symbols if s not in ("USDT", "USDC", "BUSD", "DAI", "FDUSD")}
    if not pares_buscados:
        return resultado
    try:
        r = httpx.get(f"{BASE_URL}/api/v3/ticker/price", timeout=15)
        if r.status_code == 200:
            for item in r.json():
                par = item.get("symbol")
                if par in pares_buscados:
                    resultado[pares_buscados[par]] = float(item["price"])
    except Exception:
        pass
    return resultado


def obtener_variacion_24h(symbol: str) -> dict:
    """Cambio porcentual en 24h para una moneda."""
    symbol = symbol.upper()
    try:
        r = httpx.get(f"{BASE_URL}/api/v3/ticker/24hr", params={"symbol": f"{symbol}USDT"}, timeout=8)
        if r.status_code == 200:
            d = r.json()
            return {
                "cambio_pct_24h": float(d.get("priceChangePercent", 0)),
                "maximo_24h": float(d.get("highPrice", 0)),
                "minimo_24h": float(d.get("lowPrice", 0)),
                "volumen_24h": float(d.get("volume", 0)),
            }
    except Exception:
        pass
    return {"cambio_pct_24h": 0, "maximo_24h": 0, "minimo_24h": 0, "volumen_24h": 0}


def obtener_klines(symbol: str, timeframe: str) -> list:
    """Obtiene el historial de precios (velas) para los mini-gráficos."""
    symbol = symbol.upper()
    if symbol in ("USDT", "USDC", "BUSD", "DAI", "FDUSD"):
        return [1.0] * 30  # Datos simulados planos para stablecoins

    # Mapeo de timeframes a intervalos de Binance
    # 1D = Últimas 24 horas (intervalo de 1h, 24 velas)
    # 1S = Últimos 7 días (intervalo de 4h, 42 velas)
    # 1M = Últimos 30 días (intervalo de 1d, 30 velas)
    if timeframe == "1D":
        interval, limit = "1h", 24
    elif timeframe == "1S":
        interval, limit = "4h", 42
    elif timeframe == "1M":
        interval, limit = "1d", 30
    else:
        interval, limit = "1d", 30

    try:
        r = httpx.get(
            f"{BASE_URL}/api/v3/klines", 
            params={"symbol": f"{symbol}USDT", "interval": interval, "limit": limit}, 
            timeout=8
        )
        if r.status_code == 200:
            data = r.json()
            # Retornamos solo los precios de cierre (índice 4 en la respuesta de Binance)
            return [float(vela[4]) for vela in data]
    except Exception:
        pass
    return []