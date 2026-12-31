from models.usuario import Usuario
from security_tokens import create_access_token, get_password_hash


def test_calendar_recurrences_projected_liquidity_and_execution(auth_client, db_session):
    acc = auth_client.post(
        "/cuentas/", json={"nombre": "Banco", "tipo": "banco", "saldo_inicial": 2000000}
    ).json()
    cat_exp = auth_client.post(
        "/categorias/", json={"nombre": "Vivienda", "tipo_movimiento": "Egreso"}
    ).json()
    cat_inc = auth_client.post(
        "/categorias/", json={"nombre": "Freelance", "tipo_movimiento": "Ingreso"}
    ).json()

    rent = auth_client.post(
        "/calendario/compromisos",
        json={
            "titulo": "Arriendo",
            "monto": 800000,
            "tipo_movimiento": "Egreso",
            "cuenta_id": acc["id"],
            "categoria_id": cat_exp["id"],
            "frecuencia": "mensual",
            "fecha_inicio": "2026-01-05",
        },
    )
    assert rent.status_code == 200
    rent_id = rent.json()["id"]

    insurance = auth_client.post(
        "/calendario/compromisos",
        json={
            "titulo": "Seguro",
            "monto": 200000,
            "tipo_movimiento": "Egreso",
            "cuenta_id": acc["id"],
            "categoria_id": cat_exp["id"],
            "frecuencia": "unico",
            "fecha_inicio": "2026-05-15",
        },
    )
    assert insurance.status_code == 200

    freelance = auth_client.post(
        "/calendario/compromisos",
        json={
            "titulo": "Proyecto Web",
            "monto": 500000,
            "tipo_movimiento": "Ingreso",
            "cuenta_id": acc["id"],
            "categoria_id": cat_inc["id"],
            "frecuencia": "unico",
            "fecha_inicio": "2026-05-20",
        },
    )
    assert freelance.status_code == 200

    cal = auth_client.get("/calendario/mes?year=2026&month=5")
    assert cal.status_code == 200
    body = cal.json()
    assert len(body["ocurrencias"]) == 3
    assert body["liquidez_actual"] == 2000000.0
    assert body["ingresos_programados_pendientes"] == 500000.0
    assert body["egresos_programados_pendientes"] == 1000000.0
    assert body["liquidez_proyectada"] == 1500000.0

    # Execute rent payment -> creates real Flujo, updates account balance and projection
    exec_res = auth_client.post(
        f"/calendario/compromisos/{rent_id}/ejecutar",
        json={"fecha_programada": "2026-05-05"},
    )
    assert exec_res.status_code == 200
    assert exec_res.json()["flujo_id"] is not None

    # Double execution returns 409
    dup = auth_client.post(
        f"/calendario/compromisos/{rent_id}/ejecutar",
        json={"fecha_programada": "2026-05-05"},
    )
    assert dup.status_code == 409

    # Balance decreased by 800,000, projected liquidity stays 1,500,000
    cal_after = auth_client.get("/calendario/mes?year=2026&month=5").json()
    assert cal_after["liquidez_actual"] == 1200000.0
    assert cal_after["total_pagado"] == 800000.0
    assert cal_after["liquidez_proyectada"] == 1500000.0

    # Isolation check
    other = Usuario(
        id="TST000004",
        nombre="Otro",
        apellido="Cal",
        correo="otro.cal@example.com",
        telefono="3004445555",
        password=get_password_hash("OtherPass123!"),
        verificado=True,
        rol="user",
    )
    db_session.add(other)
    db_session.flush()
    other_headers = {"Authorization": f"Bearer {create_access_token(other.id, other.rol)}"}
    assert auth_client.delete(f"/calendario/compromisos/{rent_id}", headers=other_headers).status_code == 404
    assert (
        auth_client.post(
            f"/calendario/compromisos/{rent_id}/ejecutar",
            json={"fecha_programada": "2026-06-05"},
            headers=other_headers,
        ).status_code
        == 404
    )


def test_calendar_category_type_validation_and_completado_flag(auth_client):
    acc = auth_client.post(
        "/cuentas/", json={"nombre": "Banco Principal", "tipo": "banco", "saldo_inicial": 1000000}
    ).json()
    cat_exp = auth_client.post(
        "/categorias/", json={"nombre": "Servicios", "tipo_movimiento": "Egreso"}
    ).json()
    cat_inc = auth_client.post(
        "/categorias/", json={"nombre": "Honorarios", "tipo_movimiento": "Ingreso"}
    ).json()

    # Mismatched category type must return 400
    bad = auth_client.post(
        "/calendario/compromisos",
        json={
            "titulo": "Error tipo",
            "monto": 100000,
            "tipo_movimiento": "Egreso",
            "cuenta_id": acc["id"],
            "categoria_id": cat_inc["id"],
            "frecuencia": "unico",
            "fecha_inicio": "2026-05-10",
        },
    )
    assert bad.status_code == 400

    # Pending commitment (completado=False): must NOT create Flujo or change balance
    pend = auth_client.post(
        "/calendario/compromisos",
        json={
            "titulo": "Luz",
            "monto": 150000,
            "tipo_movimiento": "Egreso",
            "cuenta_id": acc["id"],
            "categoria_id": cat_exp["id"],
            "frecuencia": "unico",
            "fecha_inicio": "2026-05-12",
            "completado": False,
        },
    )
    assert pend.status_code == 200
    pend_id = pend.json()["id"]

    flujos_after_pend = auth_client.get("/flujo/").json()
    assert not any(f.get("descripcion") == "Luz" for f in flujos_after_pend)
    cal_pend = auth_client.get("/calendario/mes?year=2026&month=5").json()
    luz_occ = next(o for o in cal_pend["ocurrencias"] if o["compromiso_id"] == pend_id)
    assert luz_occ["completado"] is False
    assert cal_pend["liquidez_actual"] == 1000000.0

    # Completed commitment (completado=True): MUST create Flujo and update balance
    done = auth_client.post(
        "/calendario/compromisos",
        json={
            "titulo": "Asesoría",
            "monto": 300000,
            "tipo_movimiento": "Ingreso",
            "cuenta_id": acc["id"],
            "categoria_id": cat_inc["id"],
            "frecuencia": "unico",
            "fecha_inicio": "2026-05-14",
            "completado": True,
        },
    )
    assert done.status_code == 200
    done_id = done.json()["id"]

    flujos_after_done = auth_client.get("/flujo/").json()
    assert any(f.get("descripcion") == "Asesoría" for f in flujos_after_done)
    cal_done = auth_client.get("/calendario/mes?year=2026&month=5").json()
    done_occ = next(o for o in cal_done["ocurrencias"] if o["compromiso_id"] == done_id)
    assert done_occ["completado"] is True
    assert done_occ["estado"] == "Pagado"
    assert cal_done["liquidez_actual"] == 1300000.0

    # Revert completed commitment -> removes Flujo & restores balance
    rev = auth_client.post(
        f"/calendario/compromisos/{done_id}/revertir",
        json={"fecha_programada": "2026-05-14"},
    )
    assert rev.status_code == 200
    assert rev.json()["completado"] is False

    flujos_after_rev = auth_client.get("/flujo/").json()
    assert not any(f.get("descripcion") == "Asesoría" for f in flujos_after_rev)
    cal_rev = auth_client.get("/calendario/mes?year=2026&month=5").json()
    rev_occ = next(o for o in cal_rev["ocurrencias"] if o["compromiso_id"] == done_id)
    assert rev_occ["completado"] is False
    assert cal_rev["liquidez_actual"] == 1000000.0


def test_calendar_end_date_indefinite_vs_specific(auth_client):
    acc = auth_client.post(
        "/cuentas/", json={"nombre": "Cuenta Limite", "tipo": "banco", "saldo_inicial": 500000}
    ).json()
    cat_exp = auth_client.post(
        "/categorias/", json={"nombre": "Suscripciones", "tipo_movimiento": "Egreso"}
    ).json()

    # fecha_fin before fecha_inicio must return 400
    invalid = auth_client.post(
        "/calendario/compromisos",
        json={
            "titulo": "Rango inválido",
            "monto": 20000,
            "tipo_movimiento": "Egreso",
            "cuenta_id": acc["id"],
            "categoria_id": cat_exp["id"],
            "frecuencia": "mensual",
            "fecha_inicio": "2026-05-15",
            "fecha_fin": "2026-05-01",
        },
    )
    assert invalid.status_code == 400

    # Specific end date: appears in May 2026, NOT in June 2026
    limited = auth_client.post(
        "/calendario/compromisos",
        json={
            "titulo": "Curso Temporal",
            "monto": 50000,
            "tipo_movimiento": "Egreso",
            "cuenta_id": acc["id"],
            "categoria_id": cat_exp["id"],
            "frecuencia": "mensual",
            "fecha_inicio": "2026-05-10",
            "fecha_fin": "2026-05-31",
        },
    )
    assert limited.status_code == 200
    limited_id = limited.json()["id"]

    # Indefinite: appears in both May and June 2026 with fecha_fin=None
    indef = auth_client.post(
        "/calendario/compromisos",
        json={
            "titulo": "Streaming",
            "monto": 30000,
            "tipo_movimiento": "Egreso",
            "cuenta_id": acc["id"],
            "categoria_id": cat_exp["id"],
            "frecuencia": "mensual",
            "fecha_inicio": "2026-05-10",
            "fecha_fin": None,
        },
    )
    assert indef.status_code == 200
    indef_id = indef.json()["id"]

    may = auth_client.get("/calendario/mes?year=2026&month=5").json()
    may_limited = next(o for o in may["ocurrencias"] if o["compromiso_id"] == limited_id)
    may_indef = next(o for o in may["ocurrencias"] if o["compromiso_id"] == indef_id)
    assert may_limited["fecha_fin"] == "2026-05-31"
    assert may_indef["fecha_fin"] is None

    june = auth_client.get("/calendario/mes?year=2026&month=6").json()
    june_ids = [o["compromiso_id"] for o in june["ocurrencias"]]
    assert limited_id not in june_ids
    assert indef_id in june_ids


def test_calendar_includes_confirmed_and_pending_movements_without_duplicates(auth_client):
    acc1 = auth_client.post(
        "/cuentas/", json={"nombre": "Cuenta Cal 1", "tipo": "banco", "saldo_inicial": 1000000}
    ).json()
    acc2 = auth_client.post(
        "/cuentas/", json={"nombre": "Cuenta Cal 2", "tipo": "ahorro", "saldo_inicial": 0}
    ).json()
    cat_inc = auth_client.post(
        "/categorias/", json={"nombre": "Ingreso Cal", "tipo_movimiento": "Ingreso"}
    ).json()
    cat_exp = auth_client.post(
        "/categorias/", json={"nombre": "Gasto Cal", "tipo_movimiento": "Egreso"}
    ).json()

    # Confirmed expense on May 5
    auth_client.post(
        "/flujo/",
        json={
            "fecha": "2026-05-05",
            "descripcion": "Mercado hecho",
            "categoria_id": cat_exp["id"],
            "cuenta_id": acc1["id"],
            "tipo_movimiento": "Egreso",
            "tipo_egreso": "Variable",
            "estado": "Confirmado",
            "monto": 100000,
        },
    )
    # Pending expense on May 12
    auth_client.post(
        "/flujo/",
        json={
            "fecha": "2026-05-12",
            "descripcion": "Recibo pendiente",
            "categoria_id": cat_exp["id"],
            "cuenta_id": acc1["id"],
            "tipo_movimiento": "Egreso",
            "tipo_egreso": "Fijo",
            "estado": "Pendiente",
            "monto": 200000,
        },
    )
    # Pending income on May 20
    auth_client.post(
        "/flujo/",
        json={
            "fecha": "2026-05-20",
            "descripcion": "Pago cliente pendiente",
            "categoria_id": cat_inc["id"],
            "cuenta_id": acc1["id"],
            "tipo_movimiento": "Ingreso",
            "estado": "Pendiente",
            "monto": 400000,
        },
    )
    # Internal transfer on May 15 (must NOT appear in movimientos)
    auth_client.post(
        "/transferencias/",
        json={
            "created_at": "2026-05-15T10:00:00Z",
            "cuenta_origen_id": acc1["id"],
            "cuenta_destino_id": acc2["id"],
            "monto": 50000,
            "descripcion": "Traslado cal",
        },
    )
    # Completed commitment on May 18 (must appear in ocurrencias, NOT duplicated in movimientos)
    auth_client.post(
        "/calendario/compromisos",
        json={
            "titulo": "Seguro auto",
            "monto": 150000,
            "tipo_movimiento": "Egreso",
            "cuenta_id": acc1["id"],
            "categoria_id": cat_exp["id"],
            "frecuencia": "unico",
            "fecha_inicio": "2026-05-18",
            "completado": True,
        },
    )

    cal = auth_client.get("/calendario/mes?year=2026&month=5").json()
    movs = cal["movimientos"]
    assert len(movs) == 3

    by_desc = {m["descripcion"]: m for m in movs}
    assert set(by_desc.keys()) == {"Mercado hecho", "Recibo pendiente", "Pago cliente pendiente"}
    assert by_desc["Mercado hecho"]["fecha"] == "2026-05-05"
    assert by_desc["Mercado hecho"]["completado"] is True
    assert by_desc["Recibo pendiente"]["fecha"] == "2026-05-12"
    assert by_desc["Recibo pendiente"]["completado"] is False
    assert by_desc["Pago cliente pendiente"]["fecha"] == "2026-05-20"
    assert by_desc["Pago cliente pendiente"]["completado"] is False

    # Current liquidity = 1,000,000 - 100,000 (Mercado) - 150,000 (Seguro) = 750,000
    assert cal["liquidez_actual"] == 750000.0
    # Pending sums include pending movements
    assert cal["egresos_programados_pendientes"] == 200000.0
    assert cal["ingresos_programados_pendientes"] == 400000.0
    # Projected liquidity = 750,000 + 400,000 - 200,000 = 950,000
    assert cal["liquidez_proyectada"] == 950000.0


def test_calendar_blocks_future_approval_and_accepts_fecha_pago_today(auth_client):
    from datetime import timedelta
    from core.timezone import today_local

    hoy = today_local()
    futuro = hoy + timedelta(days=5)

    acc = auth_client.post(
        "/cuentas/", json={"nombre": "Cuenta Futuro", "tipo": "banco", "saldo_inicial": 500000}
    ).json()
    cat_exp = auth_client.post(
        "/categorias/", json={"nombre": "Cuota Futuro", "tipo_movimiento": "Egreso"}
    ).json()

    # Creating a future commitment with completado=True must fail with 400
    bad_create = auth_client.post(
        "/calendario/compromisos",
        json={
            "titulo": "Adelantado inválido",
            "monto": 50000,
            "tipo_movimiento": "Egreso",
            "cuenta_id": acc["id"],
            "categoria_id": cat_exp["id"],
            "frecuencia": "unico",
            "fecha_inicio": futuro.isoformat(),
            "completado": True,
        },
    )
    assert bad_create.status_code == 400
    assert not any(
        c["titulo"] == "Adelantado inválido"
        for c in auth_client.get("/calendario/compromisos").json()
    )

    # Create future pending commitment
    comp = auth_client.post(
        "/calendario/compromisos",
        json={
            "titulo": "Cuota futura",
            "monto": 100000,
            "tipo_movimiento": "Egreso",
            "cuenta_id": acc["id"],
            "categoria_id": cat_exp["id"],
            "frecuencia": "unico",
            "fecha_inicio": futuro.isoformat(),
            "completado": False,
        },
    ).json()

    # Executing without fecha_pago (defaults to future fecha_programada) fails with 400
    bad_exec_default = auth_client.post(
        f"/calendario/compromisos/{comp['id']}/ejecutar",
        json={"fecha_programada": futuro.isoformat()},
    )
    assert bad_exec_default.status_code == 400

    # Executing with future fecha_pago fails with 400
    bad_exec_future = auth_client.post(
        f"/calendario/compromisos/{comp['id']}/ejecutar",
        json={"fecha_programada": futuro.isoformat(), "fecha_pago": futuro.isoformat()},
    )
    assert bad_exec_future.status_code == 400

    # Executing with fecha_pago = today succeeds, marks future occurrence paid, and records Flujo on today
    ok_exec = auth_client.post(
        f"/calendario/compromisos/{comp['id']}/ejecutar",
        json={"fecha_programada": futuro.isoformat(), "fecha_pago": hoy.isoformat()},
    )
    assert ok_exec.status_code == 200
    flujo_id = ok_exec.json()["flujo_id"]
    assert flujo_id is not None

    flujos = auth_client.get("/flujo/").json()
    created_flujo = next(f for f in flujos if f["id"] == flujo_id)
    assert created_flujo["fecha"] == hoy.isoformat()
    assert created_flujo["estado"] == "Confirmado"

    cal_futuro = auth_client.get(
        f"/calendario/mes?year={futuro.year}&month={futuro.month}"
    ).json()
    occ = next(o for o in cal_futuro["ocurrencias"] if o["compromiso_id"] == comp["id"])
    assert occ["estado"] == "Pagado"
    assert occ["completado"] is True
