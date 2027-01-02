from datetime import date, timedelta

from core.timezone import today_local
from models.usuario import Usuario
from security_tokens import create_access_token, get_password_hash
from services.bancolombia_pdf_parser import parse_bancolombia_statement_text

VISA_SAMPLE_TEXT = """
Tarjeta: ************0346
Información de la Tarjeta *0346
Moneda: PESOS
Deuda a la fecha de corte:
$5.027.091,00
Cupo total: $ 4.600.000,00
Disponible: $ 0,00
Periodo facturado
16 nov - 15 dic. 2026
Pago Total:
$ 5.027.091,00
Pagar antes de:
ene. 04, 2027
Pago mínimo:
$ 520.237,00
+ Saldo anterior $ 4.620.973,10
+ Compras del mes $ 970.257,40
+ Intereses de mora $ 0,00
+ Intereses corrientes $ 82.830,34
+ Avances $ 0,00
+ Otros cargos $ 23.030,00
(-) Pagos / abonos $ 670.000,00
Compra 2 - 36 cuotas 2.1594% 29.2230%
15/12/2026 INTERESES CORRIENTES $ 82.830,34 $ 82.830,34 $ 0,00
000000 15/12/2026 CUOTA DE MANEJO $ 23.030,00 $ 23.030,00 $ 0,00
082935 10/12/2026 UNIDROGAS $ 103.800,00 1/2 $ 51.900,00 2,1594 % 29,2230 % $ 51.900,00
065917 30/11/2026 ANTHROPIC* CLAUDE SUB $ 73.343,87 1/36 $ 2.037,33 2,1003 % 28,3288 % $ 71.306,54
VR MONEDA ORIG 20.0 US
028403 20/11/2026 ABONO SUCURSAL VIRTUAL $ -670.000,00 $ -670.000,00 $ 0,00
042615 05/11/2026 AVANCE SUCURSAL VIRTUAL $ 2.000.000,00 2/24 $ 83.333,33 2,1003 % 28,3288 % $ 1.833.333,34
016769 25/10/2026 MERCPAGO MERCADOLIBRE $ 183.942,00 2/3 $ 61.314,00 0,0000 % 00,0000 % $ 61.314,00
"""

AMEX_SAMPLE_TEXT = """
Tarjeta: ***********5696
Información de la Tarjeta *5696
Moneda: DOLARES
Deuda a la fecha de corte:
$0,00
Cupo total: $ 18.400.000,00
Disponible: $ 12.295.580,47
Información de la Tarjeta *5696
Moneda: PESOS
Deuda a la fecha de corte:
$6.104.420,00
Cupo total: $ 18.400.000,00
Disponible: $ 12.295.580,47
Periodo facturado
16 nov - 15 dic. 2026
Pago Total:
$ 6.104.420,00
Pagar antes de:
ene. 04, 2027
Pago mínimo:
$ 914.843,00
+ Saldo anterior $ 3.219.682,15
+ Compras del mes $ 1.065.023,00
+ Intereses de mora $ 0,00
+ Intereses corrientes $ 82.319,38
+ Avances $ 2.000.000,00
+ Otros cargos $ 37.395,00
(-) Pagos / abonos $ 300.000,00
Compra 2 - 36 cuotas 2.1594% 29.2230%
000000 15/12/2026 CUOTA DE MANEJO $ 30.555,00 $ 30.555,00 $ 0,00
889008 30/11/2026 MERCADO PAGO COLOMBIA $ 124.900,00 1/2 $ 62.450,00 0,0000 % 00,0000 % $ 62.450,00
509535 08/10/2026 AVANCE SUCURSAL VIRTUAL $ 3.500.000,00 3/24 $ 145.833,33 2,1155 % 28,5582 % $ 2.773.848,82
"""


def test_bancolombia_parser_visa_and_amex():
    visa = parse_bancolombia_statement_text(VISA_SAMPLE_TEXT)
    assert visa["ultimos_digitos"] == "0346"
    assert visa["cupo_total"] == 4600000.0
    assert visa["pago_total"] == 5027091.0
    assert visa["pago_minimo"] == 520237.0
    assert visa["periodo_inicio"] == date(2026, 11, 16)
    assert visa["periodo_fin"] == date(2026, 12, 15)
    assert visa["fecha_limite_pago"] == date(2027, 1, 4)
    assert visa["cuota_manejo_detectada"] == 23030.0
    assert visa["tasa_mensual_default"] == 2.1594
    assert visa["tasa_ea_default"] == 29.223

    claude = next(m for m in visa["movimientos"] if "ANTHROPIC" in m["descripcion"])
    assert claude["moneda_original"] == "USD"
    assert claude["valor_moneda_original"] == 20.0
    assert claude["incluir"] is True

    avance = next(m for m in visa["movimientos"] if "AVANCE" in m["descripcion"])
    assert avance["tipo_operacion"] == "avance"
    assert avance["cuota_actual"] == 2
    assert avance["num_cuotas"] == 24

    merc = next(m for m in visa["movimientos"] if "MERCADOLIBRE" in m["descripcion"])
    assert merc["tasa_mensual"] == 0.0
    assert merc["incluir"] is True

    abono = next(m for m in visa["movimientos"] if "ABONO" in m["descripcion"])
    assert abono["es_cargo_resumen"] is True
    assert abono["incluir"] is False

    # Amex skips USD $0 block and extracts PESOS block cleanly
    amex = parse_bancolombia_statement_text(AMEX_SAMPLE_TEXT)
    assert amex["ultimos_digitos"] == "5696"
    assert amex["pago_total"] == 6104420.0
    assert amex["pago_minimo"] == 914843.0
    assert amex["cuota_manejo_detectada"] == 30555.0
    assert len([m for m in amex["movimientos"] if m["incluir"]]) == 2
    assert not any("saldo en USD" in a for a in amex["advertencias"])


def test_credit_card_projection_manual_overrides_simulator_payment_and_calendar(
    auth_client, db_session
):
    hoy = today_local()

    # Create bank account (source for payment) and credit card
    banco = auth_client.post(
        "/cuentas/",
        json={"nombre": "Bancolombia Ahorros", "tipo": "banco", "saldo_inicial": 3000000},
    ).json()
    card = auth_client.post(
        "/cuentas/",
        json={
            "nombre": "Visa Bancolombia",
            "tipo": "tarjeta_credito",
            "cupo_credito": 4600000,
            "dia_corte": 15,
            "dia_pago": 4,
            "tasa_mensual_default": 2.1594,
            "cuota_manejo_mensual": 23030,
            "comision_avance_default": 6840,
            "ultimos_digitos": "0346",
        },
    ).json()
    assert card["tasa_ea_default"] > 29.0

    cat_exp = auth_client.post(
        "/categorias/", json={"nombre": "Tecnología TC", "tipo_movimiento": "Egreso"}
    ).json()

    # Create expense from /flujo/ with installments -> automatically creates plan
    flujo_res = auth_client.post(
        "/flujo/",
        json={
            "fecha": hoy.isoformat(),
            "descripcion": "Monitor 12 cuotas",
            "categoria_id": cat_exp["id"],
            "cuenta_id": card["id"],
            "tipo_movimiento": "Egreso",
            "tipo_egreso": "Variable",
            "estado": "Confirmado",
            "monto": 1200000,
            "num_cuotas": 12,
        },
    )
    assert flujo_res.status_code == 200

    # Manual plan at 0% interest (convenio)
    plan0 = auth_client.post(
        f"/tarjetas/{card['id']}/planes",
        json={
            "descripcion": "MercadoLibre Sin Interes",
            "tipo_operacion": "compra",
            "fecha_compra": (hoy - timedelta(days=30)).isoformat(),
            "valor_original": 300000,
            "num_cuotas": 3,
            "cuota_actual": 1,
            "cuota_capital": 100000,
            "saldo_pendiente": 200000,
            "tasa_mensual": 0,
        },
    )
    assert plan0.status_code == 200

    detalle = auth_client.get(f"/tarjetas/{card['id']}?meses=12").json()
    assert detalle["tarjeta"]["planes_activos"] == 2
    assert detalle["tarjeta"]["deuda_planes"] == 1400000.0
    c1 = detalle["proyeccion"][0]
    assert c1["cuota_manejo"] == 23030.0
    # Verify fundamental Bancolombia identity: pago_total = pago_minimo + saldo_restante_antes_extra
    assert abs(c1["pago_total_calculado"] - (c1["pago_minimo_calculado"] + c1["saldo_final"])) <= 1.0

    # Simulator: extra payment lowers total interest and months
    sim = auth_client.post(
        f"/tarjetas/{card['id']}/simular",
        json={"abono_extra_mensual": 300000, "max_meses": 24},
    ).json()
    assert sim["meses_simulado"] < sim["meses_base"]
    assert sim["ahorro_intereses"] > 0

    # Manual override on cutoff cycle
    target_fin = c1["periodo_fin"]
    target_pago = c1["fecha_limite_pago"]
    override_res = auth_client.put(
        f"/tarjetas/{card['id']}/cortes",
        json={
            "periodo_fin": target_fin,
            "fecha_limite_pago": target_pago,
            "pago_minimo_manual": 250000,
            "pago_total_manual": 1500000,
            "notas": "Ajustado contra extracto",
        },
    )
    assert override_res.status_code == 200
    assert override_res.json()["tiene_ajuste_manual"] is True
    assert override_res.json()["pago_minimo_efectivo"] == 250000.0

    # Calendar includes credit card due date with manual adjusted values
    pago_date = date.fromisoformat(target_pago)
    cal = auth_client.get(
        f"/calendario/mes?year={pago_date.year}&month={pago_date.month}"
    ).json()
    v_match = [v for v in cal["vencimientos_tarjetas"] if v["cuenta_id"] == card["id"]]
    assert len(v_match) == 1
    assert v_match[0]["pago_minimo"] == 250000.0
    assert v_match[0]["tiene_ajuste_manual"] is True

    # Reset manual adjustment back to automatic
    reset_res = auth_client.put(
        f"/tarjetas/{card['id']}/cortes",
        json={"periodo_fin": target_fin, "limpiar_ajustes_manuales": True},
    )
    assert reset_res.status_code == 200
    assert reset_res.json()["tiene_ajuste_manual"] is False

    # Future payment date must be rejected with 400
    bad_pay = auth_client.post(
        f"/tarjetas/{card['id']}/registrar-pago",
        json={
            "modo": "minimo",
            "fecha": (hoy + timedelta(days=5)).isoformat(),
            "cuenta_origen_id": banco["id"],
        },
    )
    assert bad_pay.status_code == 400

    # Real minimum payment succeeds and creates transfer
    ok_pay = auth_client.post(
        f"/tarjetas/{card['id']}/registrar-pago",
        json={
            "modo": "personalizado",
            "monto": 250000,
            "fecha": hoy.isoformat(),
            "periodo_fin": target_fin,
            "cuenta_origen_id": banco["id"],
        },
    )
    assert ok_pay.status_code == 200
    assert ok_pay.json()["transferencia_id"] is not None
    assert ok_pay.json()["deuda_planes_restante"] < 1400000.0

    # User isolation: another user gets 404
    other = Usuario(
        id="TST000077",
        nombre="Otro",
        apellido="TC",
        correo="otro.tc@example.com",
        telefono="3007778899",
        password=get_password_hash("OtherPass123!"),
        verificado=True,
        rol="user",
    )
    db_session.add(other)
    db_session.flush()
    other_headers = {"Authorization": f"Bearer {create_access_token(other.id, other.rol)}"}
    assert auth_client.get(f"/tarjetas/{card['id']}", headers=other_headers).status_code == 404
    assert auth_client.delete(
        f"/tarjetas/{card['id']}/planes/{plan0.json()['id']}", headers=other_headers
    ).status_code == 404


def test_extracto_pdf_rejects_invalid_file_and_confirm_is_idempotent(auth_client):
    card = auth_client.post(
        "/cuentas/",
        json={"nombre": "Visa Import", "tipo": "tarjeta_credito", "cupo_credito": 1000000},
    ).json()

    # Non-PDF rejected
    bad_upload = auth_client.post(
        f"/tarjetas/{card['id']}/extracto/preview",
        files={"file": ("fake.txt", b"not a pdf", "text/plain")},
    )
    assert bad_upload.status_code == 400

    payload = {
        "ultimos_digitos": "0346",
        "cupo_total": 4600000,
        "periodo_inicio": "2026-11-16",
        "periodo_fin": "2026-12-15",
        "fecha_limite_pago": "2027-01-04",
        "pago_total": 5027091,
        "pago_minimo": 520237,
        "saldo_anterior": 4620973.10,
        "intereses_corrientes": 82830.34,
        "otros_cargos": 23030,
        "pagos_abonos": 670000,
        "cuota_manejo_mensual": 23030,
        "tasa_mensual_default": 2.1594,
        "actualizar_config_tarjeta": True,
        "reconciliar_saldos": True,
        "movimientos": [
            {
                "numero_autorizacion": "082935",
                "fecha_compra": "2026-12-10",
                "descripcion": "UNIDROGAS",
                "tipo_operacion": "compra",
                "valor_original": 103800,
                "cuota_actual": 1,
                "num_cuotas": 2,
                "cuota_capital": 51900,
                "tasa_mensual": 2.1594,
                "tasa_ea": 29.223,
                "saldo_pendiente": 51900,
                "incluir": True,
                "es_cargo_resumen": False,
            }
        ],
    }

    first = auth_client.post(f"/tarjetas/{card['id']}/extracto/confirmar", json=payload)
    assert first.status_code == 200
    assert first.json()["planes_creados"] == 1
    assert first.json()["planes_actualizados"] == 0

    second = auth_client.post(f"/tarjetas/{card['id']}/extracto/confirmar", json=payload)
    assert second.status_code == 200
    assert second.json()["planes_creados"] == 0
    assert second.json()["planes_actualizados"] == 1

    detalle = auth_client.get(f"/tarjetas/{card['id']}").json()
    assert len(detalle["planes"]) == 1
    assert detalle["tarjeta"]["ultimos_digitos"] == "0346"
    assert detalle["tarjeta"]["dia_corte"] == 15
    assert detalle["tarjeta"]["dia_pago"] == 4


def test_link_existing_flows_to_billed_statement_without_double_deduction(auth_client):
    banco = auth_client.post(
        "/cuentas/",
        json={"nombre": "Bancolombia Link", "tipo": "banco", "saldo_inicial": 3000000},
    ).json()
    card = auth_client.post(
        "/cuentas/",
        json={
            "nombre": "American Express Link",
            "tipo": "tarjeta_credito",
            "cupo_credito": 18400000,
            "dia_corte": 15,
            "dia_pago": 4,
            "tasa_mensual_default": 2.1594,
            "cuota_manejo_mensual": 30555,
            "ultimos_digitos": "5696",
        },
    ).json()
    cat_obl = auth_client.post(
        "/categorias/", json={"nombre": "Obligaciones financieras", "tipo_movimiento": "Egreso"}
    ).json()
    cat_init = auth_client.post(
        "/categorias/", json={"nombre": "Saldo inicial TC", "tipo_movimiento": "Egreso"}
    ).json()

    # Initial card accounting debt = 6,104,420
    auth_client.post(
        "/flujo/",
        json={
            "fecha": "2026-12-15",
            "descripcion": "Saldo inicial Amex",
            "categoria_id": cat_init["id"],
            "cuenta_id": card["id"],
            "tipo_movimiento": "Egreso",
            "tipo_egreso": "Fijo",
            "estado": "Confirmado",
            "monto": 6104420,
        },
    )

    # Confirm billed statement with 2 plans totaling 5,189,577.49
    confirm = auth_client.post(
        f"/tarjetas/{card['id']}/extracto/confirmar",
        json={
            "ultimos_digitos": "5696",
            "cupo_total": 18400000,
            "periodo_inicio": "2026-11-16",
            "periodo_fin": "2026-12-15",
            "fecha_limite_pago": "2027-01-04",
            "pago_total": 6104420,
            "pago_minimo": 914843,
            "intereses_corrientes": 82319.38,
            "otros_cargos": 37395,
            "actualizar_config_tarjeta": True,
            "reconciliar_saldos": True,
            "movimientos": [
                {
                    "numero_autorizacion": "509535",
                    "fecha_compra": "2026-10-08",
                    "descripcion": "AVANCE SUCURSAL VIRTUAL",
                    "tipo_operacion": "avance",
                    "valor_original": 3500000,
                    "cuota_actual": 3,
                    "num_cuotas": 24,
                    "cuota_capital": 145833.33,
                    "tasa_mensual": 2.1155,
                    "tasa_ea": 28.5582,
                    "saldo_pendiente": 2773848.82,
                    "incluir": True,
                    "es_cargo_resumen": False,
                },
                {
                    "numero_autorizacion": "889008",
                    "fecha_compra": "2026-11-30",
                    "descripcion": "MERCADO PAGO COLOMBIA",
                    "tipo_operacion": "compra",
                    "valor_original": 124900,
                    "cuota_actual": 1,
                    "num_cuotas": 2,
                    "cuota_capital": 62450,
                    "tasa_mensual": 0,
                    "tasa_ea": 0,
                    "saldo_pendiente": 2415728.67,
                    "incluir": True,
                    "es_cargo_resumen": False,
                },
            ],
        },
    )
    assert confirm.status_code == 200

    # Existing payment recorded in Bancolombia (1,000,000)
    flujo_amex = auth_client.post(
        "/flujo/",
        json={
            "fecha": "2026-12-23",
            "descripcion": "AMEX",
            "categoria_id": cat_obl["id"],
            "cuenta_id": banco["id"],
            "tipo_movimiento": "Egreso",
            "tipo_egreso": "Variable",
            "estado": "Confirmado",
            "monto": 1000000,
        },
    ).json()

    # Existing second targeted extra payment (70,000)
    flujo_extra = auth_client.post(
        "/flujo/",
        json={
            "fecha": "2026-12-30",
            "descripcion": "AMEX Claude",
            "categoria_id": cat_obl["id"],
            "cuenta_id": banco["id"],
            "tipo_movimiento": "Egreso",
            "tipo_egreso": "Variable",
            "estado": "Confirmado",
            "monto": 70000,
        },
    ).json()

    # Candidate endpoint suggests AMEX flows
    cands = auth_client.get(f"/tarjetas/{card['id']}/flujos-candidatos").json()
    assert any(c["id"] == flujo_amex["id"] and c["coincidencia_sugerida"] for c in cands)

    # Link 1,000,000 -> 914,843 covers minimum, 85,157 reduces principal (exact math!)
    link1 = auth_client.post(
        f"/tarjetas/{card['id']}/vincular-flujo",
        json={"flujo_id": flujo_amex["id"], "periodo_fin": "2026-12-15"},
    )
    assert link1.status_code == 200
    b1 = link1.json()
    assert b1["monto_a_minimo"] == 914843.0
    assert b1["monto_a_capital"] == 85157.0

    # Duplicate link returns 409
    dup = auth_client.post(
        f"/tarjetas/{card['id']}/vincular-flujo",
        json={"flujo_id": flujo_amex["id"], "periodo_fin": "2026-12-15"},
    )
    assert dup.status_code == 409

    # Target the 0% plan explicitly with 70,000 extra payment
    planes = auth_client.get(f"/tarjetas/{card['id']}").json()["planes"]
    mp_plan = next(p for p in planes if "MERCADO PAGO" in p["descripcion"])
    link2 = auth_client.post(
        f"/tarjetas/{card['id']}/vincular-flujo",
        json={
            "flujo_id": flujo_extra["id"],
            "periodo_fin": "2026-12-15",
            "plan_destino_id": mp_plan["id"],
        },
    )
    assert link2.status_code == 200
    assert link2.json()["monto_a_minimo"] == 0.0
    assert link2.json()["monto_a_capital"] == 70000.0

    # Verify bank balance was NOT double-deducted (3,000,000 - 1,070,000 = 1,930,000)
    cuentas = auth_client.get("/cuentas/").json()
    banco_after = next(c for c in cuentas if c["id"] == banco["id"])
    assert banco_after["saldo"] == 1930000.0

    # Verify card debt matches exactly: 6,104,420 - 1,070,000 = 5,034,420
    det = auth_client.get(f"/tarjetas/{card['id']}").json()
    assert det["tarjeta"]["deuda_contable"] == 5034420.0
    assert round(det["tarjeta"]["deuda_planes"], 2) == 5034420.49
    assert len(det["pagos_vinculados"]) == 2
    assert det["cortes"][0]["estado"] == "pagado"

    # Unlink restores abono & removes link cleanly
    del_res = auth_client.delete(
        f"/tarjetas/{card['id']}/pagos-vinculados/{link2.json()['id']}"
    )
    assert del_res.status_code == 204
    det_after = auth_client.get(f"/tarjetas/{card['id']}").json()
    assert det_after["tarjeta"]["deuda_contable"] == 5104420.0
    assert len(det_after["pagos_vinculados"]) == 1


def test_extracto_preview_gemini_multibank_image_and_fallback(auth_client, monkeypatch):
    import io

    from pypdf import PdfWriter

    import routers.tarjetas as tarjetas_router

    buf = io.BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(72, 72)
    writer.write(buf)
    valid_pdf = buf.getvalue()

    card = auth_client.post(
        "/cuentas/",
        json={"nombre": "Nu Test", "tipo": "tarjeta_credito", "cupo_credito": 3000000},
    ).json()

    fake_nu_preview = {
        "entidad": "Nu Colombia",
        "ultimos_digitos": "4321",
        "moneda_principal": "COP",
        "cupo_total": 3000000.0,
        "deuda_corte": 450000.0,
        "disponible": 2550000.0,
        "periodo_inicio": date(2026, 11, 1),
        "periodo_fin": date(2026, 11, 30),
        "fecha_limite_pago": date(2026, 12, 15),
        "pago_total": 450000.0,
        "pago_minimo": 90000.0,
        "saldo_anterior": 0.0,
        "compras_mes": 450000.0,
        "intereses_corrientes": 0.0,
        "intereses_mora": 0.0,
        "avances": 0.0,
        "otros_cargos": 0.0,
        "pagos_abonos": 0.0,
        "cuota_manejo_detectada": 0.0,
        "tasa_mensual_default": 1.9,
        "tasa_ea_default": 25.34,
        "movimientos": [
            {
                "numero_autorizacion": "NU1234",
                "fecha_compra": date(2026, 11, 10),
                "descripcion": "RESTAURANTE PRUEBA",
                "tipo_operacion": "compra",
                "valor_original": 450000.0,
                "cuota_actual": 1,
                "num_cuotas": 6,
                "cuota_capital": 75000.0,
                "tasa_mensual": 1.9,
                "tasa_ea": 25.34,
                "saldo_pendiente": 375000.0,
                "moneda_original": None,
                "valor_moneda_original": None,
                "incluir": True,
                "es_cargo_resumen": False,
            }
        ],
        "advertencias": [],
    }

    calls: list[str] = []

    def _fake_gemini(raw, *, mime_type, api_key, model):
        calls.append(mime_type)
        return fake_nu_preview

    monkeypatch.setattr(tarjetas_router.settings, "gemini_api_key", "fake-test-key")
    monkeypatch.setattr(tarjetas_router.settings, "gemini_model", "gemini-4-hydrogen")
    monkeypatch.setattr(tarjetas_router, "parse_statement_with_gemini", _fake_gemini)

    # 1. Multi-bank PDF parsed via Gemini
    res_pdf = auth_client.post(
        f"/tarjetas/{card['id']}/extracto/preview",
        files={"file": ("nu.pdf", valid_pdf, "application/pdf")},
    )
    assert res_pdf.status_code == 200
    assert res_pdf.json()["entidad"] == "Nu Colombia"
    assert res_pdf.json()["ultimos_digitos"] == "4321"
    assert len(res_pdf.json()["movimientos"]) == 1
    assert calls[-1] == "application/pdf"

    # 2. PNG screenshot image parsed via Gemini
    png_bytes = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
    res_img = auth_client.post(
        f"/tarjetas/{card['id']}/extracto/preview",
        files={"file": ("extracto.png", png_bytes, "image/png")},
    )
    assert res_img.status_code == 200
    assert res_img.json()["entidad"] == "Nu Colombia"
    assert calls[-1] == "image/png"

    # 3. Gemini error on PDF falls back to local Bancolombia parser with warning
    def _boom(*args, **kwargs):
        raise RuntimeError("quota exceeded")

    monkeypatch.setattr(tarjetas_router, "parse_statement_with_gemini", _boom)
    monkeypatch.setattr(
        tarjetas_router,
        "parse_bancolombia_pdf_bytes",
        lambda raw: {
            "entidad": "Bancolombia",
            "ultimos_digitos": "0346",
            "moneda_principal": "COP",
            "movimientos": [],
            "advertencias": [],
        },
    )
    res_fb = auth_client.post(
        f"/tarjetas/{card['id']}/extracto/preview",
        files={"file": ("bancolombia.pdf", valid_pdf, "application/pdf")},
    )
    assert res_fb.status_code == 200
    assert res_fb.json()["entidad"] == "Bancolombia"
    assert any("respaldo" in w for w in res_fb.json()["advertencias"])

    # 4. Invalid file rejected with 400
    res_bad = auth_client.post(
        f"/tarjetas/{card['id']}/extracto/preview",
        files={"file": ("bad.txt", b"hola mundo", "text/plain")},
    )
    assert res_bad.status_code == 400

    # 5. Image rejected cleanly when GEMINI_API_KEY is missing
    monkeypatch.setattr(tarjetas_router.settings, "gemini_api_key", None)
    monkeypatch.setattr(tarjetas_router.settings, "antigravity_bridge_url", None)
    res_no_key = auth_client.post(
        f"/tarjetas/{card['id']}/extracto/preview",
        files={"file": ("extracto.png", png_bytes, "image/png")},
    )
    assert res_no_key.status_code == 400


def test_extracto_preview_antigravity_bridge_priority_and_fallback(auth_client, monkeypatch):
    import io

    from pypdf import PdfWriter

    import routers.tarjetas as tarjetas_router

    buf = io.BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(72, 72)
    writer.write(buf)
    valid_pdf = buf.getvalue()
    png_bytes = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32

    card = auth_client.post(
        "/cuentas/",
        json={"nombre": "Davivienda Bridge", "tipo": "tarjeta_credito", "cupo_credito": 5000000},
    ).json()

    bridge_preview = {
        "entidad": "Davivienda",
        "ultimos_digitos": "9876",
        "moneda_principal": "COP",
        "cupo_total": 5000000.0,
        "movimientos": [],
        "advertencias": [],
    }
    gemini_preview = {
        "entidad": "Nu Gemini",
        "ultimos_digitos": "1111",
        "moneda_principal": "COP",
        "cupo_total": 3000000.0,
        "movimientos": [],
        "advertencias": [],
    }

    bridge_calls: list[str] = []
    gemini_calls: list[str] = []

    def _fake_bridge(raw, *, mime_type, bridge_url, api_key, model):
        bridge_calls.append(mime_type)
        return bridge_preview

    def _fake_gemini(raw, *, mime_type, api_key, model):
        gemini_calls.append(mime_type)
        return gemini_preview

    monkeypatch.setattr(tarjetas_router.settings, "antigravity_bridge_url", "http://antigravity_bridge:8008")
    monkeypatch.setattr(tarjetas_router.settings, "antigravity_bridge_api_key", "sk-agv-test")
    monkeypatch.setattr(tarjetas_router.settings, "antigravity_bridge_model", "gemini-3.8-flash")
    monkeypatch.setattr(tarjetas_router.settings, "gemini_api_key", "fake-gemini-key")
    monkeypatch.setattr(tarjetas_router, "parse_statement_with_bridge", _fake_bridge)
    monkeypatch.setattr(tarjetas_router, "parse_statement_with_gemini", _fake_gemini)

    # 1. Bridge has priority over Gemini for PDF
    res_pdf = auth_client.post(
        f"/tarjetas/{card['id']}/extracto/preview",
        files={"file": ("davivienda.pdf", valid_pdf, "application/pdf")},
    )
    assert res_pdf.status_code == 200
    assert res_pdf.json()["entidad"] == "Davivienda"
    assert bridge_calls == ["application/pdf"]
    assert gemini_calls == []

    # 2. Bridge handles PNG image
    res_img = auth_client.post(
        f"/tarjetas/{card['id']}/extracto/preview",
        files={"file": ("captura.png", png_bytes, "image/png")},
    )
    assert res_img.status_code == 200
    assert res_img.json()["entidad"] == "Davivienda"
    assert bridge_calls == ["application/pdf", "image/png"]

    # 3. If bridge fails, falls back to Gemini API
    def _bridge_down(*args, **kwargs):
        raise RuntimeError("bridge unavailable")

    monkeypatch.setattr(tarjetas_router, "parse_statement_with_bridge", _bridge_down)
    res_fb_gemini = auth_client.post(
        f"/tarjetas/{card['id']}/extracto/preview",
        files={"file": ("nu.pdf", valid_pdf, "application/pdf")},
    )
    assert res_fb_gemini.status_code == 200
    assert res_fb_gemini.json()["entidad"] == "Nu Gemini"
    assert gemini_calls == ["application/pdf"]

    # 4. If both bridge and Gemini fail on PDF, falls back to local Bancolombia parser
    def _gemini_down(*args, **kwargs):
        raise RuntimeError("quota depleted")

    monkeypatch.setattr(tarjetas_router, "parse_statement_with_gemini", _gemini_down)
    monkeypatch.setattr(
        tarjetas_router,
        "parse_bancolombia_pdf_bytes",
        lambda raw: {
            "entidad": "Bancolombia",
            "ultimos_digitos": "0346",
            "moneda_principal": "COP",
            "movimientos": [],
            "advertencias": [],
        },
    )
    res_fb_local = auth_client.post(
        f"/tarjetas/{card['id']}/extracto/preview",
        files={"file": ("bancolombia.pdf", valid_pdf, "application/pdf")},
    )
    assert res_fb_local.status_code == 200
    assert res_fb_local.json()["entidad"] == "Bancolombia"
    assert any("respaldo" in w for w in res_fb_local.json()["advertencias"])


def test_statement_extracts_and_persists_interest_rates(auth_client):
    sample_with_rates = """
Tarjeta: ************0346
Información de la Tarjeta *0346
Moneda: PESOS
Periodo facturado
16 nov - 15 dic. 2026
Pagar antes de:
ene. 04, 2027
Pago Total: $ 500.000,00
Pago mínimo: $ 100.000,00
Tasas de Interés vigente
Compra a una cuota 0.0000% 0.0000%
Compra 2 - 36 cuotas 2.1594% 29.2230%
Compra Internacional 2.1594% 29.2230%
Impuestos 2.1594% 29.2230%
Avances 2.1594% 29.2230%
Mora 2.1594% 29.2230%
"""
    parsed = parse_bancolombia_statement_text(sample_with_rates)
    tipos = {r["tipo"] for r in parsed["tasas_interes"]}
    assert {
        "compra_una_cuota",
        "compra_cuotas",
        "compra_internacional",
        "impuestos",
        "avances",
        "mora",
    }.issubset(tipos)

    card = auth_client.post(
        "/cuentas/",
        json={"nombre": "Visa Tasas", "tipo": "tarjeta_credito", "cupo_credito": 4600000},
    ).json()

    confirm = auth_client.post(
        f"/tarjetas/{card['id']}/extracto/confirmar",
        json={
            "entidad": "Bancolombia",
            "ultimos_digitos": "0346",
            "cupo_total": 4600000,
            "periodo_inicio": "2026-11-16",
            "periodo_fin": "2026-12-15",
            "fecha_limite_pago": "2027-01-04",
            "pago_total": 500000,
            "pago_minimo": 100000,
            "tasas_interes": parsed["tasas_interes"],
            "actualizar_config_tarjeta": True,
            "reconciliar_saldos": False,
            "movimientos": [],
        },
    )
    assert confirm.status_code == 200
    assert confirm.json()["config_actualizada"] is True

    listing = auth_client.get("/tarjetas/").json()
    matched = next(c for c in listing if c["cuenta_id"] == card["id"])
    assert len(matched["tasas_interes"]) == len(parsed["tasas_interes"])
    assert matched["tasa_mensual_default"] == 2.1594
    assert matched["institucion"] == "Bancolombia"

    detail = auth_client.get(f"/tarjetas/{card['id']}").json()
    assert len(detail["tarjeta"]["tasas_interes"]) == len(parsed["tasas_interes"])


def test_sugerir_interes_bridge_no_pii_and_rules_fallback(auth_client, client, monkeypatch):
    import json
    from services import tarjetas_ai_service

    card = auth_client.post(
        "/cuentas/",
        json={
            "nombre": "Visa IA",
            "tipo": "tarjeta_credito",
            "institucion": "Bancolombia",
            "ultimos_digitos": "9876",
            "cupo_credito": 5000000,
            "tasa_mensual_default": 2.1594,
            "tasa_ea_default": 29.223,
        },
    ).json()

    auth_client.put(
        f"/tarjetas/{card['id']}/config",
        json={
            "tasas_interes": [
                {"tipo": "compra_una_cuota", "etiqueta": "Compra a una cuota", "tasa_mensual": 0.0, "tasa_ea": 0.0},
                {"tipo": "compra_cuotas", "etiqueta": "Compra 2 - 36 cuotas", "tasa_mensual": 2.1594, "tasa_ea": 29.223},
                {"tipo": "compra_internacional", "etiqueta": "Compra Internacional", "tasa_mensual": 2.1594, "tasa_ea": 29.223},
                {"tipo": "avances", "etiqueta": "Avances", "tasa_mensual": 2.1594, "tasa_ea": 29.223},
            ]
        },
    )

    # Seed historical Mercado Libre 0% plan and an auth code to ensure PII never leaks
    auth_client.post(
        f"/tarjetas/{card['id']}/planes",
        json={
            "descripcion": "MERCPAGO MERCADOLIBRE",
            "tipo_operacion": "compra",
            "fecha_compra": "2026-10-25",
            "valor_original": 183942,
            "num_cuotas": 3,
            "cuota_actual": 2,
            "tasa_mensual": 0,
            "numero_autorizacion": "SECRET_AUTH_77",
        },
    )

    captured_prompt = ""

    def _fake_bridge(prompt: str) -> str:
        nonlocal captured_prompt
        captured_prompt = prompt
        return json.dumps(
            {
                "tasa_mensual_sugerida": 2.1594,
                "tasa_ea_sugerida": 29.223,
                "sin_interes": False,
                "cuotas_sugeridas": None,
                "categoria_tasa": "Compra Internacional",
                "plataforma_detectada": "Amazon",
                "es_plataforma_online": True,
                "confianza": "alta",
                "explicacion": "Las compras en Amazon diferidas usan tu tasa vigente de 2.1594% MV.",
                "advertencia": "Verifica si se facturó en USD.",
            }
        )

    monkeypatch.setattr(tarjetas_ai_service.settings, "antigravity_bridge_url", "http://bridge:8008")
    monkeypatch.setattr(tarjetas_ai_service.settings, "gemini_api_key", None)
    monkeypatch.setattr(tarjetas_ai_service, "_call_bridge", _fake_bridge)

    res_ai = auth_client.post(
        f"/tarjetas/{card['id']}/sugerir-interes",
        json={"descripcion": "Amazon audífonos Sony", "num_cuotas": 3, "tipo_operacion": "compra", "monto": 350000},
    )
    assert res_ai.status_code == 200
    body = res_ai.json()
    assert body["origen"] == "antigravity_bridge"
    assert body["plataforma_detectada"] == "Amazon"
    assert body["es_plataforma_online"] is True
    assert body["tasa_mensual_sugerida"] == 2.1594
    assert "@" not in captured_prompt
    assert "TST" not in captured_prompt
    assert "9876" not in captured_prompt
    assert "SECRET_AUTH_77" not in captured_prompt

    # Rules fallback checks
    def _boom(prompt: str) -> str:
        raise RuntimeError("bridge down")

    monkeypatch.setattr(tarjetas_ai_service, "_call_bridge", _boom)

    # Mercado Libre 3 cuotas -> 0% from history
    ml = auth_client.post(
        f"/tarjetas/{card['id']}/sugerir-interes",
        json={"descripcion": "Mercado Libre monitor", "num_cuotas": 3, "tipo_operacion": "compra"},
    ).json()
    assert ml["origen"] == "reglas"
    assert ml["sin_interes"] is True
    assert ml["tasa_mensual_sugerida"] == 0.0
    assert ml["plataforma_detectada"] == "Mercado Libre"
    assert ml["advertencia"]

    # Temu 1 cuota -> 0% with international USD warning
    temu = auth_client.post(
        f"/tarjetas/{card['id']}/sugerir-interes",
        json={"descripcion": "Temu accesorios", "num_cuotas": 1, "tipo_operacion": "compra"},
    ).json()
    assert temu["origen"] == "reglas"
    assert temu["sin_interes"] is True
    assert temu["plataforma_detectada"] == "Temu"
    assert temu["advertencia"] and "USD" in temu["advertencia"]

    # Cash advance -> card's avances rate
    adv = auth_client.post(
        f"/tarjetas/{card['id']}/sugerir-interes",
        json={"descripcion": "Avance efectivo", "num_cuotas": 12, "tipo_operacion": "avance"},
    ).json()
    assert adv["origen"] == "reglas"
    assert adv["sin_interes"] is False
    assert adv["tasa_mensual_sugerida"] == 2.1594


def test_sugerir_interes_requires_auth(client):
    unauth = client.post(
        "/tarjetas/1/sugerir-interes",
        json={"descripcion": "Amazon test", "num_cuotas": 1},
    )
    assert unauth.status_code in (401, 403)


def test_registrar_compra_tarjeta_with_and_without_flow_and_future_block(auth_client):
    today = today_local()
    tomorrow = today + timedelta(days=1)

    card = auth_client.post(
        "/cuentas/",
        json={
            "nombre": "Visa Compras",
            "tipo": "tarjeta_credito",
            "cupo_credito": 4600000,
            "dia_corte": 15,
            "dia_pago": 4,
            "tasa_mensual_default": 2.1594,
        },
    ).json()

    # 1. Purchase registered in both plans and Flujos
    res1 = auth_client.post(
        f"/tarjetas/{card['id']}/compras",
        json={
            "descripcion": "Amazon teclado mecánico",
            "monto": 300000,
            "fecha": today.isoformat(),
            "num_cuotas": 3,
            "tipo_operacion": "compra",
            "tasa_mensual": 2.1594,
            "sin_interes": False,
            "registrar_en_flujo": True,
        },
    )
    assert res1.status_code == 200
    body1 = res1.json()
    assert body1["flujo_id"] is not None
    assert body1["plan"]["cuota_capital"] == 100000.0
    assert body1["plan"]["saldo_pendiente"] == 300000.0
    assert body1["interes_primer_mes_estimado"] == round(300000 * 0.021594, 2)
    assert body1["cuota_mensual_estimada"] == round(100000 + 300000 * 0.021594, 2)

    # 2. Purchase without Flujos entry
    res2 = auth_client.post(
        f"/tarjetas/{card['id']}/compras",
        json={
            "descripcion": "AliExpress funda",
            "monto": 100000,
            "fecha": today.isoformat(),
            "num_cuotas": 2,
            "tipo_operacion": "compra",
            "sin_interes": True,
            "registrar_en_flujo": False,
        },
    )
    assert res2.status_code == 200
    assert res2.json()["flujo_id"] is None
    assert res2.json()["plan"]["tasa_mensual"] == 0.0

    # Card summary reflects both plans and only the first purchase as accounting debt
    summary = next(c for c in auth_client.get("/tarjetas/").json() if c["cuenta_id"] == card["id"])
    assert summary["deuda_planes"] == 400000.0
    assert summary["deuda_contable"] == 300000.0

    # 3. Future date blocked when registrar_en_flujo=True
    bad = auth_client.post(
        f"/tarjetas/{card['id']}/compras",
        json={
            "descripcion": "Compra futura",
            "monto": 50000,
            "fecha": tomorrow.isoformat(),
            "num_cuotas": 1,
            "registrar_en_flujo": True,
        },
    )
    assert bad.status_code == 400


def test_statement_import_reconciles_manual_purchases_finished_plans_unexecuted_and_missing_flows(
    auth_client,
):
    card = auth_client.post(
        "/cuentas/",
        json={
            "nombre": "Visa Reconcilia",
            "tipo": "tarjeta_credito",
            "cupo_credito": 4600000,
            "dia_corte": 15,
            "dia_pago": 4,
            "tasa_mensual_default": 2.1594,
        },
    ).json()

    # 1. Manual purchase with friendly title & slight USD/posting-date difference (no auth code)
    manual = auth_client.post(
        f"/tarjetas/{card['id']}/compras",
        json={
            "descripcion": "Claude suscripción",
            "monto": 73000,
            "fecha": "2026-11-29",
            "num_cuotas": 1,
            "tipo_operacion": "compra",
            "sin_interes": True,
            "registrar_en_flujo": True,
        },
    )
    assert manual.status_code == 200
    manual_flujo_id = manual.json()["flujo_id"]
    manual_plan_id = manual.json()["plan"]["id"]

    # 2. Previously active plan that finishes on this statement (1/2 -> 2/2, saldo 0)
    unidrogas = auth_client.post(
        f"/tarjetas/{card['id']}/planes",
        json={
            "numero_autorizacion": "082935",
            "descripcion": "UNIDROGAS",
            "tipo_operacion": "compra",
            "fecha_compra": "2026-11-10",
            "valor_original": 103800,
            "num_cuotas": 2,
            "cuota_actual": 1,
            "cuota_capital": 51900,
            "saldo_pendiente": 51900,
            "tasa_mensual": 2.1594,
        },
    ).json()

    # 3. Manual purchase that was cancelled / never posted -> absent from PDF -> should close
    auth_client.post(
        f"/tarjetas/{card['id']}/planes",
        json={
            "descripcion": "Compra cancelada",
            "tipo_operacion": "compra",
            "fecha_compra": "2026-12-05",
            "valor_original": 250000,
            "num_cuotas": 3,
            "cuota_actual": 0,
            "cuota_capital": 83333.33,
            "saldo_pendiente": 250000,
            "tasa_mensual": 2.1594,
        },
    )

    statement_payload = {
        "entidad": "Bancolombia",
        "ultimos_digitos": "0346",
        "cupo_total": 4600000,
        "periodo_inicio": "2026-11-16",
        "periodo_fin": "2026-12-15",
        "fecha_limite_pago": "2027-01-04",
        "pago_total": 120000,
        "pago_minimo": 60000,
        "actualizar_config_tarjeta": True,
        "reconciliar_saldos": True,
        "crear_flujos_faltantes": True,
        "movimientos": [
            # Matches manual "Claude suscripción" fuzzily & updates auth, cuotas, rate, saldo, valor, and Flujo
            {
                "numero_autorizacion": "065917",
                "fecha_compra": "2026-11-30",
                "descripcion": "ANTHROPIC* CLAUDE SUB",
                "tipo_operacion": "compra",
                "valor_original": 73343.87,
                "cuota_actual": 1,
                "num_cuotas": 36,
                "cuota_capital": 2037.33,
                "tasa_mensual": 2.1003,
                "tasa_ea": 28.3288,
                "saldo_pendiente": 71306.54,
                "moneda_original": "USD",
                "valor_moneda_original": 20.0,
                "incluir": True,
                "es_cargo_resumen": False,
            },
            # Finishing installment (saldo 0) closes UNIDROGAS
            {
                "numero_autorizacion": "082935",
                "fecha_compra": "2026-11-10",
                "descripcion": "UNIDROGAS",
                "tipo_operacion": "compra",
                "valor_original": 103800,
                "cuota_actual": 2,
                "num_cuotas": 2,
                "cuota_capital": 51900,
                "tasa_mensual": 2.1594,
                "tasa_ea": 29.223,
                "saldo_pendiente": 0.0,
                "incluir": True,
                "es_cargo_resumen": False,
            },
            # Unrecorded 1/1 purchase from current billing period -> creates plan + 1 missing Flujo
            {
                "numero_autorizacion": "085133",
                "fecha_compra": "2026-11-28",
                "descripcion": "DLO*HELP.HBOMAX.COM",
                "tipo_operacion": "compra",
                "valor_original": 30900,
                "cuota_actual": 1,
                "num_cuotas": 1,
                "cuota_capital": 30900,
                "tasa_mensual": 0.0,
                "tasa_ea": 0.0,
                "saldo_pendiente": 0.0,
                "incluir": True,
                "es_cargo_resumen": False,
            },
            # Previous-period purchase -> creates plan ONLY (no extra Flujo)
            {
                "numero_autorizacion": "010689",
                "fecha_compra": "2026-10-25",
                "descripcion": "AMAZON COM",
                "tipo_operacion": "compra",
                "valor_original": 196122,
                "cuota_actual": 2,
                "num_cuotas": 3,
                "cuota_capital": 65374,
                "tasa_mensual": 2.1003,
                "tasa_ea": 28.3288,
                "saldo_pendiente": 56400.29,
                "incluir": True,
                "es_cargo_resumen": False,
            },
        ],
    }

    res = auth_client.post(f"/tarjetas/{card['id']}/extracto/confirmar", json=statement_payload)
    assert res.status_code == 200
    body = res.json()
    assert body["planes_creados"] == 2  # HBOMAX + AMAZON
    assert body["planes_actualizados"] == 1  # Claude
    assert body["planes_cerrados"] == 2  # UNIDROGAS (2/2 saldo 0) + Compra cancelada (absent)
    assert body["flujos_creados"] == 1  # HBOMAX only (Claude already linked, AMAZON prior period)

    detalle = auth_client.get(f"/tarjetas/{card['id']}").json()
    plans_by_id = {p["id"]: p for p in detalle["planes"]}

    # Claude updated in place (no duplicate) with statement values
    claude = plans_by_id[manual_plan_id]
    assert claude["numero_autorizacion"] == "065917"
    assert claude["num_cuotas"] == 36
    assert claude["cuota_actual"] == 1
    assert claude["saldo_pendiente"] == 71306.54
    assert claude["tasa_mensual"] == 2.1003
    assert claude["valor_original"] == 73343.87
    assert claude["activo"] is True

    # Linked Flujo amount & date synced to statement settlement
    flujos = auth_client.get(f"/flujo/?cuenta_id={card['id']}").json()
    claude_flujo = next(f for f in flujos if f["id"] == manual_flujo_id)
    assert float(claude_flujo["monto"]) == 73343.87
    assert claude_flujo["fecha"] == "2026-11-30"
    assert any(f["descripcion"] == "DLO*HELP.HBOMAX.COM" for f in flujos)
    assert not any(f["descripcion"] == "AMAZON COM" for f in flujos)

    # UNIDROGAS closed cleanly
    uni = plans_by_id[unidrogas["id"]]
    assert uni["cuota_actual"] == 2
    assert uni["saldo_pendiente"] == 0.0
    assert uni["activo"] is False

    # Unexecuted purchase closed cleanly
    cancelled = next(p for p in detalle["planes"] if p["descripcion"] == "Compra cancelada")
    assert cancelled["activo"] is False
    assert cancelled["saldo_pendiente"] == 0.0

    # Re-importing exact same statement is idempotent
    res2 = auth_client.post(f"/tarjetas/{card['id']}/extracto/confirmar", json=statement_payload)
    assert res2.status_code == 200
    assert res2.json()["planes_creados"] == 0
    assert res2.json()["flujos_creados"] == 0

    # Zero-balance statement with empty movimientos still closes all remaining active plans and marks corte pagado
    res_zero = auth_client.post(
        f"/tarjetas/{card['id']}/extracto/confirmar",
        json={
            "periodo_inicio": "2026-12-16",
            "periodo_fin": "2027-01-15",
            "fecha_limite_pago": "2027-02-04",
            "pago_total": 0,
            "pago_minimo": 0,
            "actualizar_config_tarjeta": False,
            "reconciliar_saldos": True,
            "movimientos": [],
        },
    )
    assert res_zero.status_code == 200
    assert res_zero.json()["planes_cerrados"] == 2  # Claude + Amazon
    detalle_after = auth_client.get(f"/tarjetas/{card['id']}").json()
    assert detalle_after["tarjeta"]["deuda_planes"] == 0.0
    corte_zero = next(c for c in detalle_after["cortes"] if c["periodo_fin"] == "2027-01-15")
    assert corte_zero["estado"] == "pagado"
