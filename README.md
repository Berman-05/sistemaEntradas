# Prototipo — Sistema de Venta de Entradas para Eventos

Implementado según **Especificación V2** (ver `especificacion.docx` en la carpeta de especificación).

## Requisitos
- Python 3.10+
- `pip install flask pytest`

## Ejecutar la aplicación
```bash
python app.py
```
Abrir en el navegador: http://localhost:5000

- Pestaña **Administrador**: crear eventos (nombre, fecha, cantidad de entradas, precio) y cancelarlos.
- Pestaña **Usuario**: consultar eventos, elegir cantidad, y comprar. El selector "Resultado de pago
  simulado" permite forzar `Aprobado` o `Rechazado` para probar ambos flujos.

## Ejecutar las pruebas automatizadas
```bash
python -m pytest -v test_app.py
```

Las pruebas cubren, entre otros, los criterios de aceptación de la Especificación V2:
- No sobreventa (incluyendo **10 compras concurrentes** compitiendo por la última entrada disponible).
- Reducción correcta de disponibilidad tras una compra exitosa.
- Bloqueo de compras sobre eventos agotados, cancelados o con fecha pasada.
- No modificación de inventario ante pago rechazado.
- Rechazo de reducir el total de entradas por debajo de lo ya vendido.

## Estructura
```
code/
├── app.py              # Backend Flask (lógica de negocio, concurrencia, endpoints)
├── templates/
│   └── index.html      # Interfaz web (Administrador / Usuario)
├── test_app.py          # Pruebas automatizadas (incluye prueba de concurrencia)
└── README.md
```

## Nota sobre concurrencia
Cada evento tiene un `threading.Lock` propio. Toda compra ejecuta, dentro de una sección crítica:
validación de estado → validación de disponibilidad → "cobro" simulado → descuento de inventario →
registro de la compra, de forma atómica. Esto evita sobreventa ante solicitudes simultáneas, tal como
exige el criterio de aceptación correspondiente en la Especificación V2. En un entorno de producción
con múltiples instancias, este mecanismo debería reemplazarse por transacciones a nivel de base de
datos (documentado como tal en la especificación).
