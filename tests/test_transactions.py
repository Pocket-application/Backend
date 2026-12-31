def test_transactions_impact_balances_filter_and_batch_operations(auth_client):
    acc = auth_client.post(
        "/cuentas/", json={"nombre": "Banco Principal", "tipo": "banco", "saldo_inicial": 0}
    ).json()
    cat_inc = auth_client.post(
        "/categorias/", json={"nombre": "Salario", "tipo_movimiento": "Ingreso"}
    ).json()
    cat_exp = auth_client.post(
        "/categorias/", json={"nombre": "Transporte", "tipo_movimiento": "Egreso"}
    ).json()

    m1 = auth_client.post(
        "/flujo/",
        json={
            "fecha": "2026-05-01",
            "descripcion": "Nómina Mayo",
            "categoria_id": cat_inc["id"],
            "cuenta_id": acc["id"],
            "tipo_movimiento": "Ingreso",
            "estado": "Confirmado",
            "monto": 1000000,
        },
    ).json()
    m2 = auth_client.post(
        "/flujo/",
        json={
            "fecha": "2026-05-03",
            "descripcion": "Taxi aeropuerto",
            "categoria_id": cat_exp["id"],
            "cuenta_id": acc["id"],
            "tipo_movimiento": "Egreso",
            "tipo_egreso": "Variable",
            "estado": "Confirmado",
            "monto": 100000,
        },
    ).json()
    m3 = auth_client.post(
        "/flujo/",
        json={
            "fecha": "2026-05-04",
            "descripcion": "Bus urbano",
            "categoria_id": cat_exp["id"],
            "cuenta_id": acc["id"],
            "tipo_movimiento": "Egreso",
            "tipo_egreso": "Variable",
            "estado": "Pendiente",
            "monto": 50000,
        },
    ).json()

    # Check balance (pending m3 does not affect confirmed balance)
    resumen = auth_client.get("/cuentas/resumen").json()
    assert resumen["activos"] == 900000.0

    # Combined filters
    filtered = auth_client.get(
        "/flujo/",
        params={
            "search": "taxi",
            "fecha_inicio": "2026-05-01",
            "fecha_fin": "2026-05-31",
            "tipo_movimiento": "Egreso",
            "cuenta_id": acc["id"],
            "categoria_id": cat_exp["id"],
            "estado": "Confirmado",
        },
    )
    assert filtered.status_code == 200
    assert [x["id"] for x in filtered.json()] == [m2["id"]]

    # Batch confirm m3
    batch_upd = auth_client.post(
        "/flujo/batch/update",
        json={"ids": [m3["id"]], "estado": "Confirmado"},
    )
    assert batch_upd.status_code == 200
    assert auth_client.get("/cuentas/resumen").json()["activos"] == 850000.0

    # Edit m2 monto
    upd = auth_client.put(f"/flujo/{m2['id']}", json={"monto": 150000})
    assert upd.status_code == 200
    assert auth_client.get("/cuentas/resumen").json()["activos"] == 800000.0

    # Batch delete m2 and m3
    batch_del = auth_client.post("/flujo/batch/delete", json={"ids": [m2["id"], m3["id"]]})
    assert batch_del.status_code == 200
    assert auth_client.get("/cuentas/resumen").json()["activos"] == 1000000.0
    assert [x["id"] for x in auth_client.get("/flujo/").json()] == [m1["id"]]


def test_paginated_transactions_by_account_and_date_range(auth_client):
    acc = auth_client.post(
        "/cuentas/", json={"nombre": "Cuenta Paginada", "tipo": "banco", "saldo_inicial": 0}
    ).json()
    cat_inc = auth_client.post(
        "/categorias/", json={"nombre": "Ingreso", "tipo_movimiento": "Ingreso"}
    ).json()
    cat_exp = auth_client.post(
        "/categorias/", json={"nombre": "Gasto", "tipo_movimiento": "Egreso"}
    ).json()

    # Create 12 movements in May 2026 (2 incomes of 1000 + 10 expenses of 100)
    for i in range(1, 13):
        is_income = i in (1, 2)
        auth_client.post(
            "/flujo/",
            json={
                "fecha": f"2026-05-{i:02d}",
                "descripcion": f"Mov {i}",
                "categoria_id": cat_inc["id"] if is_income else cat_exp["id"],
                "cuenta_id": acc["id"],
                "tipo_movimiento": "Ingreso" if is_income else "Egreso",
                "tipo_egreso": None if is_income else "Variable",
                "estado": "Confirmado",
                "monto": 1000 if is_income else 100,
            },
        )
    # Create 1 older movement outside May 2026
    auth_client.post(
        "/flujo/",
        json={
            "fecha": "2026-01-15",
            "descripcion": "Antiguo",
            "categoria_id": cat_exp["id"],
            "cuenta_id": acc["id"],
            "tipo_movimiento": "Egreso",
            "tipo_egreso": "Variable",
            "estado": "Confirmado",
            "monto": 500,
        },
    )

    p1 = auth_client.get(
        "/flujo/paginated",
        params={
            "cuenta_id": acc["id"],
            "fecha_inicio": "2026-05-01",
            "fecha_fin": "2026-05-31",
            "page": 1,
            "page_size": 10,
            "include_transfers": True,
        },
    )
    assert p1.status_code == 200
    body1 = p1.json()
    assert len(body1["items"]) == 10
    assert body1["total"] == 12
    assert body1["page"] == 1
    assert body1["page_size"] == 10
    assert body1["total_pages"] == 2
    assert body1["total_ingresos"] == 2000.0
    assert body1["total_egresos"] == 1000.0
    assert body1["balance_neto"] == 1000.0

    p2 = auth_client.get(
        "/flujo/paginated",
        params={
            "cuenta_id": acc["id"],
            "fecha_inicio": "2026-05-01",
            "fecha_fin": "2026-05-31",
            "page": 2,
            "page_size": 10,
        },
    )
    assert p2.status_code == 200
    body2 = p2.json()
    assert len(body2["items"]) == 2
    assert body2["page"] == 2

    # Filtering by Egreso keeps period totals intact for the summary cards
    exp_only = auth_client.get(
        "/flujo/paginated",
        params={
            "cuenta_id": acc["id"],
            "fecha_inicio": "2026-05-01",
            "fecha_fin": "2026-05-31",
            "tipo_movimiento": "Egreso",
            "page": 1,
            "page_size": 25,
        },
    ).json()
    assert exp_only["total"] == 10
    assert exp_only["total_ingresos"] == 2000.0
    assert exp_only["total_egresos"] == 1000.0

    # Without date range ("Todos") includes the older movement
    all_res = auth_client.get(
        "/flujo/paginated",
        params={"cuenta_id": acc["id"], "page": 1, "page_size": 50},
    ).json()
    assert all_res["total"] == 13
    assert all_res["total_egresos"] == 1500.0
    assert all_res["balance_neto"] == 500.0


def test_transaction_hora_create_edit_default_and_ordering(auth_client):
    acc = auth_client.post(
        "/cuentas/", json={"nombre": "Cuenta Hora", "tipo": "banco", "saldo_inicial": 0}
    ).json()
    cat = auth_client.post(
        "/categorias/", json={"nombre": "Café", "tipo_movimiento": "Egreso"}
    ).json()

    early = auth_client.post(
        "/flujo/",
        json={
            "fecha": "2026-12-30",
            "hora": "08:15",
            "descripcion": "Desayuno",
            "categoria_id": cat["id"],
            "cuenta_id": acc["id"],
            "tipo_movimiento": "Egreso",
            "tipo_egreso": "Variable",
            "estado": "Confirmado",
            "monto": 15000,
        },
    ).json()
    assert early["hora"] == "08:15"

    late = auth_client.post(
        "/flujo/",
        json={
            "fecha": "2026-12-30",
            "hora": "19:45",
            "descripcion": "Cena",
            "categoria_id": cat["id"],
            "cuenta_id": acc["id"],
            "tipo_movimiento": "Egreso",
            "tipo_egreso": "Variable",
            "estado": "Confirmado",
            "monto": 35000,
        },
    ).json()
    assert late["hora"] == "19:45"

    default_hora = auth_client.post(
        "/flujo/",
        json={
            "fecha": "2026-12-29",
            "descripcion": "Sin hora",
            "categoria_id": cat["id"],
            "cuenta_id": acc["id"],
            "tipo_movimiento": "Egreso",
            "tipo_egreso": "Variable",
            "estado": "Confirmado",
            "monto": 5000,
        },
    ).json()
    assert len(default_hora["hora"]) == 5 and ":" in default_hora["hora"]

    # Same-day ordering is descending by hora
    same_day = auth_client.get(
        "/flujo/", params={"fecha_inicio": "2026-12-30", "fecha_fin": "2026-12-30"}
    ).json()
    assert [m["descripcion"] for m in same_day] == ["Cena", "Desayuno"]

    # Edit hora swaps ordering
    upd = auth_client.put(f"/flujo/{early['id']}", json={"hora": "22:30"}).json()
    assert upd["hora"] == "22:30"
    same_day_after = auth_client.get(
        "/flujo/", params={"fecha_inicio": "2026-12-30", "fecha_fin": "2026-12-30"}
    ).json()
    assert [m["descripcion"] for m in same_day_after] == ["Desayuno", "Cena"]


def test_transactions_block_future_confirmed_allow_pending(auth_client):
    from datetime import timedelta
    from core.timezone import today_local

    hoy = today_local()
    futuro = hoy + timedelta(days=3)

    acc = auth_client.post(
        "/cuentas/", json={"nombre": "Cuenta Val", "tipo": "banco", "saldo_inicial": 100000}
    ).json()
    cat = auth_client.post(
        "/categorias/", json={"nombre": "Servicios Val", "tipo_movimiento": "Egreso"}
    ).json()

    # Creating a confirmed movement with future date fails with 400
    bad_create = auth_client.post(
        "/flujo/",
        json={
            "fecha": futuro.isoformat(),
            "descripcion": "Futuro confirmado",
            "categoria_id": cat["id"],
            "cuenta_id": acc["id"],
            "tipo_movimiento": "Egreso",
            "tipo_egreso": "Variable",
            "estado": "Confirmado",
            "monto": 20000,
        },
    )
    assert bad_create.status_code == 400

    # Creating a pending movement with future date succeeds
    pending = auth_client.post(
        "/flujo/",
        json={
            "fecha": futuro.isoformat(),
            "descripcion": "Futuro pendiente",
            "categoria_id": cat["id"],
            "cuenta_id": acc["id"],
            "tipo_movimiento": "Egreso",
            "tipo_egreso": "Variable",
            "estado": "Pendiente",
            "monto": 20000,
        },
    )
    assert pending.status_code == 200
    mov_id = pending.json()["id"]

    # Confirming without lowering date fails with 400
    bad_confirm = auth_client.put(f"/flujo/{mov_id}", json={"estado": "Confirmado"})
    assert bad_confirm.status_code == 400

    # Batch confirming future pending movement fails with 400
    bad_batch = auth_client.post(
        "/flujo/batch/update", json={"ids": [mov_id], "estado": "Confirmado"}
    )
    assert bad_batch.status_code == 400

    # Confirming with fecha = today succeeds
    ok_confirm = auth_client.put(
        f"/flujo/{mov_id}", json={"estado": "Confirmado", "fecha": hoy.isoformat()}
    )
    assert ok_confirm.status_code == 200
    assert ok_confirm.json()["estado"] == "Confirmado"
    assert ok_confirm.json()["fecha"] == hoy.isoformat()
