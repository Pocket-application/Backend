from models.usuario import Usuario
from security_tokens import create_access_token, get_password_hash


def _create_other_user(db_session):
    other = Usuario(
        id="TST000002",
        nombre="Luis",
        apellido="Otro",
        correo="luis.otro@example.com",
        telefono="3009998888",
        password=get_password_hash("OtherPass123!"),
        verificado=True,
        rol="user",
    )
    db_session.add(other)
    db_session.flush()
    return other, {"Authorization": f"Bearer {create_access_token(other.id, other.rol)}"}


def test_create_edit_reconcile_and_net_worth_summary(auth_client, test_user):
    bank = auth_client.post(
        "/cuentas/",
        json={
            "nombre": "Bancolombia",
            "tipo": "banco",
            "institucion": "Bancolombia",
            "saldo_inicial": 1000000,
        },
    )
    assert bank.status_code == 200
    bank_id = bank.json()["id"]
    assert bank.json()["saldo"] == 1000000.0

    savings = auth_client.post(
        "/cuentas/",
        json={
            "nombre": "Fondo Emergencia",
            "tipo": "ahorro",
            "saldo_inicial": 500000,
        },
    )
    assert savings.status_code == 200

    card = auth_client.post(
        "/cuentas/",
        json={
            "nombre": "Visa Oro",
            "tipo": "tarjeta_credito",
            "cupo_credito": 2000000,
            "saldo_inicial": -400000,
        },
    )
    assert card.status_code == 200
    card_id = card.json()["id"]

    # Edit bank account
    edit = auth_client.put(
        f"/cuentas/{bank_id}",
        json={"nombre": "Bancolombia Principal", "color": "#6366F1"},
    )
    assert edit.status_code == 200
    assert edit.json()["nombre"] == "Bancolombia Principal"

    # Reconcile bank balance up to 1,200,000
    rec = auth_client.post(
        f"/cuentas/{bank_id}/reconcile",
        json={"saldo_real": 1200000, "descripcion": "Conciliación mensual"},
    )
    assert rec.status_code == 200
    assert rec.json()["saldo"] == 1200000.0

    # Summary calculates activos, pasivos, patrimonio_neto, card utilization
    summary_res = auth_client.get("/cuentas/resumen")
    assert summary_res.status_code == 200
    summary = summary_res.json()
    assert summary["activos"] == 1700000.0
    assert summary["pasivos"] == 400000.0
    assert summary["patrimonio_neto"] == 1300000.0

    card_item = next(c for c in summary["cuentas"] if c["id"] == card_id)
    assert card_item["deuda"] == 400000.0
    assert card_item["utilizacion_pct"] == 20.0


def test_account_isolation_and_delete_with_movements_returns_409(auth_client, db_session, test_user):
    created = auth_client.post(
        "/cuentas/",
        json={"nombre": "Efectivo", "tipo": "efectivo", "saldo_inicial": 50000},
    )
    assert created.status_code == 200
    cuenta_id = created.json()["id"]

    # Deleting account with opening movement returns 409 Conflict
    del_used = auth_client.delete(f"/cuentas/{cuenta_id}")
    assert del_used.status_code == 409

    # Another user cannot view/edit/reconcile/delete this account
    _, other_headers = _create_other_user(db_session)
    assert (
        auth_client.put(
            f"/cuentas/{cuenta_id}", json={"nombre": "Hack"}, headers=other_headers
        ).status_code
        == 404
    )
    assert (
        auth_client.post(
            f"/cuentas/{cuenta_id}/reconcile",
            json={"saldo_real": 0},
            headers=other_headers,
        ).status_code
        == 404
    )
    assert auth_client.delete(f"/cuentas/{cuenta_id}", headers=other_headers).status_code == 404

    # Empty account can be deleted
    empty = auth_client.post("/cuentas/", json={"nombre": "Temporal", "tipo": "efectivo"})
    assert empty.status_code == 200
    assert auth_client.delete(f"/cuentas/{empty.json()['id']}").status_code == 200


def test_account_auto_infers_icon_from_title(auth_client):
    bancolombia = auth_client.post("/cuentas/", json={"nombre": "Bancolombia", "tipo": "banco"})
    nequi = auth_client.post("/cuentas/", json={"nombre": "Nequi", "tipo": "banco"})
    ahorros = auth_client.post("/cuentas/", json={"nombre": "Ahorros", "tipo": "ahorro"})
    bolsillo = auth_client.post(
        "/cuentas/", json={"nombre": "Bolsillo Viaje", "tipo": "bolsillo", "saldo_inicial": 300000}
    )
    assert bancolombia.json()["icono"] == "landmark"
    assert nequi.json()["icono"] == "smartphone"
    assert ahorros.json()["icono"] == "piggy-bank"
    assert bolsillo.status_code == 200
    assert bolsillo.json()["tipo"] == "bolsillo"
    assert bolsillo.json()["icono"] == "coins"
    resumen = auth_client.get("/cuentas/resumen").json()
    assert resumen["activos"] == 300000.0
    assert resumen["patrimonio_neto"] == 300000.0


def test_supports_all_new_account_types_and_loan_liability(auth_client):
    cases = [
        ("Mi Billetera Digital", "billetera_digital", 100000, "smartphone"),
        ("CDT Bancolombia", "cdt", 2000000, "vault"),
        ("Préstamo Moto", "prestamo", -500000, "hand-coins"),
        ("Bitcoin Cold", "cripto", 800000, "gem"),
        ("Fondo Cesantías", "pension_cesantias", 1200000, "shield-check"),
        ("Cuenta por cobrar Juan", "por_cobrar", 150000, "receipt"),
        ("Sodexo Alimentación", "vales", 250000, "banknote"),
    ]
    created = {}
    for nombre, tipo, saldo, expected_icon in cases:
        res = auth_client.post(
            "/cuentas/",
            json={"nombre": nombre, "tipo": tipo, "saldo_inicial": saldo},
        )
        assert res.status_code == 200, res.text
        data = res.json()
        assert data["tipo"] == tipo
        assert data["icono"] == expected_icon
        created[tipo] = data

    resumen = auth_client.get("/cuentas/resumen").json()
    # Activos = 100k + 2M + 800k + 1.2M + 150k + 250k = 4,500,000
    assert resumen["activos"] == 4500000.0
    assert resumen["pasivos"] == 500000.0
    assert resumen["patrimonio_neto"] == 4000000.0

    loan = next(c for c in resumen["cuentas"] if c["tipo"] == "prestamo")
    assert loan["deuda"] == 500000.0
    assert loan["utilizacion_pct"] is None

    # Loan can originate a transfer without insufficient-balance error
    dest_id = created["billetera_digital"]["id"]
    transfer = auth_client.post(
        "/transferencias/",
        json={
            "cuenta_origen_id": loan["id"],
            "cuenta_destino_id": dest_id,
            "monto": 100000,
            "descripcion": "Desembolso préstamo",
        },
    )
    assert transfer.status_code == 200, transfer.text
