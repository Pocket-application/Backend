import io
import re
from datetime import date

from pypdf import PdfReader

from services.tarjetas_service import tmv_to_ea

MONTH_MAP = {
    "ene": 1,
    "feb": 2,
    "mar": 3,
    "abr": 4,
    "may": 5,
    "jun": 6,
    "jul": 7,
    "ago": 8,
    "sep": 9,
    "sept": 9,
    "oct": 10,
    "nov": 11,
    "dic": 12,
}

SUMMARY_KEYWORDS = (
    "INTERESES CORRIENTES",
    "INTERESES DE MORA",
    "CUOTA DE MANEJO",
    "COMISION AVANCE",
    "ABONO SUCURSAL",
    "PAGO SUCURSAL",
    "ABONO PSE",
    "PAGO PSE",
)


def parse_cop_number(raw: str) -> float:
    cleaned = raw.replace("$", "").replace(" ", "").strip()
    if not cleaned:
        return 0.0
    negative = cleaned.startswith("-")
    cleaned = cleaned.lstrip("+-")
    if "," in cleaned and "." in cleaned:
        if cleaned.rfind(",") > cleaned.rfind("."):
            cleaned = cleaned.replace(".", "").replace(",", ".")
        else:
            cleaned = cleaned.replace(",", "")
    elif "," in cleaned:
        parts = cleaned.split(",")
        if len(parts) == 2 and len(parts[1]) <= 2:
            cleaned = cleaned.replace(",", ".")
        else:
            cleaned = cleaned.replace(",", "")
    try:
        val = float(cleaned)
        return -val if negative else val
    except ValueError:
        return 0.0


def _parse_rate(raw: str) -> float:
    return round(parse_cop_number(raw.replace("%", "")), 4)


def _parse_dmy(raw: str) -> date | None:
    m = re.match(r"(\d{1,2})/(\d{1,2})/(\d{4})", raw.strip())
    if not m:
        return None
    try:
        return date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
    except ValueError:
        return None


def _parse_spanish_date(raw: str) -> date | None:
    text = raw.lower().replace(".", "").replace(",", " ").strip()
    # e.g. "ene 04 2027"
    m1 = re.search(r"([a-z]{3,4})\s+(\d{1,2})\s+(\d{4})", text)
    if m1 and m1.group(1)[:3] in MONTH_MAP:
        return date(int(m1.group(3)), MONTH_MAP[m1.group(1)[:3]], int(m1.group(2)))
    # e.g. "15 dic 2026"
    m2 = re.search(r"(\d{1,2})\s+([a-z]{3,4})\s+(\d{4})", text)
    if m2 and m2.group(2)[:3] in MONTH_MAP:
        return date(int(m2.group(3)), MONTH_MAP[m2.group(2)[:3]], int(m2.group(1)))
    return None


def _parse_periodo(text: str) -> tuple[date | None, date | None]:
    # "16 nov - 15 dic. 2026"
    m = re.search(
        r"(\d{1,2})\s+([a-z]{3,4})\.?\s*(?:(\d{4})\s*)?[-–]\s*(\d{1,2})\s+([a-z]{3,4})\.?\s+(\d{4})",
        text.lower(),
    )
    if not m:
        return None, None
    d1, mon1, y1, d2, mon2, y2 = m.groups()
    m1_num = MONTH_MAP.get(mon1[:3])
    m2_num = MONTH_MAP.get(mon2[:3])
    if not m1_num or not m2_num:
        return None, None
    end_year = int(y2)
    start_year = int(y1) if y1 else (end_year - 1 if m1_num > m2_num else end_year)
    try:
        return date(start_year, m1_num, int(d1)), date(end_year, m2_num, int(d2))
    except ValueError:
        return None, None


def _extract_money_after(pattern: str, text: str) -> float | None:
    m = re.search(pattern, text, re.IGNORECASE | re.DOTALL)
    if not m:
        return None
    return parse_cop_number(m.group(1))


def parse_bancolombia_statement_text(full_text: str) -> dict:
    advertencias: list[str] = []

    # Split into currency blocks if both DOLARES and PESOS exist (e.g. Amex)
    cop_text = full_text
    if re.search(r"Moneda:\s*DOLARES", full_text, re.IGNORECASE) and re.search(
        r"Moneda:\s*PESOS", full_text, re.IGNORECASE
    ):
        parts = re.split(r"(?=Información de la Tarjeta \*?\d*\s*Moneda:\s*PESOS)", full_text, flags=re.IGNORECASE)
        if len(parts) >= 2:
            usd_part = parts[0]
            usd_deuda = _extract_money_after(r"Deuda a la fecha de corte:\s*\$?\s*([\d.,]+)", usd_part)
            if usd_deuda and usd_deuda > 0:
                advertencias.append(
                    f"El extracto tiene saldo en USD ({usd_deuda:.2f}). Solo se importó la sección en PESOS (COP)."
                )
            cop_text = "\n".join(parts[1:])

    ultimos_match = re.search(r"(?:Tarjeta:\s*\*+|Información de la Tarjeta\s*\*)(\d{4})", cop_text, re.IGNORECASE)
    ultimos_digitos = ultimos_match.group(1) if ultimos_match else None

    cupo_total = _extract_money_after(r"Cupo total:\s*\$?\s*([\d.,]+)", cop_text)
    deuda_corte = _extract_money_after(r"Deuda a la fecha de corte:\s*\$?\s*([\d.,]+)", cop_text)
    disponible = _extract_money_after(r"Disponible:\s*\$?\s*([\d.,]+)", cop_text)
    pago_total = _extract_money_after(r"Pago Total:\s*\$?\s*([\d.,]+)", cop_text)
    pago_minimo = _extract_money_after(r"Pago mínimo:\s*\$?\s*([\d.,]+)", cop_text)

    periodo_inicio: date | None = None
    periodo_fin: date | None = None
    pf_match = re.search(r"Periodo facturado\s*([^\n]+)", cop_text, re.IGNORECASE)
    if pf_match:
        periodo_inicio, periodo_fin = _parse_periodo(pf_match.group(1))
    if periodo_fin is None:
        periodo_inicio, periodo_fin = _parse_periodo(cop_text)

    fecha_limite_pago: date | None = None
    pl_match = re.search(r"Pagar antes de:\s*([^\n]+)", cop_text, re.IGNORECASE)
    if pl_match:
        fecha_limite_pago = _parse_spanish_date(pl_match.group(1))

    saldo_anterior = _extract_money_after(r"\+\s*Saldo anterior\s*\$?\s*([\d.,]+)", cop_text) or 0.0
    compras_mes = _extract_money_after(r"\+\s*Compras del mes\s*\$?\s*([\d.,]+)", cop_text) or 0.0
    intereses_mora = _extract_money_after(r"\+\s*Intereses de mora\s*\$?\s*([\d.,]+)", cop_text) or 0.0
    intereses_corrientes = (
        _extract_money_after(r"\+\s*Intereses corrientes\s*\$?\s*([\d.,]+)", cop_text) or 0.0
    )
    avances = _extract_money_after(r"\+\s*Avances\s*\$?\s*([\d.,]+)", cop_text) or 0.0
    otros_cargos = _extract_money_after(r"\+\s*Otros cargos\s*\$?\s*([\d.,]+)", cop_text) or 0.0
    pagos_abonos = _extract_money_after(r"\(-\)\s*Pagos\s*/\s*abonos\s*\$?\s*([\d.,]+)", cop_text) or 0.0

    # Full interest rate table from "Tasas de Interés vigente"
    rate_specs = [
        ("compra_una_cuota", "Compra a una cuota", r"Compra\s+a\s+una\s+cuota\s+([\d.,]+)\s*%?\s+([\d.,]+)\s*%?"),
        ("compra_cuotas", "Compra 2 - 36 cuotas", r"Compra\s*2\s*-\s*36\s*cuotas\s+([\d.,]+)\s*%?\s+([\d.,]+)\s*%?"),
        ("compra_internacional", "Compra Internacional", r"Compra\s+Internacional\s+([\d.,]+)\s*%?\s+([\d.,]+)\s*%?"),
        ("impuestos", "Impuestos", r"\bImpuestos\s+([\d.,]+)\s*%?\s+([\d.,]+)\s*%?"),
        ("avances", "Avances", r"\bAvances\s+([\d.,]+)\s*%?\s+([\d.,]+)\s*%?"),
        ("compra_internacional", "Avance Internacional", r"Avance\s+Internacional\s+([\d.,]+)\s*%?\s+([\d.,]+)\s*%?"),
        ("mora", "Mora", r"\bMora\s+([\d.,]+)\s*%?\s+([\d.,]+)\s*%?"),
    ]
    tasas_interes: list[dict] = []
    seen_rates: set[tuple[str, str]] = set()
    for src_text in (cop_text, full_text):
        for tipo, etiqueta, pattern in rate_specs:
            rm = re.search(pattern, src_text, re.IGNORECASE)
            if not rm:
                continue
            key = (tipo, etiqueta.lower())
            if key in seen_rates:
                continue
            seen_rates.add(key)
            tmv_r = max(0.0, _parse_rate(rm.group(1)))
            tea_r = max(0.0, _parse_rate(rm.group(2)))
            if tmv_r > 0 and tea_r <= 0:
                tea_r = tmv_to_ea(tmv_r)
            tasas_interes.append(
                {
                    "tipo": tipo,
                    "etiqueta": etiqueta,
                    "tasa_mensual": tmv_r,
                    "tasa_ea": tea_r,
                }
            )

    # Default rate from "Compra 2 - 36 cuotas" (or fallback to compra_internacional)
    tasa_mv_default = 0.0
    tasa_ea_default = 0.0
    rate_match = re.search(
        r"Compra\s*2\s*-\s*36\s*cuotas\s*([\d.,]+)\s*%?\s*([\d.,]+)\s*%?",
        cop_text,
        re.IGNORECASE,
    )
    if rate_match:
        tasa_mv_default = _parse_rate(rate_match.group(1))
        tasa_ea_default = _parse_rate(rate_match.group(2))
    else:
        preferred = next(
            (r for r in tasas_interes if r["tipo"] == "compra_cuotas" and r["tasa_mensual"] > 0),
            None,
        ) or next(
            (r for r in tasas_interes if r["tipo"] == "compra_internacional" and r["tasa_mensual"] > 0),
            None,
        )
        if preferred is not None:
            tasa_mv_default = preferred["tasa_mensual"]
            tasa_ea_default = preferred["tasa_ea"]

    # Extract movement rows line by line
    movimientos: list[dict] = []
    cuota_manejo_detectada = 0.0

    # Row pattern with installments: [auth] dd/mm/yyyy DESCRIPTION $ val c/n $ cap rate_m % rate_a % $ saldo
    row_with_cuotas_re = re.compile(
        r"^(?:(\d{5,8})\s+)?"
        r"(\d{2}/\d{2}/\d{4})\s+"
        r"(.+?)\s+"
        r"\$\s*(-?[\d.,]+)\s+"
        r"(\d+)\s*/\s*(\d+)\s+"
        r"\$\s*(-?[\d.,]+)\s+"
        r"([\d.,]+)\s*%\s+"
        r"([\d.,]+)\s*%\s+"
        r"\$\s*(-?[\d.,]+)\s*$"
    )
    # Row pattern without installments (interest, fee, payment)
    row_simple_re = re.compile(
        r"^(?:(\d{5,8})\s+)?"
        r"(\d{2}/\d{2}/\d{4})\s+"
        r"(.+?)\s+"
        r"\$\s*(-?[\d.,]+)\s+"
        r"\$\s*(-?[\d.,]+)\s+"
        r"\$\s*(-?[\d.,]+)\s*$"
    )
    orig_currency_re = re.compile(
        r"VR\s+MONEDA\s+ORIG\s+([\d.,]+)\s*([A-Z]{2,3})", re.IGNORECASE
    )

    lines = [ln.strip() for ln in cop_text.splitlines() if ln.strip()]
    last_item: dict | None = None
    for line in lines:
        orig_m = orig_currency_re.search(line)
        if orig_m and last_item is not None:
            last_item["valor_moneda_original"] = parse_cop_number(orig_m.group(1))
            code = orig_m.group(2).upper()
            last_item["moneda_original"] = "USD" if code == "US" else code
            continue

        mc = row_with_cuotas_re.match(line)
        if mc:
            auth, f_str, desc, val_s, c_act_s, c_tot_s, cap_s, tmv_s, tea_s, saldo_s = mc.groups()
            fecha = _parse_dmy(f_str)
            if not fecha:
                continue
            desc_clean = re.sub(r"\s+", " ", desc).strip()
            valor = parse_cop_number(val_s)
            c_act = int(c_act_s)
            c_tot = max(1, int(c_tot_s))
            cap = parse_cop_number(cap_s)
            tmv = _parse_rate(tmv_s)
            tea = _parse_rate(tea_s) or (tmv_to_ea(tmv) if tmv > 0 else 0.0)
            saldo = max(0.0, parse_cop_number(saldo_s))
            tipo_op = "avance" if "AVANCE" in desc_clean.upper() else "compra"

            item = {
                "numero_autorizacion": auth,
                "fecha_compra": fecha,
                "descripcion": desc_clean,
                "tipo_operacion": tipo_op,
                "valor_original": abs(valor),
                "cuota_actual": c_act,
                "num_cuotas": c_tot,
                "cuota_capital": abs(cap),
                "tasa_mensual": tmv,
                "tasa_ea": tea,
                "saldo_pendiente": round(saldo, 2),
                "moneda_original": None,
                "valor_moneda_original": None,
                "incluir": True,
                "es_cargo_resumen": False,
            }
            movimientos.append(item)
            last_item = item
            continue

        ms = row_simple_re.match(line)
        if ms:
            auth, f_str, desc, val_s, _cap_s, _saldo_s = ms.groups()
            fecha = _parse_dmy(f_str)
            if not fecha:
                continue
            desc_clean = re.sub(r"\s+", " ", desc).strip()
            desc_up = desc_clean.upper()
            valor = parse_cop_number(val_s)
            if "CUOTA DE MANEJO" in desc_up and valor > 0:
                cuota_manejo_detectada = round(valor, 2)
            es_resumen = any(k in desc_up for k in SUMMARY_KEYWORDS) or valor < 0
            item = {
                "numero_autorizacion": auth,
                "fecha_compra": fecha,
                "descripcion": desc_clean,
                "tipo_operacion": "compra",
                "valor_original": abs(valor),
                "cuota_actual": 1,
                "num_cuotas": 1,
                "cuota_capital": abs(valor),
                "tasa_mensual": 0.0,
                "tasa_ea": 0.0,
                "saldo_pendiente": 0.0,
                "moneda_original": None,
                "valor_moneda_original": None,
                "incluir": False,
                "es_cargo_resumen": es_resumen,
            }
            movimientos.append(item)
            last_item = item

    if not movimientos:
        advertencias.append(
            "No se detectaron filas de movimientos automáticamente. Puedes ajustar los totales del corte o agregar las cuotas manualmente."
        )
    if periodo_fin is None or fecha_limite_pago is None:
        advertencias.append(
            "Verifica manualmente las fechas de corte y límite de pago antes de confirmar."
        )

    return {
        "entidad": "Bancolombia",
        "ultimos_digitos": ultimos_digitos,
        "moneda_principal": "COP",
        "cupo_total": cupo_total,
        "deuda_corte": deuda_corte,
        "disponible": disponible,
        "periodo_inicio": periodo_inicio,
        "periodo_fin": periodo_fin,
        "fecha_limite_pago": fecha_limite_pago,
        "pago_total": pago_total,
        "pago_minimo": pago_minimo,
        "saldo_anterior": saldo_anterior,
        "compras_mes": compras_mes,
        "intereses_corrientes": intereses_corrientes,
        "intereses_mora": intereses_mora,
        "avances": avances,
        "otros_cargos": otros_cargos,
        "pagos_abonos": pagos_abonos,
        "cuota_manejo_detectada": cuota_manejo_detectada,
        "tasa_mensual_default": tasa_mv_default,
        "tasa_ea_default": tasa_ea_default,
        "tasas_interes": tasas_interes,
        "movimientos": movimientos,
        "advertencias": advertencias,
    }


def parse_bancolombia_pdf_bytes(raw_bytes: bytes) -> dict:
    reader = PdfReader(io.BytesIO(raw_bytes))
    chunks: list[str] = []
    for page in reader.pages:
        chunks.append(page.extract_text() or "")
    return parse_bancolombia_statement_text("\n".join(chunks))
