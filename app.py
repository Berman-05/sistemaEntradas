"""
Sistema de venta de entradas para eventos - Prototipo
Implementado según Especificación V2 (ver especificacion.docx / especificacion.md)

Alcance mínimo del prototipo:
- Administrador: crear evento (nombre, fecha, cantidad de entradas).
- Usuario: consultar eventos -> seleccionar -> indicar cantidad -> compra simulada -> confirmación.
- Sistema: actualizar disponibilidad de forma atómica y consistente, incluso con compras concurrentes.

Almacenamiento: en memoria (SUPUESTO PROPUESTO en la especificación: prototipo de un solo proceso).
Concurrencia: se protege cada evento con un lock exclusivo durante el procesamiento de una compra,
tal como se documenta en la Especificación V2, sección "Restricciones".
"""

import threading
import uuid
from datetime import datetime
from flask import Flask, request, jsonify, render_template

app = Flask(__name__)

# ---------------------------------------------------------------------------
# Almacenamiento en memoria
# ---------------------------------------------------------------------------
events = {}          # event_id -> dict con datos del evento
event_locks = {}      # event_id -> threading.Lock() (una por evento)
purchases = {}         # purchase_id -> dict con datos de la compra
store_lock = threading.Lock()  # protege la creación de nuevos eventos/estructuras


def _get_event_lock(event_id):
    """Obtiene (o crea) el lock exclusivo asociado a un evento."""
    with store_lock:
        if event_id not in event_locks:
            event_locks[event_id] = threading.Lock()
        return event_locks[event_id]


def event_state(event):
    """Calcula el estado del evento: activo, finalizado o cancelado (regla de negocio V2 #9)."""
    if event["cancelled"]:
        return "cancelado"
    if event["date"] <= datetime.now():
        return "finalizado"
    return "activo"


# ---------------------------------------------------------------------------
# Vistas (interfaz)
# ---------------------------------------------------------------------------
@app.route("/")
def index():
    return render_template("index.html")


# ---------------------------------------------------------------------------
# API - Administrador
# ---------------------------------------------------------------------------
@app.route("/api/events", methods=["POST"])
def create_event():
    """Crea un evento. Reglas V2 #10 y validaciones básicas."""
    data = request.get_json(force=True, silent=True) or {}
    name = (data.get("name") or "").strip()
    date_str = data.get("date")
    total_tickets = data.get("total_tickets")
    price = data.get("price", 0)

    if not name:
        return jsonify(error="El nombre del evento es obligatorio."), 400

    try:
        event_date = datetime.fromisoformat(date_str)
    except (TypeError, ValueError):
        return jsonify(error="Fecha inválida. Use formato ISO (YYYY-MM-DDTHH:MM)."), 400

    if event_date <= datetime.now():
        # Especificación V2, regla de negocio #10
        return jsonify(error="No se puede crear un evento con fecha igual o anterior a la actual."), 400

    if not isinstance(total_tickets, int) or total_tickets <= 0:
        return jsonify(error="La cantidad total de entradas debe ser un entero positivo."), 400

    try:
        price = float(price)
        if price < 0:
            raise ValueError
    except (TypeError, ValueError):
        return jsonify(error="El precio debe ser un número mayor o igual a 0."), 400

    with store_lock:
        event_id = str(uuid.uuid4())
        events[event_id] = {
            "id": event_id,
            "name": name,
            "date": event_date,
            "total_tickets": total_tickets,
            "sold_tickets": 0,
            "price": price,
            "cancelled": False,
        }

    return jsonify(_serialize_event(events[event_id])), 201


@app.route("/api/events/<event_id>/cancel", methods=["POST"])
def cancel_event(event_id):
    """Cancela un evento (SUPUESTO PROPUESTO en la especificación). Bloquea nuevas compras."""
    lock = _get_event_lock(event_id)
    with lock:
        event = events.get(event_id)
        if not event:
            return jsonify(error="Evento no encontrado."), 404
        event["cancelled"] = True
    return jsonify(_serialize_event(event)), 200


@app.route("/api/events/<event_id>/tickets", methods=["PATCH"])
def update_total_tickets(event_id):
    """Modifica la cantidad total de entradas. Regla V2 #11: no puede bajar de lo ya vendido."""
    data = request.get_json(force=True, silent=True) or {}
    new_total = data.get("total_tickets")

    lock = _get_event_lock(event_id)
    with lock:
        event = events.get(event_id)
        if not event:
            return jsonify(error="Evento no encontrado."), 404
        if not isinstance(new_total, int) or new_total <= 0:
            return jsonify(error="La cantidad total debe ser un entero positivo."), 400
        if new_total < event["sold_tickets"]:
            return jsonify(
                error=f"No se puede reducir el total por debajo de lo ya vendido ({event['sold_tickets']})."
            ), 400
        event["total_tickets"] = new_total

    return jsonify(_serialize_event(event)), 200


# ---------------------------------------------------------------------------
# API - Usuario
# ---------------------------------------------------------------------------
@app.route("/api/events", methods=["GET"])
def list_events():
    return jsonify([_serialize_event(e) for e in events.values()])


@app.route("/api/events/<event_id>", methods=["GET"])
def get_event(event_id):
    event = events.get(event_id)
    if not event:
        return jsonify(error="Evento no encontrado."), 404
    return jsonify(_serialize_event(event))


@app.route("/api/events/<event_id>/purchase", methods=["POST"])
def purchase(event_id):
    """
    Flujo principal de compra (Especificación V2, sección 2.7) con control de
    concurrencia mediante lock exclusivo por evento (sección "Restricciones").
    """
    data = request.get_json(force=True, silent=True) or {}
    quantity = data.get("quantity")
    buyer_name = (data.get("buyer_name") or "").strip()
    buyer_email = (data.get("buyer_email") or "").strip()
    force_payment_result = data.get("force_payment_result")  # solo para pruebas: "approved"/"declined"

    # --- Validaciones que NO requieren el lock del evento (regla 2) ---
    if not isinstance(quantity, int) or quantity <= 0:
        return jsonify(error="La cantidad de entradas debe ser un entero mayor a 0."), 400
    if quantity > 10:
        # Regla de negocio V1 #3 (SUPUESTO PROPUESTO): máximo 10 entradas por compra
        return jsonify(error="No se pueden comprar más de 10 entradas por compra."), 400
    if not buyer_name or not buyer_email:
        return jsonify(error="Nombre y correo del comprador son obligatorios."), 400

    event = events.get(event_id)
    if not event:
        return jsonify(error="Evento no encontrado."), 404

    lock = _get_event_lock(event_id)

    # --- Sección crítica: valida estado + disponibilidad + descuenta, de forma atómica ---
    with lock:
        state = event_state(event)
        if state != "activo":
            return jsonify(error=f"El evento no admite compras (estado: {state})."), 409

        available = event["total_tickets"] - event["sold_tickets"]
        if quantity > available:
            # Caso límite: rechazo total, no venta parcial. No se cobra nada.
            return jsonify(
                error="Ya no hay entradas disponibles para este evento.",
                available=available,
            ), 409

        # --- Procesar pago simulado (dentro del lock: garantiza atomicidad con el descuento) ---
        payment_approved = _simulate_payment(force_payment_result)

        if not payment_approved:
            return jsonify(error="El pago fue rechazado. Intente nuevamente.", payment_status="declined"), 402

        # Pago aprobado -> descuento atómico de inventario + registro de compra
        event["sold_tickets"] += quantity
        purchase_id = str(uuid.uuid4())
        purchases[purchase_id] = {
            "id": purchase_id,
            "event_id": event_id,
            "event_name": event["name"],
            "quantity": quantity,
            "buyer_name": buyer_name,
            "buyer_email": buyer_email,
            "amount": round(event["price"] * quantity, 2),
            "timestamp": datetime.now().isoformat(timespec="seconds"),
            "status": "confirmada",
        }
        available_after = event["total_tickets"] - event["sold_tickets"]

    return jsonify(
        purchase_id=purchase_id,
        event_id=event_id,
        event_name=event["name"],
        quantity=quantity,
        amount=purchases[purchase_id]["amount"],
        available_after=available_after,
        status="confirmada",
    ), 201


@app.route("/api/purchases", methods=["GET"])
def list_purchases():
    return jsonify(list(purchases.values()))


# ---------------------------------------------------------------------------
# Utilidades
# ---------------------------------------------------------------------------
def _simulate_payment(force_result=None):
    """
    Pago simulado (fuera de alcance: pasarela real).
    force_result permite forzar 'approved' o 'declined' para pruebas/demo.
    Por defecto, el pago simulado siempre se aprueba.
    """
    if force_result == "declined":
        return False
    if force_result == "approved":
        return True
    return True


def _serialize_event(event):
    return {
        "id": event["id"],
        "name": event["name"],
        "date": event["date"].isoformat(timespec="minutes"),
        "total_tickets": event["total_tickets"],
        "sold_tickets": event["sold_tickets"],
        "available": event["total_tickets"] - event["sold_tickets"],
        "price": event["price"],
        "state": event_state(event),
    }


if __name__ == "__main__":
    app.run(debug=True, port=5000)
