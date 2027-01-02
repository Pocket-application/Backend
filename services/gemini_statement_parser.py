import base64
import io
import json
import re
from datetime import date
from typing import Any, Literal

import httpx
from google import genai
from pydantic import BaseModel, Field
from pypdf import PdfReader, PdfWriter

ALLOWED_STATEMENT_MIME_TYPES = (
    "application/pdf",
    "image/png",
    "image/jpeg",
    "image/webp",
)


def _tmv_to_ea(tmv_pct: float) -> float:
    if tmv_pct <= 0:
        return 0.0
    return round(((1.0 + tmv_pct / 100.0) ** 12 - 1.0) * 100.0, 4)


def _ea_to_tmv(ea_pct: float) -> float:
    if ea_pct <= 0:
        return 0.0
    return round(((1.0 + ea_pct / 100.0) ** (1.0 / 12.0) - 1.0) * 100.0, 4)


class StatementPasswordError(ValueError):
    """Raised when a PDF statement requires a password or the provided password is invalid."""


def detect_statement_mime_type(raw: bytes) -> str | None:
    if raw.startswith(b"%PDF-"):
        return "application/pdf"
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if raw.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "image/webp"
    return None


def decrypt_pdf_if_needed(raw: bytes, password: str | None = None) -> bytes:
    reader = PdfReader(io.BytesIO(raw))
    if not reader.is_encrypted:
        return raw

    if not password:
        result = reader.decrypt("")
        if result == 0:
            raise StatementPasswordError(
                "El PDF está protegido con contraseña. Ingrésala e intenta de nuevo."
            )
    else:
        result = reader.decrypt(password)
        if result == 0:
            raise StatementPasswordError("La contraseña del PDF es incorrecta.")

    writer = PdfWriter()
    for page in reader.pages:
        writer.add_page(page)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


class _GeminiMovementItem(BaseModel):
    numero_autorizacion: str | None = None
    fecha_compra: str = Field(description="Fecha de compra en formato YYYY-MM-DD")
    descripcion: str
    tipo_operacion: Literal["compra", "avance"] = "compra"
    valor_original: float = 0.0
    cuota_actual: int = 0
    num_cuotas: int = 1
    cuota_capital: float = 0.0
    tasa_mensual: float = 0.0
    tasa_ea: float = 0.0
    saldo_pendiente: float = 0.0
    moneda_original: str | None = None
    valor_moneda_original: float | None = None
    es_cargo_resumen: bool = False


class _GeminiInterestRateItem(BaseModel):
    tipo: Literal[
        "compra_una_cuota",
        "compra_cuotas",
        "compra_internacional",
        "avances",
        "impuestos",
        "mora",
        "otra",
    ] = "otra"
    etiqueta: str
    tasa_mensual: float = 0.0
    tasa_ea: float = 0.0


class _GeminiStatementPayload(BaseModel):
    entidad: str = "Desconocida"
    ultimos_digitos: str | None = None
    moneda_principal: str = "COP"
    cupo_total: float | None = None
    deuda_corte: float | None = None
    disponible: float | None = None
    periodo_inicio: str | None = None
    periodo_fin: str | None = None
    fecha_limite_pago: str | None = None
    pago_total: float | None = None
    pago_minimo: float | None = None
    saldo_anterior: float = 0.0
    compras_mes: float = 0.0
    intereses_corrientes: float = 0.0
    intereses_mora: float = 0.0
    avances: float = 0.0
    otros_cargos: float = 0.0
    pagos_abonos: float = 0.0
    cuota_manejo_detectada: float = 0.0
    tasa_mensual_default: float = 0.0
    tasa_ea_default: float = 0.0
    tasas_interes: list[_GeminiInterestRateItem] = []
    movimientos: list[_GeminiMovementItem] = []
    advertencias: list[str] = []


_STATEMENT_PROMPT = """
Analiza este extracto de tarjeta de crédito (puede ser de cualquier banco: Bancolombia, Nu, Davivienda, BBVA, RappiCard, Scotiabank, Banco de Bogotá, Banco de Occidente, Falabella, etc., en PDF o captura de pantalla) y extrae toda la información estructurada según el esquema JSON exacto.

Reglas estrictas:
1. Montos: números decimales estándar (ej. "$1.234.567,89" -> 1234567.89). No uses símbolos de moneda ni separadores de miles. Los montos del resumen y movimientos deben ser positivos (>= 0).
2. Fechas: siempre en formato ISO YYYY-MM-DD. Si falta el año en algún rango (ej. "16 nov - 15 dic. 2026"), infiere el año correcto usando la fecha de corte o fecha límite de pago.
3. ultimos_digitos: solo los últimos 4 dígitos numéricos de la tarjeta.
4. Tasas de interés:
   - tasa_mensual en porcentaje mensual vencido (MV), ej. 2.1594 para 2,1594% MV.
   - tasa_ea en porcentaje efectivo anual (EA), ej. 29.2230 para 29,2230% EA.
   - Extrae TODAS las filas de la tabla "Tasas de Interés vigente" (o sección equivalente del banco: Bancolombia, Nu, Davivienda, BBVA, RappiCard, Scotiabank, Falabella, Banco de Bogotá, etc.) en el arreglo `tasas_interes`.
   - Mapea cada fila al campo `tipo`:
     * "compra_una_cuota" (ej. Compra a una cuota / 1 cuota)
     * "compra_cuotas" (ej. Compra 2 - 36 cuotas / compras diferidas / compras nacionales)
     * "compra_internacional" (ej. Compra Internacional / Avance Internacional / moneda extranjera)
     * "avances" (ej. Avances en efectivo / Avance Internacional)
     * "impuestos" (ej. Impuestos)
     * "mora" (ej. Mora / Interés de mora)
     * "otra" para cualquier otra categoría relevante.
   - Conserva en `etiqueta` el nombre exacto de la categoría en el extracto (ej. "Compra 2 - 36 cuotas").
   - Coloca en `tasa_mensual_default` y `tasa_ea_default` la tasa estándar de financiación de compras a cuotas (`compra_cuotas`, o si no existe `compra_internacional`).
   - En cada movimiento, si es a 1 cuota o sin interés (0%), usa tasa_mensual = 0 y tasa_ea = 0.
5. Si el extracto tiene una sección en dólares (USD) con saldo 0 y otra sección en moneda local (COP), prioriza los datos y movimientos de la sección con saldo real (normalmente COP). Si una compra en moneda local provino de una transacción en USD, pon moneda_original="USD" y valor_moneda_original con el valor original en USD.
6. En movimientos:
   - Incluye compras, avances, y cargos/abonos del período.
   - Marca es_cargo_resumen=true para renglones que NO son compras/avances a cuotas sino cargos o abonos globales del resumen (pagos, abonos, intereses corrientes, intereses de mora, cuota de manejo, seguro de vida, comisiones globales).
   - Usa tipo_operacion="avance" para avances en efectivo o desembolsos de efectivo; usa "compra" para el resto.
   - cuota_actual y num_cuotas como enteros (ej. "2/24" -> cuota_actual=2, num_cuotas=24). Si es una sola cuota, cuota_actual=1, num_cuotas=1.
   - saldo_pendiente es el saldo de capital restante después de este corte (0 si es cargo de resumen o ya terminó de pagarse).
7. Si detectas cuota de manejo cobrada en el período, colócala en cuota_manejo_detectada.
8. Si algún dato no aparece en el documento, déjalo en null (campos opcionales) o 0.0 (campos numéricos de resumen), y añade una nota breve en advertencias si algo importante quedó incierto o si el extracto tiene saldo adicional en USD.
""".strip()


def _parse_iso_date(value: str | None) -> date | None:
    if not value:
        return None
    cleaned = value.strip()[:10]
    try:
        return date.fromisoformat(cleaned)
    except ValueError:
        return None


def _clean_json_text(text: str) -> str:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    return cleaned.strip()


def _non_neg(value: float | None) -> float:
    if value is None:
        return 0.0
    return max(0.0, round(float(value), 2))


def _non_neg_opt(value: float | None) -> float | None:
    if value is None:
        return None
    return max(0.0, round(float(value), 2))


def _normalize_payload(payload: _GeminiStatementPayload) -> dict[str, Any]:
    last4 = None
    if payload.ultimos_digitos:
        digits = re.sub(r"\D", "", payload.ultimos_digitos)
        last4 = digits[-4:] if len(digits) >= 4 else (digits or None)

    tasa_mv_def = max(0.0, round(float(payload.tasa_mensual_default or 0.0), 4))
    tasa_ea_def = max(0.0, round(float(payload.tasa_ea_default or 0.0), 4))
    if tasa_mv_def > 0 and tasa_ea_def <= 0:
        tasa_ea_def = _tmv_to_ea(tasa_mv_def)
    elif tasa_ea_def > 0 and tasa_mv_def <= 0:
        tasa_mv_def = _ea_to_tmv(tasa_ea_def)

    normalized_rates: list[dict[str, Any]] = []
    seen_rates: set[tuple[str, str]] = set()
    for r in payload.tasas_interes:
        etiqueta = (r.etiqueta or "").strip()[:80]
        if not etiqueta:
            continue
        key = (r.tipo, etiqueta.lower())
        if key in seen_rates:
            continue
        seen_rates.add(key)
        tmv_r = max(0.0, round(float(r.tasa_mensual or 0.0), 4))
        tea_r = max(0.0, round(float(r.tasa_ea or 0.0), 4))
        if tmv_r > 0 and tea_r <= 0:
            tea_r = _tmv_to_ea(tmv_r)
        elif tea_r > 0 and tmv_r <= 0:
            tmv_r = _ea_to_tmv(tea_r)
        normalized_rates.append(
            {
                "tipo": r.tipo,
                "etiqueta": etiqueta,
                "tasa_mensual": tmv_r,
                "tasa_ea": tea_r,
            }
        )

    if tasa_mv_def <= 0 and normalized_rates:
        preferred = next(
            (r for r in normalized_rates if r["tipo"] == "compra_cuotas" and r["tasa_mensual"] > 0),
            None,
        ) or next(
            (r for r in normalized_rates if r["tipo"] == "compra_internacional" and r["tasa_mensual"] > 0),
            None,
        )
        if preferred is not None:
            tasa_mv_def = preferred["tasa_mensual"]
            tasa_ea_def = preferred["tasa_ea"]
    elif not normalized_rates and tasa_mv_def > 0:
        normalized_rates = [
            {
                "tipo": "compra_una_cuota",
                "etiqueta": "Compra a una cuota",
                "tasa_mensual": 0.0,
                "tasa_ea": 0.0,
            },
            {
                "tipo": "compra_cuotas",
                "etiqueta": "Compra a cuotas",
                "tasa_mensual": tasa_mv_def,
                "tasa_ea": tasa_ea_def,
            },
        ]

    movimientos: list[dict[str, Any]] = []
    for item in payload.movimientos:
        fecha_compra = _parse_iso_date(item.fecha_compra)
        valor_original = _non_neg(item.valor_original)
        if fecha_compra is None or valor_original <= 0:
            continue

        num_cuotas = max(1, int(item.num_cuotas or 1))
        cuota_actual = min(max(0, int(item.cuota_actual or 0)), num_cuotas)
        cuota_capital = (
            round(float(item.cuota_capital), 2)
            if item.cuota_capital and item.cuota_capital > 0
            else round(valor_original / num_cuotas, 2)
        )
        saldo_pendiente = _non_neg(item.saldo_pendiente)

        tmv = max(0.0, round(float(item.tasa_mensual or 0.0), 4))
        tea = max(0.0, round(float(item.tasa_ea or 0.0), 4))
        if tmv > 0 and tea <= 0:
            tea = _tmv_to_ea(tmv)
        elif tea > 0 and tmv <= 0:
            tmv = _ea_to_tmv(tea)

        incluir = not item.es_cargo_resumen
        desc = (item.descripcion or "").strip() or "Movimiento"

        movimientos.append(
            {
                "numero_autorizacion": item.numero_autorizacion.strip()
                if item.numero_autorizacion
                else None,
                "fecha_compra": fecha_compra,
                "descripcion": desc[:240],
                "tipo_operacion": item.tipo_operacion,
                "valor_original": valor_original,
                "cuota_actual": cuota_actual,
                "num_cuotas": num_cuotas,
                "cuota_capital": cuota_capital,
                "tasa_mensual": tmv,
                "tasa_ea": tea,
                "saldo_pendiente": saldo_pendiente,
                "moneda_original": item.moneda_original.strip().upper()[:8]
                if item.moneda_original
                else None,
                "valor_moneda_original": _non_neg_opt(item.valor_moneda_original),
                "incluir": incluir,
                "es_cargo_resumen": bool(item.es_cargo_resumen),
            }
        )

    return {
        "entidad": (payload.entidad or "Desconocida").strip()[:80],
        "ultimos_digitos": last4,
        "moneda_principal": (payload.moneda_principal or "COP").strip().upper()[:8],
        "cupo_total": _non_neg_opt(payload.cupo_total),
        "deuda_corte": _non_neg_opt(payload.deuda_corte),
        "disponible": _non_neg_opt(payload.disponible),
        "periodo_inicio": _parse_iso_date(payload.periodo_inicio),
        "periodo_fin": _parse_iso_date(payload.periodo_fin),
        "fecha_limite_pago": _parse_iso_date(payload.fecha_limite_pago),
        "pago_total": _non_neg_opt(payload.pago_total),
        "pago_minimo": _non_neg_opt(payload.pago_minimo),
        "saldo_anterior": _non_neg(payload.saldo_anterior),
        "compras_mes": _non_neg(payload.compras_mes),
        "intereses_corrientes": _non_neg(payload.intereses_corrientes),
        "intereses_mora": _non_neg(payload.intereses_mora),
        "avances": _non_neg(payload.avances),
        "otros_cargos": _non_neg(payload.otros_cargos),
        "pagos_abonos": _non_neg(payload.pagos_abonos),
        "cuota_manejo_detectada": _non_neg(payload.cuota_manejo_detectada),
        "tasa_mensual_default": tasa_mv_def,
        "tasa_ea_default": tasa_ea_def,
        "tasas_interes": normalized_rates,
        "movimientos": movimientos,
        "advertencias": [str(a).strip() for a in payload.advertencias if str(a).strip()],
    }


def parse_statement_with_gemini(
    raw: bytes,
    *,
    mime_type: str,
    api_key: str,
    model: str,
) -> dict[str, Any]:
    if mime_type not in ALLOWED_STATEMENT_MIME_TYPES:
        raise ValueError(f"Unsupported statement mime type: {mime_type}")

    b64_data = base64.b64encode(raw).decode("ascii")
    if mime_type == "application/pdf":
        media_block: dict[str, str] = {
            "type": "document",
            "data": b64_data,
            "mime_type": "application/pdf",
        }
    else:
        media_block = {
            "type": "image",
            "data": b64_data,
            "mime_type": mime_type,
        }

    client = genai.Client(api_key=api_key)
    interaction = client.interactions.create(
        model=model,
        input=[
            media_block,
            {"type": "text", "text": _STATEMENT_PROMPT},
        ],
        response_format={
            "type": "text",
            "mime_type": "application/json",
            "schema": _GeminiStatementPayload.model_json_schema(),
        },
        store=False,
    )

    output_text = getattr(interaction, "output_text", None) or ""
    payload = _GeminiStatementPayload.model_validate_json(_clean_json_text(output_text))
    return _normalize_payload(payload)


def parse_statement_with_bridge(
    raw: bytes,
    *,
    mime_type: str,
    bridge_url: str,
    api_key: str | None = None,
    model: str = "gemini-3.8-flash",
    timeout_seconds: float = 180.0,
) -> dict[str, Any]:
    if mime_type not in ALLOWED_STATEMENT_MIME_TYPES:
        raise ValueError(f"Unsupported statement mime type: {mime_type}")

    b64_data = base64.b64encode(raw).decode("ascii")
    data_url = f"data:{mime_type};base64,{b64_data}"
    if mime_type == "application/pdf":
        media_part: dict[str, Any] = {
            "type": "file",
            "file": {"file_data": data_url, "filename": "extracto.pdf"},
        }
    else:
        media_part = {
            "type": "image_url",
            "image_url": {"url": data_url},
        }

    schema_json = json.dumps(_GeminiStatementPayload.model_json_schema(), ensure_ascii=False)
    prompt = (
        f"{_STATEMENT_PROMPT}\n\n"
        "IMPORTANTE: Responde ÚNICAMENTE con un objeto JSON válido que cumpla exactamente este JSON Schema, "
        "sin texto adicional ni bloques markdown:\n"
        f"{schema_json}"
    )

    headers: dict[str, str] = {
        "Content-Type": "application/json",
        "X-Antigravity-Footer": "off",
    }
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    endpoint = f"{bridge_url.rstrip('/')}/v1/vision/chat/completions"
    body = {
        "model": model,
        "stream": False,
        "antigravity_footer": False,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    media_part,
                ],
            }
        ],
    }

    resp = httpx.post(endpoint, headers=headers, json=body, timeout=timeout_seconds)
    resp.raise_for_status()
    data = resp.json()
    choices = data.get("choices") or []
    content = (choices[0].get("message") or {}).get("content") if choices else ""
    if isinstance(content, list):
        content = "".join(
            part.get("text", "") for part in content if isinstance(part, dict)
        )
    cleaned = _clean_json_text(str(content or ""))
    if not cleaned:
        raise ValueError("Bridge returned empty content")
    payload = _GeminiStatementPayload.model_validate_json(cleaned)
    return _normalize_payload(payload)
