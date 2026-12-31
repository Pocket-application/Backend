from datetime import date

from models.usuario import Usuario
from security_tokens import create_access_token, get_password_hash


def _other_headers(db_session):
    other = Usuario(
        id="TST000002",
        nombre="Luis",
        apellido="Otro",
        correo="luis.cat@example.com",
        telefono="3008887777",
        password=get_password_hash("OtherPass123!"),
        verificado=True,
        rol="user",
    )
    db_session.add(other)
    db_session.flush()
    return {"Authorization": f"Bearer {create_access_token(other.id, other.rol)}"}


def test_categories_crud_subcategories_and_same_name_across_types(auth_client):
    parent = auth_client.post(
        "/categorias/",
        json={
            "nombre": "Alimentación",
            "tipo_movimiento": "Egreso",
            "presupuesto_mensual": 600000,
            "color": "#F43F5E",
            "icono": "utensils",
        },
    )
    assert parent.status_code == 200
    parent_id = parent.json()["id"]
    assert parent.json()["presupuesto_mensual"] == 600000.0

    sub = auth_client.post(
        "/categorias/",
        json={
            "nombre": "Supermercado",
            "tipo_movimiento": "Egreso",
            "parent_id": parent_id,
            "presupuesto_mensual": 400000,
        },
    )
    assert sub.status_code == 200
    assert sub.json()["parent_id"] == parent_id

    # Same name in opposite tipo_movimiento is allowed
    dup_other_type = auth_client.post(
        "/categorias/",
        json={"nombre": "Ajustes", "tipo_movimiento": "Ingreso"},
    )
    assert dup_other_type.status_code == 200
    dup_other_type_2 = auth_client.post(
        "/categorias/",
        json={"nombre": "Ajustes", "tipo_movimiento": "Egreso"},
    )
    assert dup_other_type_2.status_code == 200

    # Duplicate name in same tipo_movimiento fails 400
    dup_same = auth_client.post(
        "/categorias/",
        json={"nombre": "Alimentación", "tipo_movimiento": "Egreso"},
    )
    assert dup_same.status_code == 400


def test_category_period_progress_excludes_transfers(auth_client):
    acc1 = auth_client.post(
        "/cuentas/", json={"nombre": "Banco", "tipo": "banco", "saldo_inicial": 2000000}
    ).json()
    acc2 = auth_client.post(
        "/cuentas/", json={"nombre": "Ahorros", "tipo": "ahorro", "saldo_inicial": 0}
    ).json()
    cat = auth_client.post(
        "/categorias/",
        json={"nombre": "Comida", "tipo_movimiento": "Egreso", "presupuesto_mensual": 500000},
    ).json()

    # Expense inside May 2026
    auth_client.post(
        "/flujo/",
        json={
            "fecha": "2026-05-10",
            "descripcion": "Mercado",
            "categoria_id": cat["id"],
            "cuenta_id": acc1["id"],
            "tipo_movimiento": "Egreso",
            "tipo_egreso": "Variable",
            "estado": "Confirmado",
            "monto": 250000,
        },
    )
    # Expense outside May 2026
    auth_client.post(
        "/flujo/",
        json={
            "fecha": "2026-04-10",
            "descripcion": "Mercado Abril",
            "categoria_id": cat["id"],
            "cuenta_id": acc1["id"],
            "tipo_movimiento": "Egreso",
            "tipo_egreso": "Variable",
            "estado": "Confirmado",
            "monto": 100000,
        },
    )
    # Transfer should not pollute totals
    today = date.today()
    auth_client.post(
        "/transferencias/",
        json={
            "cuenta_origen_id": acc1["id"],
            "cuenta_destino_id": acc2["id"],
            "monto": 300000,
            "descripcion": "Ahorro",
        },
    )

    res = auth_client.get("/categorias/?year=2026&month=5")
    assert res.status_code == 200
    comida = next(c for c in res.json() if c["id"] == cat["id"])
    assert comida["gastado_periodo"] == 250000.0
    assert comida["porcentaje_presupuesto"] == 50.0
    assert comida["movimientos_count"] == 2
    assert today.year >= 2026


def test_delete_category_in_use_requires_reassignment_and_isolation(auth_client, db_session):
    acc = auth_client.post("/cuentas/", json={"nombre": "Efectivo", "tipo": "efectivo"}).json()
    cat_a = auth_client.post(
        "/categorias/", json={"nombre": "Ocio", "tipo_movimiento": "Egreso"}
    ).json()
    cat_b = auth_client.post(
        "/categorias/", json={"nombre": "Otros", "tipo_movimiento": "Egreso"}
    ).json()
    sub = auth_client.post(
        "/categorias/",
        json={"nombre": "Cine", "tipo_movimiento": "Egreso", "parent_id": cat_a["id"]},
    ).json()

    auth_client.post(
        "/flujo/",
        json={
            "fecha": "2026-05-05",
            "descripcion": "Boletas",
            "categoria_id": cat_a["id"],
            "cuenta_id": acc["id"],
            "tipo_movimiento": "Egreso",
            "tipo_egreso": "Variable",
            "estado": "Confirmado",
            "monto": 50000,
        },
    )

    # Deleting without reassign_to_id fails 409
    assert auth_client.delete(f"/categorias/{cat_a['id']}").status_code == 409

    # Isolation: another user cannot edit or delete
    other = _other_headers(db_session)
    assert (
        auth_client.put(
            f"/categorias/{cat_a['id']}", json={"nombre": "Hack"}, headers=other
        ).status_code
        == 404
    )
    assert auth_client.delete(f"/categorias/{cat_a['id']}", headers=other).status_code == 404

    # Reassign and delete succeeds
    ok = auth_client.delete(f"/categorias/{cat_a['id']}?reassign_to_id={cat_b['id']}")
    assert ok.status_code == 200

    cats_after = auth_client.get("/categorias/?year=2026&month=5").json()
    ids = [c["id"] for c in cats_after]
    assert cat_a["id"] not in ids
    moved_target = next(c for c in cats_after if c["id"] == cat_b["id"])
    assert moved_target["movimientos_count"] == 1
    sub_after = next(c for c in cats_after if c["id"] == sub["id"])
    assert sub_after["parent_id"] is None


def test_category_auto_infers_icon_and_new_user_defaults(auth_client, client):
    food = auth_client.post("/categorias/", json={"nombre": "Alimentación", "tipo_movimiento": "Egreso"})
    sal = auth_client.post("/categorias/", json={"nombre": "Salario", "tipo_movimiento": "Ingreso"})
    assert food.json()["icono"] == "utensils"
    assert sal.json()["icono"] == "banknote"

    # Register a new user and verify default categories get varied icons and colors
    reg = client.post(
        "/usuarios/",
        json={
            "nombre": "Nuevo",
            "apellido": "Usuario",
            "correo": "nuevo.iconos@example.com",
            "password": "Password123!",
            "telefono": "3001112233",
        },
    )
    assert reg.status_code == 200
    login = client.post(
        "/auth/login",
        json={"correo": "nuevo.iconos@example.com", "password": "Password123!"},
    )
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    cats = client.get("/categorias/", headers=headers).json()
    assert len(cats) >= 10
    assert len({c["icono"] for c in cats}) > 5
    assert len({c["color"] for c in cats}) > 5
    by_name = {c["nombre"]: c for c in cats}
    assert by_name["Alimentación"]["icono"] == "utensils"
    assert by_name["Salario"]["icono"] == "banknote"
