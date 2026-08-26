"""
Modelos de base de datos (SQLite) para el CRM de Criptomonedas.
Usamos SQLAlchemy. Todos los montos de cripto se guardan con precision
de 8 decimales (Numeric) para no perder exactitud, tal como opera Binance.
"""
from sqlalchemy import (
    create_engine, Column, Integer, String, Float, DateTime,
    Numeric, Enum as SAEnum, Text
)
from sqlalchemy.orm import declarative_base, sessionmaker
from datetime import datetime
import enum
import os

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# ---- NUEVO CÓDIGO PARA DOCKER ----
DATA_DIR = os.path.join(BASE_DIR, "data")
os.makedirs(DATA_DIR, exist_ok=True)
DB_PATH = os.path.join(DATA_DIR, "cryptocrm.db")
# ----------------------------------
DATABASE_URL = f"sqlite:///{DB_PATH}"

engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


class TipoOperacion(str, enum.Enum):
    COMPRA = "COMPRA"          # Entrada de cripto (invertiste)
    VENTA = "VENTA"            # Salida de cripto (vendiste / retiraste ganancia)
    DEPOSITO = "DEPOSITO"      # Ingreso de moneda desde afuera (ej. transferencia)
    RETIRO = "RETIRO"          # Retiro de moneda hacia afuera (ej. a otra wallet)


class Moneda(Base):
    """Cada moneda que manejas, ej. BTC, ETH, PEPE, etc."""
    __tablename__ = "monedas"

    id = Column(Integer, primary_key=True, index=True)
    symbol = Column(String(20), unique=True, index=True, nullable=False)  # BTC, ETH...
    nombre = Column(String(100), nullable=True)
    precio_mercado_usdt = Column(Numeric(24, 8), default=0)
    precio_actualizado_en = Column(DateTime, default=datetime.utcnow)
    creado_en = Column(DateTime, default=datetime.utcnow)


class BicicletaOperacion(Base):
    """
    Modulo independiente 'Bicicleta' (arbitraje cambiario en bolivares).
    No tiene relacion con las tablas de cripto, es su propia seccion.

    - compra: monto de compra (en bolivares) que ingresa el usuario
    - venta: monto de venta (en bolivares) que ingresa el usuario
    - ganancia: venta - compra (en bolivares), calculado por el sistema
    - tasa_dia: tasa del dia que ingresa el usuario para esa operacion
    - ganancia_usd: ganancia / tasa_dia, calculado por el sistema
    """
    __tablename__ = "bicicleta_operaciones"

    id = Column(Integer, primary_key=True, index=True)
    compra = Column(Numeric(24, 8), nullable=False)
    venta = Column(Numeric(24, 8), nullable=False)
    tasa_dia = Column(Numeric(24, 8), nullable=False)
    ganancia = Column(Numeric(24, 8), nullable=False)       # venta - compra
    ganancia_usd = Column(Numeric(24, 8), nullable=False)   # ganancia / tasa_dia
    fecha = Column(DateTime, nullable=False, default=datetime.utcnow)
    notas = Column(Text, nullable=True)
    creado_en = Column(DateTime, default=datetime.utcnow)


class Operacion(Base):
    """
    Cada operacion (compra/venta/deposito/retiro) que registras manualmente
    o que importas desde el historial de Binance.
    Precision de 8 decimales para cantidad y precio, igual que Binance.
    """
    __tablename__ = "operaciones"

    id = Column(Integer, primary_key=True, index=True)
    symbol = Column(String(20), index=True, nullable=False)       # ej BTC
    par = Column(String(30), nullable=True)                        # ej BTCUSDT
    tipo = Column(SAEnum(TipoOperacion), nullable=False)
    cantidad = Column(Numeric(24, 8), nullable=False)              # cantidad de la moneda
    precio_usdt = Column(Numeric(24, 8), nullable=False, default=0)  # precio unitario en USDT
    total_usdt = Column(Numeric(24, 8), nullable=False, default=0)   # cantidad * precio
    comision_usdt = Column(Numeric(24, 8), nullable=False, default=0)
    fecha = Column(DateTime, nullable=False, default=datetime.utcnow)
    origen = Column(String(20), default="MANUAL")   # MANUAL | BINANCE_IMPORT
    orden_id_binance = Column(String(50), nullable=True, index=True)  # evita duplicados al importar
    notas = Column(Text, nullable=True)
    creado_en = Column(DateTime, default=datetime.utcnow)


def init_db():
    Base.metadata.create_all(bind=engine)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
