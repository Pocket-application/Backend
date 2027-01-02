import json
import logging
import re
from datetime import date
from typing import Any, Literal

import httpx
from google import genai
from pydantic import BaseModel, Field

from core.settings import settings

logger = logging.getLogger(__name__)

WEEKDAYS_ES = ["Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom"]
WEEKDAYS_EN = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

SECTION_LABELS = {
    "es": {
        "kpis": "Resumen general del período",
        "flujo_caja": "Flujo de caja comparativo",
        "evolucion_patrimonio": "Evolución del flujo acumulado",
        "por_categoria": "Distribución por categoría",
        "fijos_vs_variables": "Gastos fijos vs variables",
        "por_dia_semana": "Patrón por día de la semana",
        "por_cuenta": "Actividad por cuenta",
        "top_gastos": "Principales movimientos del período",
    },
    "en": {
        "kpis": "Period overview",
        "flujo_caja": "Comparative cash flow",
        "evolucion_patrimonio": "Cumulative flow evolution",
        "por_categoria": "Category breakdown",
        "fijos_vs_variables": "Fixed vs variable expenses",
        "por_dia_semana": "Pattern by weekday",
        "por_cuenta": "Activity by account",
        "top_gastos": "Top transactions in period",
    },
}


class _ReportAiPayload(BaseModel):
    titulo: str = Field(min_length=1, max_length=120)
    explicacion: str = Field(min_length=1, max_length=900)
    puntos_clave: list[str] = Field(default_factory=list, max_length=5)
    recomendaciones: list[str] = Field(default_factory=list, max_length=5)


def _fmt_cop(value: float | int | None) -> str:
    n = float(value or 0.0)
    abs_s = f"{abs(n):,.0f}".replace(",", ".")
    return f"-${abs_s}" if n < 0 else f"${abs_s}"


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


def _extract_section_context(
    resumen: dict[str, Any],
    seccion: str,
    fecha_inicio: date,
    fecha_fin: date,
    tipo_movimiento: str | None,
    idioma: str,
) -> dict[str, Any]:
    weekdays = WEEKDAYS_EN if idioma == "en" else WEEKDAYS_ES
    base: dict[str, Any] = {
        "seccion": seccion,
        "periodo": f"{fecha_inicio.isoformat()} a {fecha_fin.isoformat()}",
        "filtro_tipo": tipo_movimiento or "Todos",
    }

    if seccion == "kpis":
        comp = resumen.get("comparativa_anterior") or {}
        ritmo = resumen.get("ritmo_gasto") or {}
        base["datos"] = {
            "ingresos": round(float(resumen.get("ingresos") or 0), 2),
            "egresos": round(float(resumen.get("egresos") or 0), 2),
            "balance_neto": round(float(resumen.get("balance_neto") or 0), 2),
            "tasa_ahorro_pct": resumen.get("tasa_ahorro"),
            "gasto_diario_promedio": round(float(ritmo.get("gasto_diario_promedio") or 0), 2),
            "proyeccion_mensual": round(float(ritmo.get("proyeccion_mensual") or 0), 2),
            "comparativa_anterior": {
                "variacion_ingresos_pct": comp.get("variacion_ingresos_pct"),
                "variacion_egresos_pct": comp.get("variacion_egresos_pct"),
                "ingresos_anterior": comp.get("ingresos_anterior"),
                "egresos_anterior": comp.get("egresos_anterior"),
            },
        }
    elif seccion == "flujo_caja":
        series = resumen.get("flujo_caja") or []
        base["datos"] = {
            "puntos": [
                {
                    "label": p.get("label"),
                    "ingresos": round(float(p.get("ingresos") or 0), 2),
                    "egresos": round(float(p.get("egresos") or 0), 2),
                    "neto": round(float(p.get("neto") or 0), 2),
                }
                for p in series[:14]
            ],
            "total_ingresos": round(float(resumen.get("ingresos") or 0), 2),
            "total_egresos": round(float(resumen.get("egresos") or 0), 2),
            "balance_neto": round(float(resumen.get("balance_neto") or 0), 2),
        }
    elif seccion == "evolucion_patrimonio":
        pts = resumen.get("evolucion_patrimonio") or []
        first_val = float(pts[0].get("patrimonio") or 0) if pts else 0.0
        last_val = float(pts[-1].get("patrimonio") or 0) if pts else 0.0
        min_val = min((float(p.get("patrimonio") or 0) for p in pts), default=0.0)
        max_val = max((float(p.get("patrimonio") or 0) for p in pts), default=0.0)
        base["datos"] = {
            "inicio": round(first_val, 2),
            "fin": round(last_val, 2),
            "cambio": round(last_val - first_val, 2),
            "minimo": round(min_val, 2),
            "maximo": round(max_val, 2),
            "cantidad_puntos": len(pts),
        }
    elif seccion == "por_categoria":
        cats = resumen.get("por_categoria") or []
        base["datos"] = {
            "categorias": [
                {
                    "categoria": c.get("categoria"),
                    "monto": round(float(c.get("monto") or 0), 2),
                    "porcentaje": round(float(c.get("porcentaje") or 0), 1),
                }
                for c in cats[:8]
            ]
        }
    elif seccion == "fijos_vs_variables":
        fv = resumen.get("fijos_vs_variables") or []
        base["datos"] = {
            "distribucion": [
                {
                    "tipo": item.get("tipo"),
                    "monto": round(float(item.get("monto") or 0), 2),
                    "porcentaje": round(float(item.get("porcentaje") or 0), 1),
                    "cantidad": int(item.get("cantidad") or 0),
                }
                for item in fv
            ]
        }
    elif seccion == "por_dia_semana":
        wd = resumen.get("por_dia_semana") or []
        base["datos"] = {
            "dias": [
                {
                    "dia": weekdays[int(d.get("dia_index") or 0) % 7],
                    "monto": round(float(d.get("monto") or 0), 2),
                    "cantidad": int(d.get("cantidad") or 0),
                }
                for d in wd
            ]
        }
    elif seccion == "por_cuenta":
        accs = resumen.get("por_cuenta") or []
        base["datos"] = {
            "cuentas": [
                {
                    "cuenta": a.get("cuenta"),
                    "ingresos": round(float(a.get("ingresos") or 0), 2),
                    "egresos": round(float(a.get("egresos") or 0), 2),
                    "neto": round(float(a.get("neto") or 0), 2),
                }
                for a in accs[:10]
            ]
        }
    elif seccion == "top_gastos":
        tops = resumen.get("top_gastos") or []
        base["datos"] = {
            "movimientos": [
                {
                    "fecha": m.get("fecha"),
                    "descripcion": str(m.get("descripcion") or "")[:60],
                    "categoria": m.get("categoria"),
                    "monto": round(float(m.get("monto") or 0), 2),
                }
                for m in tops[:5]
            ],
            "total_egresos_periodo": round(float(resumen.get("egresos") or 0), 2),
        }
    return base


def _build_prompt(context: dict[str, Any], idioma: str) -> str:
    schema_json = json.dumps(_ReportAiPayload.model_json_schema(), ensure_ascii=False)
    ctx_json = json.dumps(context, ensure_ascii=False)
    if idioma == "en":
        return (
            "You are a friendly personal finance assistant inside the Pocket app.\n"
            "Explain what the following report section data means in plain, everyday English (no technical jargon).\n"
            "Rules:\n"
            "- Be brief, warm, and clear.\n"
            "- Cite exact amounts in COP format when present (e.g. $1.500.000).\n"
            "- explicacion: 2 to 3 short sentences explaining what this section shows and what stands out.\n"
            "- puntos_clave: 2 to 3 short bullet strings (max 15 words each).\n"
            "- recomendaciones: 1 to 3 practical, concrete suggestions (or positive reinforcement if numbers look healthy).\n"
            "- If there are no movements/data, say so clearly and suggest widening the date range.\n"
            "- Never invent numbers not in the data.\n"
            f"DATA:\n{ctx_json}\n\n"
            "IMPORTANT: Return ONLY a valid JSON object matching this exact schema (no markdown fences, no extra text):\n"
            f"{schema_json}"
        )
    return (
        "Eres un asistente cercano de finanzas personales dentro de la app Pocket.\n"
        "Explica en español sencillo y cotidiano (sin jerga contable ni tecnicismos) qué dicen los datos de esta sección del reporte.\n"
        "Reglas:\n"
        "- Sé breve, claro y fácil de entender para cualquier persona.\n"
        "- Cita montos reales en formato COP cuando existan (ej. $1.500.000).\n"
        "- explicacion: 2 a 3 frases cortas contando qué muestra esta sección y qué es lo más llamativo.\n"
        "- puntos_clave: 2 a 3 ideas cortas (máximo 15 palabras cada una).\n"
        "- recomendaciones: 1 a 3 consejos prácticos y realistas basados en esos números (o felicita si todo se ve sano).\n"
        "- Si no hay datos en el rango, explícalo con amabilidad y sugiere ampliar fechas o revisar filtros.\n"
        "- Nunca inventes cifras que no estén en los datos.\n"
        f"DATOS:\n{ctx_json}\n\n"
        "IMPORTANTE: Responde ÚNICAMENTE con un objeto JSON válido que cumpla este esquema (sin bloques markdown ni texto adicional):\n"
        f"{schema_json}"
    )


def _normalize_ai_payload(raw_text: str, seccion: str, idioma: str) -> dict[str, Any]:
    cleaned = _clean_json_text(raw_text)
    payload = _ReportAiPayload.model_validate_json(cleaned)
    fallback_title = SECTION_LABELS.get(idioma, SECTION_LABELS["es"]).get(seccion, seccion)
    return {
        "titulo": (payload.titulo or fallback_title).strip()[:120],
        "explicacion": payload.explicacion.strip()[:900],
        "puntos_clave": [str(p).strip() for p in payload.puntos_clave if str(p).strip()][:3],
        "recomendaciones": [str(r).strip() for r in payload.recomendaciones if str(r).strip()][:3],
    }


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
    resp = httpx.post(url, headers=headers, json=body, timeout=60.0)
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
            "schema": _ReportAiPayload.model_json_schema(),
        },
        store=False,
    )
    text = (getattr(interaction, "output_text", None) or "").strip()
    if not text:
        raise ValueError("Empty Gemini response")
    return text


def _build_rule_based_analysis(
    resumen: dict[str, Any],
    seccion: str,
    idioma: str,
) -> dict[str, Any]:
    en = idioma == "en"
    title = SECTION_LABELS["en" if en else "es"].get(seccion, seccion)
    ingresos = float(resumen.get("ingresos") or 0)
    egresos = float(resumen.get("egresos") or 0)
    balance = float(resumen.get("balance_neto") or 0)
    tasa = resumen.get("tasa_ahorro")
    ritmo = resumen.get("ritmo_gasto") or {}
    gasto_diario = float(ritmo.get("gasto_diario_promedio") or 0)
    proy = float(ritmo.get("proyeccion_mensual") or 0)

    if seccion == "kpis":
        explicacion = (
            f"In this period you earned {_fmt_cop(ingresos)} and spent {_fmt_cop(egresos)}, leaving a net balance of {_fmt_cop(balance)}."
            if en
            else f"En este período recibiste {_fmt_cop(ingresos)} y gastaste {_fmt_cop(egresos)}, lo que te deja un balance neto de {_fmt_cop(balance)}."
        )
        puntos = [
            f"{'Savings rate' if en else 'Tasa de ahorro'}: {tasa:.1f}%" if tasa is not None else ("No income recorded yet" if en else "Aún no hay ingresos registrados"),
            f"{'Daily average spend' if en else 'Gasto diario promedio'}: {_fmt_cop(gasto_diario)}",
            f"{'Monthly pace' if en else 'Proyección mensual'}: {_fmt_cop(proy)}",
        ]
        if balance < 0:
            recs = [
                "You spent more than you earned; review your top expenses before adding new commitments."
                if en
                else "Gastaste más de lo que entró; revisa tus gastos más grandes antes de asumir nuevos compromisos."
            ]
        elif tasa is not None and tasa >= 20:
            recs = [
                "Strong savings rate! Consider moving part of that surplus to a savings pocket or extra debt payment."
                if en
                else "¡Muy buen ritmo de ahorro! Considera pasar parte del excedente a un bolsillo o abono a deudas."
            ]
        else:
            recs = [
                "Try setting aside at least 10% to 20% of income right when it arrives."
                if en
                else "Intenta separar entre un 10% y 20% apenas recibas tu ingreso para mejorar tu margen."
            ]
        return {"titulo": title, "explicacion": explicacion, "puntos_clave": puntos, "recomendaciones": recs}

    if seccion == "flujo_caja":
        series = resumen.get("flujo_caja") or []
        neg_periods = [p.get("label") for p in series if float(p.get("neto") or 0) < 0]
        if not series:
            return {
                "titulo": title,
                "explicacion": "No cash flow data found for this date range." if en else "No hay movimientos suficientes para dibujar el flujo en estas fechas.",
                "puntos_clave": [],
                "recomendaciones": ["Try selecting a wider period." if en else "Prueba ampliando el rango de fechas."],
            }
        explicacion = (
            f"This chart compares money coming in ({_fmt_cop(ingresos)}) vs going out ({_fmt_cop(egresos)}) across {len(series)} periods."
            if en
            else f"Aquí ves cuándo entró dinero ({_fmt_cop(ingresos)}) y cuándo salió ({_fmt_cop(egresos)}) a lo largo de {len(series)} cortes."
        )
        puntos = [
            f"{'Negative periods' if en else 'Períodos en negativo'}: {len(neg_periods)}",
            f"{'Overall net flow' if en else 'Resultado total'}: {_fmt_cop(balance)}",
        ]
        recs = [
            (
                "Plan recurring payments closer to your income dates to avoid tight dips."
                if en
                else "Alinea tus pagos grandes con tus fechas de ingreso para evitar picos en negativo."
            )
            if neg_periods
            else (
                "Every tracked period stayed positive or balanced. Keep that steady rhythm."
                if en
                else "Todos los tramos se mantuvieron equilibrados o en positivo. Sigue con ese ritmo."
            )
        ]
        return {"titulo": title, "explicacion": explicacion, "puntos_clave": puntos, "recomendaciones": recs}

    if seccion == "evolucion_patrimonio":
        pts = resumen.get("evolucion_patrimonio") or []
        if not pts:
            return {
                "titulo": title,
                "explicacion": "No cumulative data yet for these dates." if en else "Aún no hay datos acumulados en este rango.",
                "puntos_clave": [],
                "recomendaciones": ["Pick a broader date range or log transactions." if en else "Elige un rango más amplio o registra movimientos."],
            }
        start_v = float(pts[0].get("patrimonio") or 0)
        end_v = float(pts[-1].get("patrimonio") or 0)
        diff = end_v - start_v
        explicacion = (
            f"This line shows how your accumulated balance moved from {_fmt_cop(start_v)} to {_fmt_cop(end_v)} ({_fmt_cop(diff)})."
            if en
            else f"Esta línea muestra cómo fue subiendo o bajando tu acumulado desde {_fmt_cop(start_v)} hasta {_fmt_cop(end_v)} ({_fmt_cop(diff)})."
        )
        puntos = [
            f"{'Starting point' if en else 'Inicio'}: {_fmt_cop(start_v)}",
            f"{'Current end' if en else 'Cierre'}: {_fmt_cop(end_v)}",
        ]
        recs = [
            "Look at the steepest drops to see which single day or bill weighed the most."
            if en
            else "Si ves caídas bruscas, revisa ese día para identificar qué pago o gasto pesó más."
        ]
        return {"titulo": title, "explicacion": explicacion, "puntos_clave": puntos, "recomendaciones": recs}

    if seccion == "por_categoria":
        cats = resumen.get("por_categoria") or []
        if not cats:
            return {
                "titulo": title,
                "explicacion": "No categories found for this filter." if en else "No hay categorías con movimientos para este filtro.",
                "puntos_clave": [],
                "recomendaciones": ["Try removing the category filter or expanding dates." if en else "Prueba quitando filtros o ampliando las fechas."],
            }
        top = cats[0]
        top_pct = float(top.get("porcentaje") or 0)
        explicacion = (
            f"Your top category is {top.get('categoria')} with {_fmt_cop(top.get('monto'))} ({top_pct:.1f}% of the total shown)."
            if en
            else f"Tu categoría principal es {top.get('categoria')}, con {_fmt_cop(top.get('monto'))} ({top_pct:.1f}% del total mostrado)."
        )
        puntos = [f"{c.get('categoria')}: {_fmt_cop(c.get('monto'))} ({float(c.get('porcentaje') or 0):.1f}%)" for c in cats[:3]]
        recs = [
            (
                f"{top.get('categoria')} takes over 40% of the total; check if a monthly budget cap helps keep it in check."
                if en
                else f"{top.get('categoria')} concentra más del 40% del total; ponerle un tope mensual te ayudará a controlarlo."
            )
            if top_pct >= 40
            else (
                "Your spending is fairly spread out. Focus on trimming small recurring amounts in the top 2 categories."
                if en
                else "Tu distribución está bastante repartida; pequeños recortes en las 2 primeras categorías ya marcan diferencia."
            )
        ]
        return {"titulo": title, "explicacion": explicacion, "puntos_clave": puntos, "recomendaciones": recs}

    if seccion == "fijos_vs_variables":
        fv = resumen.get("fijos_vs_variables") or []
        fijo = next((i for i in fv if i.get("tipo") == "Fijo"), {})
        var = next((i for i in fv if i.get("tipo") == "Variable"), {})
        f_pct = float(fijo.get("porcentaje") or 0)
        v_pct = float(var.get("porcentaje") or 0)
        explicacion = (
            f"Fixed expenses represent {f_pct:.1f}% ({_fmt_cop(fijo.get('monto'))}) and variable spending is {v_pct:.1f}% ({_fmt_cop(var.get('monto'))})."
            if en
            else f"Tus gastos fijos pesan {f_pct:.1f}% ({_fmt_cop(fijo.get('monto'))}) y los variables {v_pct:.1f}% ({_fmt_cop(var.get('monto'))})."
        )
        puntos = [
            f"{'Fixed' if en else 'Fijos'}: {int(fijo.get('cantidad') or 0)} {'tx' if en else 'mov.'} · {_fmt_cop(fijo.get('monto'))}",
            f"{'Variable' if en else 'Variables'}: {int(var.get('cantidad') or 0)} {'tx' if en else 'mov.'} · {_fmt_cop(var.get('monto'))}",
        ]
        recs = [
            (
                "Fixed bills are high (>60%); check subscriptions, plans, or debt fees you can renegotiate."
                if en
                else "Los gastos fijos superan el 60%; revisa suscripciones, planes o cuotas que puedas ajustar."
            )
            if f_pct > 60
            else (
                "Variable spending is easier to adjust quickly—set a weekly limit for non-essential purchases."
                if en
                else "Tu gasto variable es el más fácil de ajustar rápido: define un tope semanal para compras no esenciales."
            )
        ]
        return {"titulo": title, "explicacion": explicacion, "puntos_clave": puntos, "recomendaciones": recs}

    if seccion == "por_dia_semana":
        wd = resumen.get("por_dia_semana") or []
        weekdays = WEEKDAYS_EN if en else WEEKDAYS_ES
        active = [d for d in wd if float(d.get("monto") or 0) > 0]
        if not active:
            return {
                "titulo": title,
                "explicacion": "No daily spending pattern available yet." if en else "Todavía no hay suficientes gastos para ver tu patrón semanal.",
                "puntos_clave": [],
                "recomendaciones": ["Try selecting a full month." if en else "Selecciona un mes completo para detectar tendencias."],
            }
        peak = max(active, key=lambda d: float(d.get("monto") or 0))
        peak_name = weekdays[int(peak.get("dia_index") or 0) % 7]
        explicacion = (
            f"{peak_name} is your heaviest spending day, totaling {_fmt_cop(peak.get('monto'))} across {int(peak.get('cantidad') or 0)} transactions."
            if en
            else f"{peak_name} es el día en que más gastas, sumando {_fmt_cop(peak.get('monto'))} en {int(peak.get('cantidad') or 0)} movimientos."
        )
        puntos = [
            f"{'Peak day' if en else 'Día pico'}: {peak_name} ({_fmt_cop(peak.get('monto'))})",
            f"{'Active spending days' if en else 'Días con gasto'}: {len(active)}/7",
        ]
        recs = [
            f"Before {peak_name}, plan purchases ahead so impulse spending does not spike."
            if en
            else f"Antes del {peak_name}, define lo que realmente necesitas comprar para evitar gastos impulsivos."
        ]
        return {"titulo": title, "explicacion": explicacion, "puntos_clave": puntos, "recomendaciones": recs}

    if seccion == "por_cuenta":
        accs = resumen.get("por_cuenta") or []
        if not accs:
            return {
                "titulo": title,
                "explicacion": "No account activity found in this period." if en else "No se registró actividad por cuenta en estas fechas.",
                "puntos_clave": [],
                "recomendaciones": ["Check your account or date filters." if en else "Revisa los filtros de cuenta o de fecha."],
            }
        top_out = max(accs, key=lambda a: float(a.get("egresos") or 0))
        explicacion = (
            f"{top_out.get('cuenta')} handled the highest outflow ({_fmt_cop(top_out.get('egresos'))}) during this period."
            if en
            else f"{top_out.get('cuenta')} concentró la mayor salida de dinero ({_fmt_cop(top_out.get('egresos'))}) en este período."
        )
        puntos = [f"{a.get('cuenta')}: {'Net' if en else 'Neto'} {_fmt_cop(a.get('neto'))}" for a in accs[:3]]
        recs = [
            "Keep bills concentrated in one account so tracking balances and avoiding surprise overdrafts is easier."
            if en
            else "Concentrar tus pagos fijos en una sola cuenta facilita vigilar el saldo y evitar sorpresas."
        ]
        return {"titulo": title, "explicacion": explicacion, "puntos_clave": puntos, "recomendaciones": recs}

    # top_gastos
    tops = resumen.get("top_gastos") or []
    if not tops:
        return {
            "titulo": title,
            "explicacion": "No standout movements in this date range." if en else "No hay movimientos destacados en este rango de fechas.",
            "puntos_clave": [],
            "recomendaciones": ["Widen the period to spot your largest items." if en else "Amplía las fechas para ver tus movimientos más altos."],
        }
    biggest = tops[0]
    pct_of_exp = (float(biggest.get("monto") or 0) / egresos * 100) if egresos > 0 else 0
    explicacion = (
        f"Your largest movement was '{biggest.get('descripcion')}' ({_fmt_cop(biggest.get('monto'))}) in {biggest.get('categoria')}."
        if en
        else f"Tu movimiento más alto fue «{biggest.get('descripcion')}» por {_fmt_cop(biggest.get('monto'))} en {biggest.get('categoria')}."
    )
    puntos = [f"{m.get('descripcion')}: {_fmt_cop(m.get('monto'))}" for m in tops[:3]]
    recs = [
        (
            f"Just that top item represents {pct_of_exp:.0f}% of your period spending—check whether it was a one-off or recurring."
            if en
            else f"Solo ese movimiento representa cerca del {pct_of_exp:.0f}% de lo gastado; revisa si fue algo puntual o si se va a repetir."
        )
        if pct_of_exp >= 25
        else (
            "Check if any of these top items can be spread out, renegotiated, or budgeted ahead."
            if en
            else "Revisa si alguno de estos pagos grandes se puede presupuestar con anticipación o renegociar."
        )
    ]
    return {"titulo": title, "explicacion": explicacion, "puntos_clave": puntos, "recomendaciones": recs}


def analizar_seccion_reporte(
    resumen: dict[str, Any],
    *,
    seccion: str,
    fecha_inicio: date,
    fecha_fin: date,
    tipo_movimiento: str | None = None,
    idioma: Literal["es", "en"] = "es",
) -> dict[str, Any]:
    context = _extract_section_context(resumen, seccion, fecha_inicio, fecha_fin, tipo_movimiento, idioma)
    prompt = _build_prompt(context, idioma)

    if settings.antigravity_bridge_url:
        try:
            raw = _call_bridge(prompt)
            parsed = _normalize_ai_payload(raw, seccion, idioma)
            return {"seccion": seccion, **parsed, "origen": "antigravity_bridge", "en_cache": False}
        except Exception as exc:
            logger.warning("Report AI analysis via bridge failed (%s)", type(exc).__name__)

    if settings.gemini_api_key:
        try:
            raw = _call_gemini(prompt)
            parsed = _normalize_ai_payload(raw, seccion, idioma)
            return {"seccion": seccion, **parsed, "origen": "gemini", "en_cache": False}
        except Exception as exc:
            logger.warning("Report AI analysis via Gemini failed (%s)", type(exc).__name__)

    fallback = _build_rule_based_analysis(resumen, seccion, idioma)
    return {"seccion": seccion, **fallback, "origen": "reglas", "en_cache": False}
