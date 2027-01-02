import json

from services import reportes_ai_service


ALL_SECTIONS = [
    "kpis",
    "flujo_caja",
    "evolucion_patrimonio",
    "por_categoria",
    "fijos_vs_variables",
    "por_dia_semana",
    "por_cuenta",
    "top_gastos",
]


def test_analizar_seccion_via_bridge_and_no_pii(auth_client, monkeypatch):
    banco = auth_client.post(
        "/cuentas/",
        json={"nombre": "Bancolombia", "tipo": "banco", "saldo_inicial": 1000000},
    ).json()
    cat = auth_client.post(
        "/categorias/", json={"nombre": "Alimentación", "tipo_movimiento": "Egreso"}
    ).json()
    auth_client.post(
        "/flujo/",
        json={
            "fecha": "2026-12-10",
            "descripcion": "Mercado",
            "categoria_id": cat["id"],
            "cuenta_id": banco["id"],
            "tipo_movimiento": "Egreso",
            "tipo_egreso": "Variable",
            "estado": "Confirmado",
            "monto": 250000,
        },
    )

    captured_prompt = ""

    def _fake_bridge(prompt: str) -> str:
        nonlocal captured_prompt
        captured_prompt = prompt
        return json.dumps(
            {
                "titulo": "Resumen del mes",
                "explicacion": "En diciembre gastaste $250.000 en alimentación.",
                "puntos_clave": ["Gasto total: $250.000", "Sin ingresos registrados en el rango"],
                "recomendaciones": ["Registra tus ingresos para calcular tu tasa de ahorro real."],
            }
        )

    monkeypatch.setattr(reportes_ai_service.settings, "antigravity_bridge_url", "http://bridge:8008")
    monkeypatch.setattr(reportes_ai_service.settings, "gemini_api_key", None)
    monkeypatch.setattr(reportes_ai_service, "_call_bridge", _fake_bridge)

    res = auth_client.post(
        "/reportes/analizar-seccion",
        json={
            "seccion": "kpis",
            "fecha_inicio": "2026-12-01",
            "fecha_fin": "2026-12-31",
            "idioma": "es",
            "forzar_regeneracion": True,
        },
    )
    assert res.status_code == 200
    body = res.json()
    assert body["origen"] == "antigravity_bridge"
    assert body["seccion"] == "kpis"
    assert body["titulo"] == "Resumen del mes"
    assert len(body["puntos_clave"]) == 2
    assert len(body["recomendaciones"]) == 1
    # Verify no user email/id PII leaked into the prompt
    assert "@" not in captured_prompt
    assert "TST" not in captured_prompt


def test_analizar_seccion_fallback_rules_all_sections(auth_client, monkeypatch):
    def _boom(prompt: str) -> str:
        raise RuntimeError("bridge unavailable")

    monkeypatch.setattr(reportes_ai_service.settings, "antigravity_bridge_url", "http://bridge:8008")
    monkeypatch.setattr(reportes_ai_service.settings, "gemini_api_key", None)
    monkeypatch.setattr(reportes_ai_service, "_call_bridge", _boom)

    for sec in ALL_SECTIONS:
        res = auth_client.post(
            "/reportes/analizar-seccion",
            json={
                "seccion": sec,
                "fecha_inicio": "2026-12-01",
                "fecha_fin": "2026-12-31",
                "idioma": "es",
                "forzar_regeneracion": True,
            },
        )
        assert res.status_code == 200, f"Failed for section {sec}"
        data = res.json()
        assert data["origen"] == "reglas"
        assert data["seccion"] == sec
        assert data["explicacion"]
        assert len(data["recomendaciones"]) >= 1


def test_analizar_seccion_requires_auth(client):
    unauth = client.post(
        "/reportes/analizar-seccion",
        json={
            "seccion": "kpis",
            "fecha_inicio": "2026-12-01",
            "fecha_fin": "2026-12-31",
        },
    )
    assert unauth.status_code in (401, 403)


def test_analizar_seccion_validation(auth_client):
    bad = auth_client.post(
        "/reportes/analizar-seccion",
        json={
            "seccion": "seccion_inexistente",
            "fecha_inicio": "2026-12-01",
            "fecha_fin": "2026-12-31",
        },
    )
    assert bad.status_code == 422
