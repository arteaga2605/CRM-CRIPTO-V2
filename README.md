# CRM Cripto — Portafolio de Inversiones

Sistema nuevo, enfocado primero en la parte de **criptomonedas**, con backend en
FastAPI + SQLite y frontend en React (un solo archivo HTML, sin necesidad de
instalar Node.js).

## Qué resuelve

1. Cuánto tienes invertido en cada moneda (costo real, calculado con FIFO).
2. Cuánto vas ganando o perdiendo (realizado + no realizado, en vivo).
3. Cantidad exacta que tienes de cada moneda.
4. Gráfico de ganancia/pérdida por día, sumando **todas** las monedas.
5. Precios en vivo desde la API pública de Binance (sin API Key).
6. Registro rápido (2 clics) de cada compra/venta/depósito/retiro, o importación
   directa del historial de órdenes de Binance (.xlsx).
7. Interfaz simple: 3 pestañas (Portafolio / Gráficos / Historial) y dos botones
   de acción arriba.
8. Reportes por rango de fechas (hasta 6 meses o el rango que quieras) vía
   `/api/reporte`.
9. Base de datos SQLite (archivo `backend/cryptocrm.db`, se crea solo).
10. Todos los cálculos (FIFO, costo promedio, PnL) centralizados y documentados
    en `backend/app/calculos.py`, con precisión de 8 decimales igual que Binance.

## Cómo correrlo

### 1. Backend

```bash
cd backend
python3 -m venv venv
source venv/bin/activate        # En Windows: venv\Scripts\activate
pip install -r requirements.txt
uvicorn app.main:app --reload
```

Esto levanta la API en `http://127.0.0.1:8000`. La base de datos SQLite se crea
automáticamente en `backend/cryptocrm.db`.

### 2. Frontend

Solo abre `frontend/index.html` directamente en tu navegador (doble clic).
No necesita instalación: usa React vía CDN. Ya está configurado para hablar
con `http://127.0.0.1:8000`.

> Si más adelante quieres que la interfaz sea una app compilada con Vite/CRA,
> este mismo componente `App` se puede migrar tal cual a un proyecto React
> estándar — está escrito con componentes normales, sin nada específico del CDN.

### 3. Importar tu historial de Binance

En la app, botón **"Importar Binance"** → selecciona el archivo `.xlsx` que
descargas desde Binance (Historial de órdenes de spot). El importador:
- Solo toma órdenes con estado `Filled`.
- Usa el número de orden para no duplicar si importas el mismo archivo dos veces.
- Convierte automáticamente BUY → Compra y SELL → Venta.

## Estructura

```
cryptocrm/
├── backend/
│   ├── app/
│   │   ├── main.py              # Endpoints de la API
│   │   ├── models.py            # Modelos SQLAlchemy (SQLite)
│   │   ├── calculos.py          # Todo el motor de cálculo (FIFO, PnL, etc.)
│   │   ├── binance_client.py    # Conexión a la API pública de Binance
│   │   └── importador_binance.py # Importador del historial .xlsx
│   └── requirements.txt
└── frontend/
    └── index.html                # App React completa (un solo archivo)
```

## Próximos pasos sugeridos (no incluidos aún, para no gastar de más)

- Módulo de inversiones deportivas y "Bicicleta": se recomienda construirlos
  como módulos independientes (nuevas tablas + nuevos endpoints + nueva pestaña
  en el frontend) una vez valides que la parte cripto funciona como quieres,
  para no mezclar todo en un solo cambio grande.
- Autenticación (usuario/contraseña) si vas a exponer esto fuera de tu máquina.
- Exportar el reporte de 6 meses a PDF/Excel con un clic (puedo agregarlo
  cuando confirmes que el resto funciona bien).
