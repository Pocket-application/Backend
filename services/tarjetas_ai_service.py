import json
import logging
import re
import unicodedata
from typing import Any, Literal

import httpx
from google import genai
from pydantic import BaseModel, Field

from core.settings import settings
from models.cuenta import Cuenta
from models.tarjeta import TarjetaPlanCuotas
from services.tarjetas_service import normalize_tasas_interes, tmv_to_ea

logger = logging.getLogger(__name__)


# (platform_display_name, keywords, category: "promo_zero_co" | "international_online" | "digital_sub")
_PLATFORM_CATALOG: list[tuple[str, tuple[str, ...], str]] = [
    ("Mercado Libre", ("mercado libre", "mercadolibre", "mercpago", "mercado pago", "meli"), "promo_zero_co"),
    ("Falabella", ("falabella", "linio"), "promo_zero_co"),
    ("iShop", ("ishop",), "promo_zero_co"),
    ("Mac Center", ("mac center", "maccenter"), "promo_zero_co"),
    ("Amazon", ("amazon", "amzn", "kindle", "prime video"), "international_online"),
    ("Temu", ("temu",), "international_online"),
    ("AliExpress", ("aliexpress", "ali express", "alibaba"), "international_online"),
    ("Shein", ("shein",), "international_online"),
    ("eBay", ("ebay",), "international_online"),
    ("Steam", ("steam",), "international_online"),
    ("Anthropic / Claude", ("anthropic", "claude"), "digital_sub"),
    ("OpenAI / ChatGPT", ("openai", "chatgpt"), "digital_sub"),
    ("Google", ("google", "play store", "google one"), "digital_sub"),
    ("Apple", ("apple.com", "app store", "icloud"), "digital_sub"),
    ("Netflix", ("netflix",), "digital_sub"),
    ("Spotify", ("spotify",), "digital_sub"),
    ("Disney+", ("disney",), "digital_sub"),
    ("HBO / Max", ("hbomax", "hbo max", "dlo*help.hbo"), "digital_sub"),
    ("PlayStation", ("playstation", "psn"), "digital_sub"),
    ("Xbox", ("xbox",), "digital_sub"),
    ("Airbnb", ("airbnb",), "international_online"),
    ("Booking", ("booking",), "international_online"),
    ("Uber", ("uber",), "digital_sub"),
    ("Rappi", ("rappi",), "digital_sub"),
    ("Cursor", ("cursor",), "digital_sub"),
    ("GitHub", ("github",), "digital_sub"),
]


class _SugerenciaInteresAiPayload(BaseModel):
    tasa_mensual_sugerida: float = Field(ge=0, le=15)
    tasa_ea_sugerida: float | None = Field(default=None, ge=0, le=1000)
    sin_interes: bool = False
    cuotas_sugeridas: int | None = Field(default=None, ge=1, le=120)
    categoria_tasa: str = Field(min_length=1, max_length=80)
    plataforma_detectada: str | None = Field(default=None, max_length=80)
    es_plataforma_online: bool = False
    confianza: Literal["alta", "media", "baja"] = "media"
    explicacion: str = Field(min_length=1, max_length=500)
    advertencia: str | None = Field(default=None, max_length=350)


def _normalize_text(value: str) -> str:
    nfkd = unicodedata.normalize("NFKD", value or "")
    stripped = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", stripped).strip().lower()


def _detect_online_platform(descripcion: str) -> tuple[str | None, str | None]:
    norm = _normalize_text(descripcion)
    if not norm:
        return None, None
    for name, keywords, category in _PLATFORM_CATALOG:
        for kw in keywords:
            if kw in norm:
                return name, category
    return None, None


def _clean_json_text(text: str) -> str:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end != -1 and end > start:
        cleaned = cleaned[start : end + 1]
    return cleaned.strip()


def _select_relevant_history(
    descripcion: str,
    planes: list[TarjetaPlanCuotas],
    platform_name: str | None,
) -> list[dict[str, Any]]:
    norm_desc = _normalize_text(descripcion)
    tokens = {tok for tok in re.split(r"[^a-z0-9]+", norm_desc) if len(tok) >= 3}
    plat_kws: tuple[str, ...] = ()
    if platform_name:
        for name, kws, _ in _PLATFORM_CATALOG:
            if name == platform_name:
                plat_kws = kws
                break

    scored: list[tuple[int, TarjetaPlanCuotas]] = []
    for p in planes:
        p_norm = _normalize_text(str(p.descripcion or ""))
        score = 0
        if plat_kws and any(kw in p_norm for kw in plat_kws):
            score += 5
        p_tokens = {tok for tok in re.split(r"[^a-z0-9]+", p_norm) if len(tok) >= 3}
        score += len(tokens & p_tokens) * 2
        scored.append((score, p))

    scored.sort(key=lambda item: (item[0], item[1].fecha_compra), reverse=True)
    history: list[dict[str, Any]] = []
    for _, p in scored[:10]:
        history.append(
            {
                "descripcion": str(p.descripcion or "")[:80],
                "tipo_operacion": str(p.tipo_operacion),
                "num_cuotas": int(p.num_cuotas),  # type: ignore[arg-type]
                "tasa_mensual": round(float(p.tasa_mensual or 0), 4),
                "moneda_original": p.moneda_original,
            }
        )
    return history


def _build_context(
    cuenta: Cuenta,
    planes: list[TarjetaPlanCuotas],
    *,
    descripcion: str,
    num_cuotas: int,
    tipo_operacion: str,
    monto: float | None,
) -> tuple[dict[str, Any], str | None, str | None]:
    platform_name, platform_cat = _detect_online_platform(descripcion)
    rates = normalize_tasas_interes(cuenta.tasas_interes_detalle)
    def_mv = round(float(cuenta.tasa_mensual_default or 0), 4)
    def_ea = round(float(cuenta.tasa_ea_default or 0), 4)
    if def_mv > 0 and def_ea <= 0:
        def_ea = tmv_to_ea(def_mv)

    # Anonymized context only: NO usuario_id, email, ultimos_digitos, auth codes, or names.
    ctx = {
        "titulo_compra": descripcion.strip()[:160],
        "num_cuotas": int(num_cuotas),
        "tipo_operacion": tipo_operacion,
        "monto_cop": round(float(monto), 2) if monto is not None else None,
        "institucion_tarjeta": str(cuenta.institucion or "Banco no especificado")[:60],
        "tasa_mensual_default": def_mv,
        "tasa_ea_default": def_ea,
        "tasas_interes_extracto": rates,
        "plataforma_detectada_hint": platform_name,
        "categoria_plataforma_hint": platform_cat,
        "historial_planes_tarjeta": _select_relevant_history(descripcion, planes, platform_name),
    }
    return ctx, platform_name, platform_cat


def _build_prompt(context: dict[str, Any], idioma: str) -> str:
    schema_json = json.dumps(_SugerenciaInteresAiPayload.model_json_schema(), ensure_ascii=False)
    ctx_json = json.dumps(context, ensure_ascii=False)
    if idioma == "en":
        return (
            "You are a helpful personal finance assistant inside the Pocket app.\n"
            "Suggest the most realistic monthly interest rate (MV %) for a credit card purchase using:\n"
            "1. The purchase title and whether it is an online platform (Amazon, Mercado Libre, Temu, AliExpress, Shein, digital subscriptions, etc.).\n"
            "2. The selected installments (num_cuotas) and operation type (compra vs avance).\n"
            "3. The card's REAL saved statement rates (tasas_interes_extracto and tasa_mensual_default).\n"
            "4. The card's anonymized history (historial_planes_tarjeta), e.g., if Mercado Libre was billed at 0% on 2-3 installments or international USD purchases were auto-deferred to 24-36 installments with interest.\n"
            "Rules:\n"
            "- Always ground rates in tasas_interes_extracto or tasa_mensual_default (never invent arbitrary percentages).\n"
            "- If num_cuotas == 1 and tipo_operacion == 'compra', normally sin_interes=true and tasa_mensual_sugerida=0. If it is an international online platform (Amazon, Temu, AliExpress, Shein, Anthropic, OpenAI, etc.), warn in advertencia that USD billing may be auto-deferred to 24-36 installments with interest by some banks.\n"
            "- For 'avance', use the 'avances' rate (never 0% unless the statement says so).\n"
            "- Keep explicacion friendly and concise (1-2 short sentences). Keep advertencia optional and practical.\n"
            "- Never mention internal field names or account digits.\n"
            f"DATA:\n{ctx_json}\n\n"
            "IMPORTANT: Return ONLY a valid JSON object matching this exact schema (no markdown fences, no extra text):\n"
            f"{schema_json}"
        )
    return (
        "Eres un asistente cercano de finanzas personales dentro de la app Pocket.\n"
        "Sugiere la tasa de interés mensual vencida (% MV) más realista para una compra con tarjeta de crédito usando:\n"
        "1. El título de la compra y si corresponde a una plataforma en línea (Amazon, Mercado Libre, Temu, AliExpress, Shein, suscripciones digitales, etc.).\n"
        "2. El número de cuotas elegido (num_cuotas) y el tipo de operación (compra vs avance).\n"
        "3. Las tasas REALES guardadas del extracto de esta tarjeta (tasas_interes_extracto y tasa_mensual_default).\n"
        "4. El historial anonimizado de compras en esta tarjeta (historial_planes_tarjeta), por ejemplo si Mercado Libre suele facturar a 0% en pocas cuotas o si compras internacionales en USD suelen diferirse automáticamente a 24-36 cuotas con interés.\n"
        "Reglas estrictas:\n"
        "- Usa SIEMPRE las tasas reales de tasas_interes_extracto o tasa_mensual_default (no inventes porcentajes arbitrarios).\n"
        "- Si num_cuotas == 1 y tipo_operacion == 'compra', normalmente sin_interes=true y tasa_mensual_sugerida=0. Si es una plataforma internacional (Amazon, Temu, AliExpress, Shein, Anthropic, OpenAI, etc.), advierte brevemente en advertencia que si se cobra en USD algunos bancos la difieren automáticamente a 24-36 cuotas con interés.\n"
        "- Para 'avance', usa la tasa de 'avances' (nunca 0%).\n"
        "- Si detectas una plataforma como Mercado Libre con historial a 0% o promociones comunes a 0% en Colombia, indícalo claramente y recuerda confirmar en el checkout.\n"
        "- explicacion: 1 a 2 frases cortas, lenguaje sencillo y cercano.\n"
        "- advertencia: opcional y práctica.\n"
        f"DATOS:\n{ctx_json}\n\n"
        "IMPORTANTE: Responde ÚNICAMENTE con un objeto JSON válido que cumpla este esquema (sin bloques markdown ni texto adicional):\n"
        f"{schema_json}"
    )


def _call_bridge(prompt: str) -> str:
    url = f"{settings.antigravity_bridge_url.rstrip('/')}/v1/chat/completions"  # type: ignore[union-attr]
    headers: dict[str, str] = {
        "Content-Type": "application/json",
        "X-Antigravity-Footer": "off",
    }
    if settings.antigravity_bridge_api_key:
        headers["Authorization"] = f"Bearer {settings.antigravity_bridge_api_key}"
    body = {
        "model": settings.antigravity_bridge_model,
        "stream": False,
        "antigravity_footer": False,
        "messages": [{"role": "user", "content": prompt}],
    }
    resp = httpx.post(url, headers=headers, json=body, timeout=45.0)
    resp.raise_for_status()
    data = resp.json()
    choices = data.get("choices") or []
    content = (choices[0].get("message") or {}).get("content") if choices else ""
    if isinstance(content, list):
        content = "".join(part.get("text", "") for part in content if isinstance(part, dict))
    text = str(content or "").strip()
    if not text:
        raise ValueError("Empty bridge response")
    return text


def _call_gemini(prompt: str) -> str:
    client = genai.Client(api_key=settings.gemini_api_key)
    interaction = client.interactions.create(
        model=settings.gemini_model,
        input=[{"type": "text", "text": prompt}],
        response_format={
            "type": "text",
            "mime_type": "application/json",
            "schema": _SugerenciaInteresAiPayload.model_json_schema(),
        },
        store=False,
    )
    text = (getattr(interaction, "output_text", None) or "").strip()
    if not text:
        raise ValueError("Empty Gemini response")
    return text


def _post_validate_suggestion(
    raw: dict[str, Any],
    *,
    platform_hint: str | None,
    origen: Literal["antigravity_bridge", "gemini", "reglas"],
) -> dict[str, Any]:
    sin_interes = bool(raw.get("sin_interes"))
    tmv = 0.0 if sin_interes else max(0.0, min(15.0, round(float(raw.get("tasa_mensual_sugerida") or 0.0), 4)))
    if tmv <= 0.0:
        sin_interes = True
        tea = 0.0
    else:
        raw_ea = raw.get("tasa_ea_sugerida")
        tea = round(float(raw_ea), 4) if raw_ea is not None and float(raw_ea) > 0 else tmv_to_ea(tmv)

    plat = (raw.get("plataforma_detectada") or platform_hint or "").strip() or None
    es_online = bool(raw.get("es_plataforma_online") or plat is not None)
    cuotas_sug = raw.get("cuotas_sugeridas")
    if cuotas_sug is not None:
        try:
            cuotas_int = int(cuotas_sug)
            cuotas_sug = cuotas_int if 1 <= cuotas_int <= 120 else None
        except (TypeError, ValueError):
            cuotas_sug = None

    confianza = raw.get("confianza")
    if confianza not in ("alta", "media", "baja"):
        confianza = "media"

    return {
        "tasa_mensual_sugerida": tmv,
        "tasa_ea_sugerida": tea,
        "sin_interes": sin_interes,
        "cuotas_sugeridas": cuotas_sug,
        "categoria_tasa": str(raw.get("categoria_tasa") or "Compra").strip()[:80],
        "plataforma_detectada": plat[:80] if plat else None,
        "es_plataforma_online": es_online,
        "confianza": confianza,
        "explicacion": str(raw.get("explicacion") or "").strip()[:500],
        "advertencia": str(raw.get("advertencia")).strip()[:350] if raw.get("advertencia") else None,
        "origen": origen,
    }


def _find_rate(rates: list[dict], tipo: str) -> dict | None:
    return next((r for r in rates if r["tipo"] == tipo and r["tasa_mensual"] > 0), None)


def _build_rule_based_suggestion(
    cuenta: Cuenta,
    planes: list[TarjetaPlanCuotas],
    *,
    descripcion: str,
    num_cuotas: int,
    tipo_operacion: str,
    idioma: str,
) -> dict[str, Any]:
    en = idioma == "en"
    rates = normalize_tasas_interes(cuenta.tasas_interes_detalle)
    def_mv = round(float(cuenta.tasa_mensual_default or 0), 4)
    def_ea = round(float(cuenta.tasa_ea_default or 0), 4)
    if def_mv > 0 and def_ea <= 0:
        def_ea = tmv_to_ea(def_mv)

    platform_name, platform_cat = _detect_online_platform(descripcion)
    is_intl_or_sub = platform_cat in ("international_online", "digital_sub")
    norm_desc = _normalize_text(descripcion)

    # Check matching historical plans on this card
    matched_history: list[TarjetaPlanCuotas] = []
    kws: tuple[str, ...] = ()
    if platform_name:
        for name, p_kws, _ in _PLATFORM_CATALOG:
            if name == platform_name:
                kws = p_kws
                break
    for p in planes:
        pn = _normalize_text(str(p.descripcion or ""))
        if kws and any(kw in pn for kw in kws):
            matched_history.append(p)
        elif len(norm_desc) >= 5 and norm_desc in pn:
            matched_history.append(p)

    # 1. Cash advances always carry financing rate
    if tipo_operacion == "avance":
        adv_rate = _find_rate(rates, "avances") or _find_rate(rates, "compra_cuotas")
        tmv = adv_rate["tasa_mensual"] if adv_rate else def_mv
        tea = adv_rate["tasa_ea"] if adv_rate else def_ea
        label = adv_rate["etiqueta"] if adv_rate else ("Cash advances" if en else "Avances")
        return _post_validate_suggestion(
            {
                "tasa_mensual_sugerida": tmv,
                "tasa_ea_sugerida": tea,
                "sin_interes": tmv <= 0,
                "categoria_tasa": label,
                "plataforma_detectada": platform_name,
                "es_plataforma_online": platform_name is not None,
                "confianza": "alta" if adv_rate else "media",
                "explicacion": (
                    f"Cash advances typically accrue the card's {tmv:.4f}% MV rate from day one."
                    if en
                    else f"Los avances suelen generar intereses desde el primer día a la tasa de {tmv:.4f}% MV de tu tarjeta."
                ),
                "advertencia": (
                    "Check if an additional cash advance fee applies."
                    if en
                    else "Verifica si además aplica comisión por avance."
                ),
            },
            platform_hint=platform_name,
            origen="reglas",
        )

    # 2. Single installment purchases
    if num_cuotas <= 1:
        zero_rate = next((r for r in rates if r["tipo"] == "compra_una_cuota"), None)
        label = zero_rate["etiqueta"] if zero_rate else ("1 installment" if en else "Compra a una cuota")
        warn = None
        if is_intl_or_sub and platform_name:
            warn = (
                f"If {platform_name} bills in USD, some banks automatically defer it to 24-36 installments with interest."
                if en
                else f"Si {platform_name} cobra en USD, algunos bancos la difieren automáticamente a 24-36 cuotas con interés."
            )
        return _post_validate_suggestion(
            {
                "tasa_mensual_sugerida": 0.0,
                "tasa_ea_sugerida": 0.0,
                "sin_interes": True,
                "categoria_tasa": label,
                "plataforma_detectada": platform_name,
                "es_plataforma_online": platform_name is not None,
                "confianza": "alta",
                "explicacion": (
                    "Single-installment purchases normally carry 0% interest if paid in full on the due date."
                    if en
                    else "Las compras a 1 cuota normalmente no generan interés si pagas el corte completo a tiempo."
                ),
                "advertencia": warn,
            },
            platform_hint=platform_name,
            origen="reglas",
        )

    # 3. Multi-installment purchases: check historical 0% match first
    zero_hist = next(
        (p for p in matched_history if float(p.tasa_mensual or 0) == 0 and int(p.num_cuotas) > 1),  # type: ignore[arg-type]
        None,
    )
    if zero_hist is not None:
        return _post_validate_suggestion(
            {
                "tasa_mensual_sugerida": 0.0,
                "tasa_ea_sugerida": 0.0,
                "sin_interes": True,
                "categoria_tasa": "Promoción 0%" if not en else "0% Promo",
                "plataforma_detectada": platform_name,
                "es_plataforma_online": platform_name is not None,
                "confianza": "alta",
                "explicacion": (
                    f"In your card history, {platform_name or descripcion} was previously billed at 0% over {int(zero_hist.num_cuotas)} installments."
                    if en
                    else f"En tu historial, {platform_name or descripcion} ya facturó a 0% en {int(zero_hist.num_cuotas)} cuotas."
                ),
                "advertencia": (
                    "Confirm that the 0% interest promotion was active at checkout."
                    if en
                    else "Confirma en el checkout que la promoción sin interés sí aplicó a esta compra."
                ),
            },
            platform_hint=platform_name,
            origen="reglas",
        )

    # 4. Mercado Libre common 0% promo in Colombia (up to 12 cuotas)
    if platform_name == "Mercado Libre" and num_cuotas <= 12:
        return _post_validate_suggestion(
            {
                "tasa_mensual_sugerida": 0.0,
                "tasa_ea_sugerida": 0.0,
                "sin_interes": True,
                "categoria_tasa": "Promoción Mercado Libre (0%)" if not en else "Mercado Libre Promo (0%)",
                "plataforma_detectada": platform_name,
                "es_plataforma_online": True,
                "confianza": "media",
                "explicacion": (
                    "Mercado Libre frequently offers 0% interest installments with participating bank cards."
                    if en
                    else "Mercado Libre suele ofrecer cuotas sin interés con varios bancos en Colombia."
                ),
                "advertencia": (
                    f"If this listing did not include a 0% promo, your card's {def_mv:.4f}% MV rate will apply."
                    if en
                    else f"Si la publicación no tenía promoción sin interés, aplicaría tu tasa de {def_mv:.4f}% MV."
                ),
            },
            platform_hint=platform_name,
            origen="reglas",
        )

    # 5. International online platforms (Amazon, Temu, AliExpress, Shein, etc.)
    if is_intl_or_sub and platform_name:
        intl_rate = _find_rate(rates, "compra_internacional") or _find_rate(rates, "compra_cuotas")
        tmv = intl_rate["tasa_mensual"] if intl_rate else def_mv
        tea = intl_rate["tasa_ea"] if intl_rate else def_ea
        label = intl_rate["etiqueta"] if intl_rate else (
            "International / Online purchase" if en else "Compra internacional / en línea"
        )
        return _post_validate_suggestion(
            {
                "tasa_mensual_sugerida": tmv,
                "tasa_ea_sugerida": tea,
                "sin_interes": tmv <= 0,
                "categoria_tasa": label,
                "plataforma_detectada": platform_name,
                "es_plataforma_online": True,
                "confianza": "alta" if intl_rate else "media",
                "explicacion": (
                    f"Purchases on {platform_name} over {num_cuotas} installments use your card's {tmv:.4f}% MV financing rate."
                    if en
                    else f"Las compras en {platform_name} a {num_cuotas} cuotas suelen usar la tasa de {tmv:.4f}% MV de tu tarjeta."
                ),
                "advertencia": (
                    "Verify currency conversion (USD/COP) when your statement closes."
                    if en
                    else "Verifica el valor final si el cobro se hace en dólares (USD) al corte."
                ),
            },
            platform_hint=platform_name,
            origen="reglas",
        )

    # 6. Standard multi-installment purchase
    std_rate = _find_rate(rates, "compra_cuotas")
    tmv = std_rate["tasa_mensual"] if std_rate else def_mv
    tea = std_rate["tasa_ea"] if std_rate else def_ea
    label = std_rate["etiqueta"] if std_rate else ("Installment purchase" if en else "Compra a cuotas")
    return _post_validate_suggestion(
        {
            "tasa_mensual_sugerida": tmv,
            "tasa_ea_sugerida": tea,
            "sin_interes": tmv <= 0,
            "categoria_tasa": label,
            "plataforma_detectada": platform_name,
            "es_plataforma_online": platform_name is not None,
            "confianza": "alta" if std_rate else "media",
            "explicacion": (
                f"Over {num_cuotas} installments, this card applies {tmv:.4f}% MV ({tea:.4f}% EA)."
                if en
                else f"A {num_cuotas} cuotas, tu tarjeta aplica la tasa vigente de {tmv:.4f}% MV ({tea:.4f}% EA)."
            ),
            "advertencia": None,
        },
        platform_hint=platform_name,
        origen="reglas",
    )


def sugerir_interes_compra(
    cuenta: Cuenta,
    planes: list[TarjetaPlanCuotas],
    *,
    descripcion: str,
    num_cuotas: int,
    tipo_operacion: str,
    monto: float | None = None,
    idioma: str = "es",
) -> dict[str, Any]:
    context, platform_name, _ = _build_context(
        cuenta,
        planes,
        descripcion=descripcion,
        num_cuotas=num_cuotas,
        tipo_operacion=tipo_operacion,
        monto=monto,
    )
    prompt = _build_prompt(context, idioma)

    if settings.antigravity_bridge_url:
        try:
            raw_text = _call_bridge(prompt)
            parsed = _SugerenciaInteresAiPayload.model_validate_json(_clean_json_text(raw_text))
            return _post_validate_suggestion(
                parsed.model_dump(),
                platform_hint=platform_name,
                origen="antigravity_bridge",
            )
        except Exception as exc:
            logger.warning("Antigravity bridge interest suggestion failed (%s)", type(exc).__name__)

    if settings.gemini_api_key:
        try:
            raw_text = _call_gemini(prompt)
            parsed = _SugerenciaInteresAiPayload.model_validate_json(_clean_json_text(raw_text))
            return _post_validate_suggestion(
                parsed.model_dump(),
                platform_hint=platform_name,
                origen="gemini",
            )
        except Exception as exc:
            logger.warning("Gemini interest suggestion failed (%s)", type(exc).__name__)

    return _build_rule_based_suggestion(
        cuenta,
        planes,
        descripcion=descripcion,
        num_cuotas=num_cuotas,
        tipo_operacion=tipo_operacion,
        idioma=idioma,
    )
