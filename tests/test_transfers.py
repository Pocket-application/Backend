from models.flujo import Flujo
from models.transferencia import Transferencia
from models.usuario import Usuario
from security_tokens import create_access_token, get_password_hash


def test_atomic_transfer_with_fee_and_reversal(auth_client, db_session):
    origin = auth_client.post(
        "/cuentas/", json={"nombre": "Cuenta A", "tipo": "banco", "saldo_inicial": 1000000}
    ).json()
    dest = auth_client.post(
        "/cuentas/", json={"nombre": "Cuenta B", "tipo": "ahorro", "saldo_inicial": 200000}
    ).json()

    # Same account rejected
    same = auth_client.post(
        "/transferencias/",
        json={
            "cuenta_origen_id": origin["id"],
            "cuenta_destino_id": origin["id"],
            "monto": 10000,
        },
    )
    assert same.status_code == 400

    # Insufficient balance rejected
    over = auth_client.post(
        "/transferencias/",
        json={
            "cuenta_origen_id": origin["id"],
            "cuenta_destino_id": dest["id"],
            "monto": 999999,
            "comision": 5000,
        },
    )
    assert over.status_code == 400

    # Valid transfer with fee
    tx = auth_client.post(
        "/transferencias/",
        json={
            "cuenta_origen_id": origin["id"],
            "cuenta_destino_id": dest["id"],
            "monto": 300000,
            "comision": 4000,
            "descripcion": "Paso a ahorros",
        },
    )
    assert tx.status_code == 200
    tx_id = tx.json()["id"]
    assert tx.json()["comision"] == 4000.0

    cuentas = {c["id"]: c["saldo"] for c in auth_client.get("/cuentas/").json()}
    assert cuentas[origin["id"]] == 696000.0
    assert cuentas[dest["id"]] == 500000.0

    # Individual transfer flow cannot be deleted directly (409)
    tr_flujo = db_session.query(Flujo).filter_by(transferencia_id=tx_id).first()
    assert tr_flujo is not None
    assert auth_client.delete(f"/flujo/{tr_flujo.id}").status_code == 409
    assert auth_client.put(f"/flujo/{tr_flujo.id}", json={"monto": 10}).status_code == 409

    # Reverse transfer restores both accounts including fee
    rev = auth_client.delete(f"/transferencias/{tx_id}")
    assert rev.status_code == 204

    cuentas_after = {c["id"]: c["saldo"] for c in auth_client.get("/cuentas/").json()}
    assert cuentas_after[origin["id"]] == 1000000.0
    assert cuentas_after[dest["id"]] == 200000.0


def test_transfer_rollback_on_failure_and_user_isolation(auth_client, db_session, monkeypatch):
    origin = auth_client.post(
        "/cuentas/", json={"nombre": "Origen", "tipo": "banco", "saldo_inicial": 500000}
    ).json()
    dest = auth_client.post(
        "/cuentas/", json={"nombre": "Destino", "tipo": "ahorro", "saldo_inicial": 0}
    ).json()

    other = Usuario(
        id="TST000003",
        nombre="Eve",
        apellido="Test",
        correo="eve.tx@example.com",
        telefono="3007776666",
        password=get_password_hash("EvePass123!"),
        verificado=True,
        rol="user",
    )
    db_session.add(other)
    db_session.flush()
    other_headers = {"Authorization": f"Bearer {create_access_token(other.id, other.rol)}"}

    assert (
        auth_client.post(
            "/transferencias/",
            json={"cuenta_origen_id": origin["id"], "cuenta_destino_id": dest["id"], "monto": 1000},
            headers=other_headers,
        ).status_code
        == 404
    )

    real_add_all = db_session.add_all

    def boom_add_all(instances):
        raise RuntimeError("Simulated failure mid-transfer")

    monkeypatch.setattr(db_session, "add_all", boom_add_all)
    res = auth_client.post(
        "/transferencias/",
        json={
            "cuenta_origen_id": origin["id"],
            "cuenta_destino_id": dest["id"],
            "monto": 100000,
            "descripcion": "Debe hacer rollback",
        },
    )
    monkeypatch.setattr(db_session, "add_all", real_add_all)

    assert res.status_code == 500
    assert db_session.query(Transferencia).count() == 0
    cuentas = {c["id"]: c["saldo"] for c in auth_client.get("/cuentas/").json()}
    assert cuentas[origin["id"]] == 500000.0
    assert cuentas[dest["id"]] == 0.0


def test_transfer_evening_utc_saves_bogota_local_date(auth_client):
    origin = auth_client.post(
        "/cuentas/", json={"nombre": "Bancolombia TZ", "tipo": "banco", "saldo_inicial": 500000}
    ).json()
    dest = auth_client.post(
        "/cuentas/", json={"nombre": "Nequi TZ", "tipo": "banco", "saldo_inicial": 0}
    ).json()

    # 2026-12-31T01:04:51Z == 2026-12-30 20:04:51 America/Bogota
    tx = auth_client.post(
        "/transferencias/",
        json={
            "created_at": "2026-12-31T01:04:51Z",
            "cuenta_origen_id": origin["id"],
            "cuenta_destino_id": dest["id"],
            "monto": 69000,
            "descripcion": "Transferencia nocturna",
        },
    )
    assert tx.status_code == 200
    tx_id = tx.json()["id"]

    flujos = auth_client.get("/flujo/?include_transfers=true").json()
    linked = [f for f in flujos if f["transferencia_id"] == tx_id]
    assert len(linked) == 2
    assert {f["fecha"] for f in linked} == {"2026-12-30"}
