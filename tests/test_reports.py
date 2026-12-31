def test_dashboard_and_reports_exclude_transfers_and_export_csv_json(auth_client):
    # Empty period: savings rate must be None (not 0)
    empty = auth_client.get("/reportes/dashboard?range=1M&year=2026&month=5")
    assert empty.status_code == 200
    assert empty.json()["kpis"]["tasa_ahorro"] is None

    acc1 = auth_client.post(
        "/cuentas/", json={"nombre": "Banco", "tipo": "banco", "saldo_inicial": 0}
    ).json()
    acc2 = auth_client.post(
        "/cuentas/", json={"nombre": "Ahorros", "tipo": "ahorro", "saldo_inicial": 0}
    ).json()
    cat_inc = auth_client.post(
        "/categorias/", json={"nombre": "Salario", "tipo_movimiento": "Ingreso"}
    ).json()
    cat_exp = auth_client.post(
        "/categorias/", json={"nombre": "Comida", "tipo_movimiento": "Egreso"}
    ).json()

    auth_client.post(
        "/flujo/",
        json={
            "fecha": "2026-05-02",
            "descripcion": "Sueldo",
            "categoria_id": cat_inc["id"],
            "cuenta_id": acc1["id"],
            "tipo_movimiento": "Ingreso",
            "estado": "Confirmado",
            "monto": 2000000,
        },
    )
    auth_client.post(
        "/flujo/",
        json={
            "fecha": "2026-05-10",
            "descripcion": "Mercado",
            "categoria_id": cat_exp["id"],
            "cuenta_id": acc1["id"],
            "tipo_movimiento": "Egreso",
            "tipo_egreso": "Variable",
            "estado": "Confirmado",
            "monto": 500000,
        },
    )
    # Transfer inside May 2026 MUST be excluded from KPIs, category breakdown, and export
    auth_client.post(
        "/transferencias/",
        json={
            "created_at": "2026-05-12T10:00:00Z",
            "cuenta_origen_id": acc1["id"],
            "cuenta_destino_id": acc2["id"],
            "monto": 500000,
            "descripcion": "Traslado interno",
        },
    )

    dash = auth_client.get("/reportes/dashboard?range=1M&year=2026&month=5")
    assert dash.status_code == 200
    kpis = dash.json()["kpis"]
    assert kpis["ingresos"] == 2000000.0
    assert kpis["egresos"] == 500000.0
    assert kpis["balance_neto"] == 1500000.0
    assert kpis["tasa_ahorro"] == 75.0
    assert kpis["patrimonio_neto"] == 1500000.0

    # Category breakdown excludes internal transfers
    cat_names = [c["categoria"] for c in dash.json()["desglose_categorias"]]
    assert cat_names == ["Comida"]

    # Range 6M works
    r6 = auth_client.get("/reportes/dashboard?range=6M&year=2026&month=5")
    assert r6.status_code == 200
    assert len(r6.json()["flujo_caja"]) == 6

    # Summary reports
    rep = auth_client.get("/reportes/resumen?fecha_inicio=2026-05-01&fecha_fin=2026-05-31")
    assert rep.status_code == 200
    rep_body = rep.json()
    assert rep_body["ingresos"] == 2000000.0
    assert rep_body["egresos"] == 500000.0
    assert rep_body["ritmo_gasto"]["proyeccion_mensual"] > 0

    # Exports exclude internal transfers
    csv_res = auth_client.get("/reportes/export?format=csv&fecha_inicio=2026-05-01&fecha_fin=2026-05-31")
    assert csv_res.status_code == 200
    assert "text/csv" in csv_res.headers["content-type"]
    assert "Mercado" in csv_res.text
    assert "Traslado interno" not in csv_res.text

    json_res = auth_client.get("/reportes/export?format=json&fecha_inicio=2026-05-01&fecha_fin=2026-05-31")
    assert json_res.status_code == 200
    descs = [row["descripcion"] for row in json_res.json()["movimientos"]]
    assert "Traslado interno" not in descs
    assert "Mercado" in descs


def test_reports_category_breakdown_color_and_income_filter(auth_client):
    acc = auth_client.post(
        "/cuentas/", json={"nombre": "Cuenta Color", "tipo": "banco", "saldo_inicial": 0}
    ).json()
    cat_inc = auth_client.post(
        "/categorias/",
        json={"nombre": "Consultoría", "tipo_movimiento": "Ingreso", "color": "#0EA5E9"},
    ).json()
    cat_exp = auth_client.post(
        "/categorias/",
        json={"nombre": "Ocio", "tipo_movimiento": "Egreso", "color": "#A855F7"},
    ).json()

    auth_client.post(
        "/flujo/",
        json={
            "fecha": "2026-05-05",
            "descripcion": "Pago proyecto",
            "categoria_id": cat_inc["id"],
            "cuenta_id": acc["id"],
            "tipo_movimiento": "Ingreso",
            "estado": "Confirmado",
            "monto": 900000,
        },
    )
    auth_client.post(
        "/flujo/",
        json={
            "fecha": "2026-05-06",
            "descripcion": "Cine",
            "categoria_id": cat_exp["id"],
            "cuenta_id": acc["id"],
            "tipo_movimiento": "Egreso",
            "tipo_egreso": "Variable",
            "estado": "Confirmado",
            "monto": 120000,
        },
    )

    rep_all = auth_client.get("/reportes/resumen?fecha_inicio=2026-05-01&fecha_fin=2026-05-31").json()
    assert rep_all["por_categoria"] == [
        {
            "categoria_id": cat_exp["id"],
            "categoria": "Ocio",
            "color": "#A855F7",
            "monto": 120000.0,
            "porcentaje": 100.0,
        }
    ]

    rep_inc = auth_client.get(
        "/reportes/resumen?fecha_inicio=2026-05-01&fecha_fin=2026-05-31&tipo_movimiento=Ingreso"
    ).json()
    assert rep_inc["por_categoria"] == [
        {
            "categoria_id": cat_inc["id"],
            "categoria": "Consultoría",
            "color": "#0EA5E9",
            "monto": 900000.0,
            "porcentaje": 100.0,
        }
    ]


def test_reports_evolved_aggregations_and_period_comparison(auth_client):
    acc1 = auth_client.post(
        "/cuentas/", json={"nombre": "Bancolombia", "tipo": "banco", "color": "#0EA5E9", "saldo_inicial": 0}
    ).json()
    acc2 = auth_client.post(
        "/cuentas/", json={"nombre": "Nequi", "tipo": "banco", "color": "#A855F7", "saldo_inicial": 0}
    ).json()
    cat_inc = auth_client.post(
        "/categorias/", json={"nombre": "Salario", "tipo_movimiento": "Ingreso", "color": "#10B981"}
    ).json()
    cat_rent = auth_client.post(
        "/categorias/", json={"nombre": "Vivienda", "tipo_movimiento": "Egreso", "color": "#6366F1"}
    ).json()
    cat_food = auth_client.post(
        "/categorias/", json={"nombre": "Alimentación", "tipo_movimiento": "Egreso", "color": "#F43F5E"}
    ).json()

    # Previous period (April 2026): 1,000,000 income, 400,000 expense
    auth_client.post(
        "/flujo/",
        json={
            "fecha": "2026-04-10",
            "descripcion": "Sueldo abril",
            "categoria_id": cat_inc["id"],
            "cuenta_id": acc1["id"],
            "tipo_movimiento": "Ingreso",
            "estado": "Confirmado",
            "monto": 1000000,
        },
    )
    auth_client.post(
        "/flujo/",
        json={
            "fecha": "2026-04-12",
            "descripcion": "Mercado abril",
            "categoria_id": cat_food["id"],
            "cuenta_id": acc2["id"],
            "tipo_movimiento": "Egreso",
            "tipo_egreso": "Variable",
            "estado": "Confirmado",
            "monto": 400000,
        },
    )

    # Current period (May 2026): 1,500,000 income, 600,000 expense (400k fixed + 200k variable)
    auth_client.post(
        "/flujo/",
        json={
            "fecha": "2026-05-01",
            "descripcion": "Sueldo mayo",
            "categoria_id": cat_inc["id"],
            "cuenta_id": acc1["id"],
            "tipo_movimiento": "Ingreso",
            "estado": "Confirmado",
            "monto": 1500000,
        },
    )
    auth_client.post(
        "/flujo/",
        json={
            "fecha": "2026-05-02",
            "descripcion": "Arriendo",
            "categoria_id": cat_rent["id"],
            "cuenta_id": acc1["id"],
            "tipo_movimiento": "Egreso",
            "tipo_egreso": "Fijo",
            "estado": "Confirmado",
            "monto": 400000,
        },
    )
    auth_client.post(
        "/flujo/",
        json={
            "fecha": "2026-05-04",
            "descripcion": "Supermercado",
            "categoria_id": cat_food["id"],
            "cuenta_id": acc2["id"],
            "tipo_movimiento": "Egreso",
            "tipo_egreso": "Variable",
            "estado": "Confirmado",
            "monto": 200000,
        },
    )

    rep = auth_client.get("/reportes/resumen?fecha_inicio=2026-05-01&fecha_fin=2026-05-31").json()

    # Daily grouping for <= 35 days
    assert len(rep["flujo_caja"]) == 3

    # Period comparison (April is 30 days, prev window for 31 days is 2026-03-31..2026-04-30)
    comp = rep["comparativa_anterior"]
    assert comp["ingresos_anterior"] == 1000000.0
    assert comp["egresos_anterior"] == 400000.0
    assert comp["variacion_ingresos_pct"] == 50.0
    assert comp["variacion_egresos_pct"] == 50.0

    # Fixed vs variable split
    fv = {item["tipo"]: item for item in rep["fijos_vs_variables"]}
    assert fv["Fijo"]["monto"] == 400000.0
    assert fv["Fijo"]["cantidad"] == 1
    assert fv["Variable"]["monto"] == 200000.0
    assert fv["Variable"]["cantidad"] == 1

    # Weekday pattern always has 7 days (0=Mon..6=Sun)
    assert len(rep["por_dia_semana"]) == 7
    # 2026-05-04 is Monday (weekday 0)
    assert rep["por_dia_semana"][0]["monto"] == 200000.0

    # Account breakdown
    acc_map = {a["cuenta"]: a for a in rep["por_cuenta"]}
    assert acc_map["Bancolombia"]["ingresos"] == 1500000.0
    assert acc_map["Bancolombia"]["egresos"] == 400000.0
    assert acc_map["Bancolombia"]["color"] == "#0EA5E9"
    assert acc_map["Nequi"]["egresos"] == 200000.0

    # Top expenses ordered desc
    assert rep["top_gastos"][0]["descripcion"] == "Arriendo"
    assert rep["top_gastos"][0]["monto"] == 400000.0
    assert rep["top_gastos"][1]["descripcion"] == "Supermercado"

    # Empty period comparison returns None for variations
    empty = auth_client.get("/reportes/resumen?fecha_inicio=2025-01-01&fecha_fin=2025-01-31").json()
    assert empty["comparativa_anterior"]["variacion_ingresos_pct"] is None
    assert empty["tasa_ahorro"] is None


def test_dashboard_range_updates_kpis_and_category_breakdown(auth_client):
    acc1 = auth_client.post(
        "/cuentas/", json={"nombre": "Banco Principal", "tipo": "banco", "saldo_inicial": 0}
    ).json()
    acc2 = auth_client.post(
        "/cuentas/", json={"nombre": "Ahorros", "tipo": "ahorro", "saldo_inicial": 0}
    ).json()
    cat_inc = auth_client.post(
        "/categorias/", json={"nombre": "Salario", "tipo_movimiento": "Ingreso"}
    ).json()
    cat_old = auth_client.post(
        "/categorias/", json={"nombre": "Viajes", "tipo_movimiento": "Egreso"}
    ).json()
    cat_mid = auth_client.post(
        "/categorias/", json={"nombre": "Salud", "tipo_movimiento": "Egreso"}
    ).json()
    cat_month = auth_client.post(
        "/categorias/", json={"nombre": "Servicios", "tipo_movimiento": "Egreso"}
    ).json()
    cat_week = auth_client.post(
        "/categorias/", json={"nombre": "Comida", "tipo_movimiento": "Egreso"}
    ).json()

    movements = [
        # 10 months before 2026-10 (inside 1A only: 2025-11..2026-10)
        ("2025-12-10", "Bono anual", cat_inc["id"], "Ingreso", 500000),
        ("2025-12-15", "Vuelo", cat_old["id"], "Egreso", 200000),
        # 3 months before 2026-10 (inside 6M and 1A: 2026-05..2026-10)
        ("2026-07-05", "Salario julio", cat_inc["id"], "Ingreso", 1000000),
        ("2026-07-10", "Consulta", cat_mid["id"], "Egreso", 300000),
        # Early in 2026-10 (inside 1M, 6M, 1A — outside 7D 2026-10-25..2026-10-31)
        ("2026-10-02", "Salario octubre", cat_inc["id"], "Ingreso", 2000000),
        ("2026-10-05", "Energía", cat_month["id"], "Egreso", 400000),
        # Inside 7D (2026-10-25..2026-10-31)
        ("2026-10-28", "Freelance", cat_inc["id"], "Ingreso", 400000),
        ("2026-10-29", "Mercado", cat_week["id"], "Egreso", 100000),
    ]
    for fecha, desc, cat_id, tipo, monto in movements:
        auth_client.post(
            "/flujo/",
            json={
                "fecha": fecha,
                "descripcion": desc,
                "categoria_id": cat_id,
                "cuenta_id": acc1["id"],
                "tipo_movimiento": tipo,
                "tipo_egreso": "Variable" if tipo == "Egreso" else None,
                "estado": "Confirmado",
                "monto": monto,
            },
        )

    # Internal transfer in last 7D must stay excluded across ALL ranges
    auth_client.post(
        "/transferencias/",
        json={
            "created_at": "2026-10-29T12:00:00Z",
            "cuenta_origen_id": acc1["id"],
            "cuenta_destino_id": acc2["id"],
            "monto": 250000,
            "descripcion": "Transferencia interna",
        },
    )

    d7 = auth_client.get("/reportes/dashboard?range=7D&year=2026&month=10").json()
    assert d7["fecha_inicio"] == "2026-10-25"
    assert d7["fecha_fin"] == "2026-10-31"
    assert d7["kpis"] == {
        "patrimonio_neto": 300000.0,
        "ingresos": 400000.0,
        "egresos": 100000.0,
        "balance_neto": 300000.0,
        "tasa_ahorro": 75.0,
    }
    assert [c["categoria"] for c in d7["desglose_categorias"]] == ["Comida"]

    d1m = auth_client.get("/reportes/dashboard?range=1M&year=2026&month=10").json()
    assert d1m["fecha_inicio"] == "2026-10-01"
    assert d1m["fecha_fin"] == "2026-10-31"
    assert d1m["kpis"] == {
        "patrimonio_neto": 1900000.0,
        "ingresos": 2400000.0,
        "egresos": 500000.0,
        "balance_neto": 1900000.0,
        "tasa_ahorro": 79.2,
    }
    assert [c["categoria"] for c in d1m["desglose_categorias"]] == ["Servicios", "Comida"]

    d6m = auth_client.get("/reportes/dashboard?range=6M&year=2026&month=10").json()
    assert d6m["fecha_inicio"] == "2026-05-01"
    assert d6m["fecha_fin"] == "2026-10-31"
    assert d6m["kpis"] == {
        "patrimonio_neto": 2600000.0,
        "ingresos": 3400000.0,
        "egresos": 800000.0,
        "balance_neto": 2600000.0,
        "tasa_ahorro": 76.5,
    }
    assert [c["categoria"] for c in d6m["desglose_categorias"]] == ["Servicios", "Salud", "Comida"]

    d1a = auth_client.get("/reportes/dashboard?range=1A&year=2026&month=10").json()
    assert d1a["fecha_inicio"] == "2025-11-01"
    assert d1a["fecha_fin"] == "2026-10-31"
    assert d1a["kpis"] == {
        "patrimonio_neto": 2900000.0,
        "ingresos": 3900000.0,
        "egresos": 1000000.0,
        "balance_neto": 2900000.0,
        "tasa_ahorro": 74.4,
    }
    assert [c["categoria"] for c in d1a["desglose_categorias"]] == [
        "Servicios",
        "Salud",
        "Viajes",
        "Comida",
    ]

