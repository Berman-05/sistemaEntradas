"""
Pruebas automatizadas contra la Especificación V2.
Ejecutar con: pytest -v test_app.py
"""
import threading
from datetime import datetime, timedelta
import app as appmodule


def make_client():
    appmodule.events.clear()
    appmodule.event_locks.clear()
    appmodule.purchases.clear()
    appmodule.app.config["TESTING"] = True
    return appmodule.app.test_client()


def future_date(days=5):
    return (datetime.now() + timedelta(days=days)).isoformat(timespec="minutes")


def create_event(client, total=10, price=100, days=5):
    resp = client.post("/api/events", json={
        "name": "Evento de prueba",
        "date": future_date(days),
        "total_tickets": total,
        "price": price,
    })
    assert resp.status_code == 201, resp.get_json()
    return resp.get_json()["id"]


# ---------------------------------------------------------------------------
def test_crear_evento():
    c = make_client()
    resp = c.post("/api/events", json={
        "name": "Concierto Central", "date": future_date(), "total_tickets": 50, "price": 20
    })
    assert resp.status_code == 201
    data = resp.get_json()
    assert data["available"] == 50
    assert data["state"] == "activo"


def test_evento_fecha_pasada_rechazado():
    c = make_client()
    past = (datetime.now() - timedelta(days=1)).isoformat(timespec="minutes")
    resp = c.post("/api/events", json={"name": "X", "date": past, "total_tickets": 10, "price": 0})
    assert resp.status_code == 400


def test_compra_exitosa_reduce_disponibilidad():
    c = make_client()
    eid = create_event(c, total=50)
    resp = c.post(f"/api/events/{eid}/purchase", json={
        "quantity": 2, "buyer_name": "Ana", "buyer_email": "ana@test.com",
        "force_payment_result": "approved"
    })
    assert resp.status_code == 201
    data = resp.get_json()
    assert data["available_after"] == 48


def test_no_overselling():
    c = make_client()
    eid = create_event(c, total=5)
    resp = c.post(f"/api/events/{eid}/purchase", json={
        "quantity": 8, "buyer_name": "Ana", "buyer_email": "ana@test.com",
        "force_payment_result": "approved"
    })
    assert resp.status_code == 409
    # No se debe haber cobrado ni descontado nada
    ev = c.get(f"/api/events/{eid}").get_json()
    assert ev["available"] == 5


def test_evento_agotado_rechaza_compra():
    c = make_client()
    eid = create_event(c, total=1)
    r1 = c.post(f"/api/events/{eid}/purchase", json={
        "quantity": 1, "buyer_name": "A", "buyer_email": "a@test.com", "force_payment_result": "approved"
    })
    assert r1.status_code == 201
    r2 = c.post(f"/api/events/{eid}/purchase", json={
        "quantity": 1, "buyer_name": "B", "buyer_email": "b@test.com", "force_payment_result": "approved"
    })
    assert r2.status_code == 409
    ev = c.get(f"/api/events/{eid}").get_json()
    assert ev["available"] == 0


def test_pago_rechazado_no_descuenta():
    c = make_client()
    eid = create_event(c, total=10)
    resp = c.post(f"/api/events/{eid}/purchase", json={
        "quantity": 3, "buyer_name": "A", "buyer_email": "a@test.com", "force_payment_result": "declined"
    })
    assert resp.status_code == 402
    ev = c.get(f"/api/events/{eid}").get_json()
    assert ev["available"] == 10


def test_reducir_entradas_por_debajo_de_vendidas():
    c = make_client()
    eid = create_event(c, total=10)
    c.post(f"/api/events/{eid}/purchase", json={
        "quantity": 6, "buyer_name": "A", "buyer_email": "a@test.com", "force_payment_result": "approved"
    })
    resp = c.patch(f"/api/events/{eid}/tickets", json={"total_tickets": 3})
    assert resp.status_code == 400


def test_evento_cancelado_no_permite_compra():
    c = make_client()
    eid = create_event(c, total=10)
    c.post(f"/api/events/{eid}/cancel")
    resp = c.post(f"/api/events/{eid}/purchase", json={
        "quantity": 1, "buyer_name": "A", "buyer_email": "a@test.com", "force_payment_result": "approved"
    })
    assert resp.status_code == 409


def test_cantidad_invalida_rechazada():
    c = make_client()
    eid = create_event(c, total=10)
    resp = c.post(f"/api/events/{eid}/purchase", json={
        "quantity": 0, "buyer_name": "A", "buyer_email": "a@test.com"
    })
    assert resp.status_code == 400


def test_concurrencia_ultima_entrada():
    """
    Caso límite 1 / Escenario 3: dos usuarios compiten por la última entrada disponible.
    Solo una compra debe confirmarse (201); la otra debe ser rechazada (409),
    y la disponibilidad final debe ser 0 (nunca negativa).
    """
    c = make_client()
    eid = create_event(c, total=1)

    results = []

    def buy(buyer):
        client = appmodule.app.test_client()
        resp = client.post(f"/api/events/{eid}/purchase", json={
            "quantity": 1, "buyer_name": buyer, "buyer_email": f"{buyer}@test.com",
            "force_payment_result": "approved"
        })
        results.append(resp.status_code)

    threads = [threading.Thread(target=buy, args=(f"user{i}",)) for i in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    successes = results.count(201)
    failures = results.count(409)

    assert successes == 1, f"Se esperaba exactamente 1 compra exitosa, hubo {successes}"
    assert failures == 9
    ev = c.get(f"/api/events/{eid}").get_json()
    assert ev["available"] == 0
    assert ev["sold_tickets"] == 1
