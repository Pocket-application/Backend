import calendar
from collections import defaultdict
from datetime import date, timedelta

from sqlalchemy.orm import Session

from core.timezone import format_hora, get_user_timezone, today_local
from models.categoria import Categoria
from models.cuenta import Cuenta
from models.flujo import Flujo
from services.calendario_service import obtener_proximos_pagos


def _month_bounds(year: int, month: int) -> tuple[date, date]:
    last_day = calendar.monthrange(year, month)[1]
    return date(year, month, 1), date(year, month, last_day)


def _shift_month(year: int, month: int, delta: int) -> tuple[int, int]:
    total = year * 12 + (month - 1) + delta
    return total // 12, (total % 12) + 1


def _tasa_ahorro(ingresos: float, balance_neto: float) -> float | None:
    if ingresos <= 0:
        return None
    return round((balance_neto / ingresos) * 100, 1)


def _variation_pct(actual: float, previous: float) -> float | None:
    if previous == 0:
        return None
    return round(((actual - previous) / abs(previous)) * 100, 1)


def _category_breakdown(
    flujos: list[Flujo],
    categorias_map: dict[int, Categoria],
    tipo_objetivo: str = "Egreso",
    limit: int | None = None,
) -> list[dict]:
    totals: dict[int, float] = defaultdict(float)
    total_obj = 0.0
    for f in flujos:
        if f.tipo_movimiento == tipo_objetivo:
            val = float(f.monto)
            totals[int(f.categoria_id)] += val  # type: ignore[arg-type]
            total_obj += val

    sorted_totals = sorted(totals.items(), key=lambda x: x[1], reverse=True)
    items: list[dict] = []
    if limit is not None and len(sorted_totals) > limit:
        head = sorted_totals[:limit]
        tail_sum = sum(m for _, m in sorted_totals[limit:])
        for cid, monto in head:
            cat = categorias_map.get(cid)
            pct = round((monto / total_obj) * 100, 1) if total_obj > 0 else 0.0
            items.append(
                {
                    "categoria_id": cid,
                    "categoria": str(cat.nombre) if cat else "—",
                    "color": str(cat.color) if cat else "#64748B",
                    "monto": round(monto, 2),
                    "porcentaje": pct,
                }
            )
        if tail_sum > 0:
            items.append(
                {
                    "categoria_id": 0,
                    "categoria": "Otros",
                    "color": "#64748B",
                    "monto": round(tail_sum, 2),
                    "porcentaje": round((tail_sum / total_obj) * 100, 1) if total_obj > 0 else 0.0,
                }
            )
        return items

    for cid, monto in sorted_totals:
        cat = categorias_map.get(cid)
        pct = round((monto / total_obj) * 100, 1) if total_obj > 0 else 0.0
        items.append(
            {
                "categoria_id": cid,
                "categoria": str(cat.nombre) if cat else "—",
                "color": str(cat.color) if cat else "#64748B",
                "monto": round(monto, 2),
                "porcentaje": pct,
            }
        )
    return items


def obtener_dashboard(
    db: Session,
    usuario_id: str,
    range_key: str,
    year: int,
    month: int,
) -> dict:
    month_start, month_end = _month_bounds(year, month)
    today = today_local(get_user_timezone(db, usuario_id))

    if range_key == "7D":
        range_end = today if (year, month) == (today.year, today.month) else month_end
        range_start = range_end - timedelta(days=6)
        group_by_month = False
    elif range_key == "6M":
        sy, sm = _shift_month(year, month, -5)
        range_start = date(sy, sm, 1)
        range_end = month_end
        group_by_month = True
    elif range_key == "1A":
        sy, sm = _shift_month(year, month, -11)
        range_start = date(sy, sm, 1)
        range_end = month_end
        group_by_month = True
    else:
        range_start = month_start
        range_end = month_end
        group_by_month = False

    categorias_map = {
        int(c.id): c  # type: ignore[arg-type]
        for c in db.query(Categoria).filter(Categoria.usuario_id == usuario_id).all()
    }
    cuentas_map = {
        int(c.id): str(c.nombre)  # type: ignore[arg-type]
        for c in db.query(Cuenta).filter(Cuenta.usuario_id == usuario_id).all()
    }

    range_flujos = (
        db.query(Flujo)
        .filter(
            Flujo.usuario_id == usuario_id,
            Flujo.estado == "Confirmado",
            Flujo.transferencia_id.is_(None),
            Flujo.fecha >= range_start,
            Flujo.fecha <= range_end,
        )
        .order_by(Flujo.fecha.desc(), Flujo.hora.desc(), Flujo.id.desc())
        .all()
    )

    ingresos = round(
        sum(float(f.monto) for f in range_flujos if f.tipo_movimiento == "Ingreso"), 2
    )
    egresos = round(
        sum(float(f.monto) for f in range_flujos if f.tipo_movimiento == "Egreso"), 2
    )
    balance_neto = round(ingresos - egresos, 2)

    flujo_caja: list[dict] = []
    if group_by_month:
        buckets: dict[tuple[int, int], list[float]] = {}
        months_count = 6 if range_key == "6M" else 12
        for delta in range(-(months_count - 1), 1):
            by, bm = _shift_month(year, month, delta)
            buckets[(by, bm)] = [0.0, 0.0]
        for f in range_flujos:
            key = (f.fecha.year, f.fecha.month)
            if key in buckets:
                if f.tipo_movimiento == "Ingreso":
                    buckets[key][0] += float(f.monto)
                else:
                    buckets[key][1] += float(f.monto)
        for (by, bm), (ing, egr) in buckets.items():
            flujo_caja.append(
                {
                    "label": f"{by}-{bm:02d}",
                    "ingresos": round(ing, 2),
                    "egresos": round(egr, 2),
                    "neto": round(ing - egr, 2),
                }
            )
    else:
        day_buckets: dict[date, list[float]] = defaultdict(lambda: [0.0, 0.0])
        for f in range_flujos:
            if f.tipo_movimiento == "Ingreso":
                day_buckets[f.fecha][0] += float(f.monto)  # type: ignore[index]
            else:
                day_buckets[f.fecha][1] += float(f.monto)  # type: ignore[index]
        for d in sorted(day_buckets.keys()):
            ing, egr = day_buckets[d]
            flujo_caja.append(
                {
                    "label": d.isoformat(),
                    "ingresos": round(ing, 2),
                    "egresos": round(egr, 2),
                    "neto": round(ing - egr, 2),
                }
            )

    ultimos_movimientos = [
        {
            "id": int(f.id),  # type: ignore[arg-type]
            "fecha": f.fecha.isoformat(),
            "hora": format_hora(f.hora),  # type: ignore[arg-type]
            "descripcion": f.descripcion,
            "categoria_id": int(f.categoria_id),  # type: ignore[arg-type]
            "categoria_nombre": str(categorias_map[int(f.categoria_id)].nombre)  # type: ignore[arg-type]
            if int(f.categoria_id) in categorias_map  # type: ignore[arg-type]
            else "—",
            "cuenta_nombre": cuentas_map.get(int(f.cuenta_id), "—"),  # type: ignore[arg-type]
            "tipo_movimiento": str(f.tipo_movimiento),
            "monto": round(float(f.monto), 2),
        }
        for f in range_flujos[:10]
    ]

    return {
        "range": range_key,
        "fecha_inicio": range_start.isoformat(),
        "fecha_fin": range_end.isoformat(),
        "kpis": {
            "patrimonio_neto": balance_neto,
            "ingresos": ingresos,
            "egresos": egresos,
            "balance_neto": balance_neto,
            "tasa_ahorro": _tasa_ahorro(ingresos, balance_neto),
        },
        "flujo_caja": flujo_caja,
        "desglose_categorias": _category_breakdown(range_flujos, categorias_map),
        "proximos_pagos": obtener_proximos_pagos(db, usuario_id, year, month, limit=5),
        "ultimos_movimientos": ultimos_movimientos,
    }


def obtener_reportes_resumen(
    db: Session,
    usuario_id: str,
    fecha_inicio: date,
    fecha_fin: date,
    tipo_movimiento: str | None = None,
    cuenta_id: int | None = None,
    categoria_id: int | None = None,
) -> dict:
    query = db.query(Flujo).filter(
        Flujo.usuario_id == usuario_id,
        Flujo.estado == "Confirmado",
        Flujo.transferencia_id.is_(None),
        Flujo.fecha >= fecha_inicio,
        Flujo.fecha <= fecha_fin,
    )
    if tipo_movimiento:
        query = query.filter(Flujo.tipo_movimiento == tipo_movimiento)
    if cuenta_id:
        query = query.filter(Flujo.cuenta_id == cuenta_id)
    if categoria_id:
        query = query.filter(Flujo.categoria_id == categoria_id)

    flujos = query.order_by(Flujo.fecha.asc(), Flujo.id.asc()).all()
    categorias_map = {
        int(c.id): c  # type: ignore[arg-type]
        for c in db.query(Categoria).filter(Categoria.usuario_id == usuario_id).all()
    }
    cuentas_map = {
        int(c.id): c  # type: ignore[arg-type]
        for c in db.query(Cuenta).filter(Cuenta.usuario_id == usuario_id).all()
    }

    ingresos = round(sum(float(f.monto) for f in flujos if f.tipo_movimiento == "Ingreso"), 2)
    egresos = round(sum(float(f.monto) for f in flujos if f.tipo_movimiento == "Egreso"), 2)
    balance_neto = round(ingresos - egresos, 2)

    dias_transcurridos = max(1, (fecha_fin - fecha_inicio).days + 1)
    group_daily = dias_transcurridos <= 35

    series_buckets: dict[str, list[float]] = defaultdict(lambda: [0.0, 0.0])
    daily_delta: dict[date, float] = defaultdict(float)
    fv_totals: dict[str, list[float]] = {"Fijo": [0.0, 0], "Variable": [0.0, 0]}
    weekday_buckets: dict[int, list[float]] = {i: [0.0, 0] for i in range(7)}
    account_buckets: dict[int, list[float]] = defaultdict(lambda: [0.0, 0.0])

    tipo_objetivo = "Ingreso" if tipo_movimiento == "Ingreso" else "Egreso"
    for f in flujos:
        skey = f.fecha.isoformat() if group_daily else f"{f.fecha.year}-{f.fecha.month:02d}"
        val = float(f.monto)
        aid = int(f.cuenta_id)  # type: ignore[arg-type]
        if f.tipo_movimiento == "Ingreso":
            series_buckets[skey][0] += val
            daily_delta[f.fecha] += val  # type: ignore[index]
            account_buckets[aid][0] += val
        else:
            series_buckets[skey][1] += val
            daily_delta[f.fecha] -= val  # type: ignore[index]
            account_buckets[aid][1] += val
            te_val = (
                f.tipo_egreso.value
                if hasattr(f.tipo_egreso, "value")
                else str(f.tipo_egreso or "Variable")
            )
            bucket_key = "Fijo" if te_val == "Fijo" else "Variable"
            fv_totals[bucket_key][0] += val
            fv_totals[bucket_key][1] += 1

        if f.tipo_movimiento == tipo_objetivo:
            wd = f.fecha.weekday()
            weekday_buckets[wd][0] += val
            weekday_buckets[wd][1] += 1

    flujo_caja = [
        {
            "label": k,
            "ingresos": round(v[0], 2),
            "egresos": round(v[1], 2),
            "neto": round(v[0] - v[1], 2),
        }
        for k, v in sorted(series_buckets.items())
    ]

    evolucion_patrimonio = []
    acumulado = 0.0
    for d in sorted(daily_delta.keys()):
        acumulado += daily_delta[d]
        evolucion_patrimonio.append({"fecha": d.isoformat(), "patrimonio": round(acumulado, 2)})

    gasto_diario = round(egresos / dias_transcurridos, 2)
    proyeccion_mensual = round(gasto_diario * 30, 2)

    # Previous equivalent period comparison
    prev_end = fecha_inicio - timedelta(days=1)
    prev_start = prev_end - timedelta(days=dias_transcurridos - 1)
    prev_query = db.query(Flujo).filter(
        Flujo.usuario_id == usuario_id,
        Flujo.estado == "Confirmado",
        Flujo.transferencia_id.is_(None),
        Flujo.fecha >= prev_start,
        Flujo.fecha <= prev_end,
    )
    if tipo_movimiento:
        prev_query = prev_query.filter(Flujo.tipo_movimiento == tipo_movimiento)
    if cuenta_id:
        prev_query = prev_query.filter(Flujo.cuenta_id == cuenta_id)
    if categoria_id:
        prev_query = prev_query.filter(Flujo.categoria_id == categoria_id)
    prev_flujos = prev_query.all()
    prev_ing = round(sum(float(f.monto) for f in prev_flujos if f.tipo_movimiento == "Ingreso"), 2)
    prev_egr = round(sum(float(f.monto) for f in prev_flujos if f.tipo_movimiento == "Egreso"), 2)
    prev_bal = round(prev_ing - prev_egr, 2)

    fijos_vs_variables = [
        {
            "tipo": k,
            "monto": round(fv_totals[k][0], 2),
            "porcentaje": round((fv_totals[k][0] / egresos) * 100, 1) if egresos > 0 else 0.0,
            "cantidad": int(fv_totals[k][1]),
        }
        for k in ("Fijo", "Variable")
    ]

    por_dia_semana = [
        {
            "dia_index": i,
            "monto": round(weekday_buckets[i][0], 2),
            "cantidad": int(weekday_buckets[i][1]),
        }
        for i in range(7)
    ]

    por_cuenta = []
    for aid, (ing_a, egr_a) in sorted(
        account_buckets.items(), key=lambda item: item[1][0] + item[1][1], reverse=True
    ):
        acc = cuentas_map.get(aid)
        por_cuenta.append(
            {
                "cuenta_id": aid,
                "cuenta": str(acc.nombre) if acc else "—",
                "color": str(acc.color) if acc else "#64748B",
                "ingresos": round(ing_a, 2),
                "egresos": round(egr_a, 2),
                "neto": round(ing_a - egr_a, 2),
            }
        )

    top_candidates = [f for f in flujos if f.tipo_movimiento == tipo_objetivo]
    top_candidates.sort(key=lambda f: float(f.monto), reverse=True)
    top_gastos = []
    for f in top_candidates[:5]:
        cat = categorias_map.get(int(f.categoria_id)) if f.categoria_id is not None else None  # type: ignore[arg-type]
        acc = cuentas_map.get(int(f.cuenta_id))  # type: ignore[arg-type]
        top_gastos.append(
            {
                "id": int(f.id),  # type: ignore[arg-type]
                "fecha": f.fecha.isoformat(),
                "descripcion": str(f.descripcion or (cat.nombre if cat else "—")),
                "categoria": str(cat.nombre) if cat else "—",
                "color": str(cat.color) if cat else "#64748B",
                "cuenta": str(acc.nombre) if acc else "—",
                "monto": round(float(f.monto), 2),
            }
        )

    return {
        "ingresos": ingresos,
        "egresos": egresos,
        "balance_neto": balance_neto,
        "tasa_ahorro": _tasa_ahorro(ingresos, balance_neto),
        "flujo_caja": flujo_caja,
        "evolucion_patrimonio": evolucion_patrimonio,
        "por_categoria": _category_breakdown(
            flujos,
            categorias_map,
            tipo_objetivo=tipo_objetivo,
            limit=10,
        ),
        "ritmo_gasto": {
            "gasto_diario_promedio": gasto_diario,
            "proyeccion_mensual": proyeccion_mensual,
            "dias_transcurridos": dias_transcurridos,
        },
        "comparativa_anterior": {
            "ingresos_anterior": prev_ing,
            "egresos_anterior": prev_egr,
            "balance_anterior": prev_bal,
            "variacion_ingresos_pct": _variation_pct(ingresos, prev_ing),
            "variacion_egresos_pct": _variation_pct(egresos, prev_egr),
            "variacion_balance_pct": _variation_pct(balance_neto, prev_bal),
        },
        "fijos_vs_variables": fijos_vs_variables,
        "por_dia_semana": por_dia_semana,
        "por_cuenta": por_cuenta,
        "top_gastos": top_gastos,
    }


def obtener_movimientos_export(
    db: Session,
    usuario_id: str,
    fecha_inicio: date | None = None,
    fecha_fin: date | None = None,
) -> list[dict]:
    query = db.query(Flujo).filter(
        Flujo.usuario_id == usuario_id,
        Flujo.transferencia_id.is_(None),
    )
    if fecha_inicio:
        query = query.filter(Flujo.fecha >= fecha_inicio)
    if fecha_fin:
        query = query.filter(Flujo.fecha <= fecha_fin)

    flujos = query.order_by(Flujo.fecha.desc(), Flujo.hora.desc(), Flujo.id.desc()).all()
    cats = {
        int(c.id): str(c.nombre)  # type: ignore[arg-type]
        for c in db.query(Categoria).filter(Categoria.usuario_id == usuario_id).all()
    }
    accs = {
        int(c.id): str(c.nombre)  # type: ignore[arg-type]
        for c in db.query(Cuenta).filter(Cuenta.usuario_id == usuario_id).all()
    }

    return [
        {
            "id": int(f.id),  # type: ignore[arg-type]
            "fecha": f.fecha.isoformat(),
            "hora": format_hora(f.hora),  # type: ignore[arg-type]
            "descripcion": f.descripcion or "",
            "tipo_movimiento": str(f.tipo_movimiento),
            "categoria": cats.get(int(f.categoria_id), ""),  # type: ignore[arg-type]
            "cuenta": accs.get(int(f.cuenta_id), ""),  # type: ignore[arg-type]
            "estado": str(f.estado),
            "monto": round(float(f.monto), 2),
        }
        for f in flujos
    ]
