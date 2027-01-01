import calendar
from datetime import date, timedelta

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from core.timezone import current_local_time, format_hora, get_user_timezone, today_local
from models.categoria import Categoria
from models.compromiso import Compromiso, CompromisoEjecucion
from models.cuenta import Cuenta
from models.flujo import Flujo
from services.cuentas_service import calcular_saldos_por_cuenta


def generar_fechas_en_mes(comp: Compromiso, year: int, month: int) -> list[date]:
    if not comp.activo:
        return []

    last_day = calendar.monthrange(year, month)[1]
    month_start = date(year, month, 1)
    month_end = date(year, month, last_day)

    start: date = comp.fecha_inicio  # type: ignore[assignment]
    end: date | None = comp.fecha_fin  # type: ignore[assignment]
    if start > month_end:
        return []
    if end is not None and end < month_start:
        return []

    freq = str(comp.frecuencia)
    dates: list[date] = []

    if freq == "unico":
        if month_start <= start <= month_end:
            dates.append(start)
    elif freq == "mensual":
        day = min(start.day, last_day)
        candidate = date(year, month, day)
        if candidate >= start and (end is None or candidate <= end):
            dates.append(candidate)
    elif freq == "anual":
        if start.month == month:
            day = min(start.day, last_day)
            candidate = date(year, month, day)
            if candidate >= start and (end is None or candidate <= end):
                dates.append(candidate)
    elif freq in ("semanal", "quincenal"):
        step = timedelta(days=7 if freq == "semanal" else 14)
        cur = start
        if cur < month_start:
            delta_days = (month_start - cur).days
            jumps = (delta_days // step.days)
            cur = cur + step * jumps
            while cur < month_start:
                cur += step
        while cur <= month_end:
            if end is None or cur <= end:
                dates.append(cur)
            cur += step

    return dates


def _calcular_liquidez_actual(db: Session, usuario_id: str) -> float:
    cuentas = db.query(Cuenta).filter(Cuenta.usuario_id == usuario_id).all()
    saldos = calcular_saldos_por_cuenta(db, usuario_id)
    total = 0.0
    for c in cuentas:
        if c.tipo in ("efectivo", "banco", "ahorro"):
            total += saldos.get(int(c.id), 0.0)  # type: ignore[arg-type]
    return round(total, 2)


def obtener_calendario_mes(db: Session, usuario_id: str, year: int, month: int) -> dict:
    compromisos = (
        db.query(Compromiso)
        .filter(Compromiso.usuario_id == usuario_id, Compromiso.activo.is_(True))
        .all()
    )
    cuentas = {
        int(c.id): str(c.nombre)  # type: ignore[arg-type]
        for c in db.query(Cuenta).filter(Cuenta.usuario_id == usuario_id).all()
    }
    categorias = {
        int(c.id): str(c.nombre)  # type: ignore[arg-type]
        for c in db.query(Categoria).filter(Categoria.usuario_id == usuario_id).all()
    }

    last_day = calendar.monthrange(year, month)[1]
    ejecuciones = (
        db.query(CompromisoEjecucion)
        .filter(
            CompromisoEjecucion.usuario_id == usuario_id,
            CompromisoEjecucion.fecha_programada >= date(year, month, 1),
            CompromisoEjecucion.fecha_programada <= date(year, month, last_day),
        )
        .all()
    )
    exec_map = {
        (int(e.compromiso_id), e.fecha_programada): e for e in ejecuciones  # type: ignore[arg-type]
    }

    today = today_local(get_user_timezone(db, usuario_id))
    ocurrencias: list[dict] = []
    ing_pend = 0.0
    egr_pend = 0.0
    total_pagado = 0.0

    for comp in compromisos:
        for occ_date in generar_fechas_en_mes(comp, year, month):
            cid = int(comp.id)  # type: ignore[arg-type]
            monto = float(comp.monto)
            exec_row = exec_map.get((cid, occ_date))
            if exec_row is not None:
                estado = "Pagado"
                flujo_id = exec_row.flujo_id
                if comp.tipo_movimiento == "Egreso":
                    total_pagado += monto
            else:
                estado = "Vencido" if occ_date < today else "Pendiente"
                flujo_id = None
                if comp.tipo_movimiento == "Ingreso":
                    ing_pend += monto
                else:
                    egr_pend += monto

            ocurrencias.append(
                {
                    "compromiso_id": cid,
                    "titulo": str(comp.titulo),
                    "monto": round(monto, 2),
                    "tipo_movimiento": str(comp.tipo_movimiento),
                    "cuenta_id": int(comp.cuenta_id),  # type: ignore[arg-type]
                    "cuenta_nombre": cuentas.get(int(comp.cuenta_id), ""),  # type: ignore[arg-type]
                    "categoria_id": int(comp.categoria_id),  # type: ignore[arg-type]
                    "categoria_nombre": categorias.get(int(comp.categoria_id), ""),  # type: ignore[arg-type]
                    "frecuencia": str(comp.frecuencia),
                    "fecha_programada": occ_date,
                    "fecha_fin": comp.fecha_fin,
                    "estado": estado,
                    "completado": exec_row is not None,
                    "flujo_id": flujo_id,
                }
            )

    ocurrencias.sort(key=lambda x: (x["fecha_programada"], x["titulo"]))

    # Include direct Flujo movements (confirmed & pending) on their exact date,
    # excluding internal transfers and rows already linked to a commitment execution.
    linked_flujo_ids = {
        int(e.flujo_id) for e in ejecuciones if e.flujo_id is not None  # type: ignore[arg-type]
    }
    flujos_mes = (
        db.query(Flujo)
        .filter(
            Flujo.usuario_id == usuario_id,
            Flujo.transferencia_id.is_(None),
            Flujo.fecha >= date(year, month, 1),
            Flujo.fecha <= date(year, month, last_day),
        )
        .order_by(Flujo.fecha.asc(), Flujo.hora.asc(), Flujo.id.asc())
        .all()
    )
    movimientos: list[dict] = []
    for f in flujos_mes:
        fid = int(f.id)  # type: ignore[arg-type]
        if fid in linked_flujo_ids:
            continue
        monto = float(f.monto)
        estado_val = (
            f.estado.value if hasattr(f.estado, "value") else str(f.estado)
        )
        tipo_val = (
            f.tipo_movimiento.value
            if hasattr(f.tipo_movimiento, "value")
            else str(f.tipo_movimiento)
        )
        is_completed = estado_val == "Confirmado"
        if is_completed:
            if tipo_val == "Egreso":
                total_pagado += monto
        else:
            if tipo_val == "Ingreso":
                ing_pend += monto
            else:
                egr_pend += monto

        cat_id = int(f.categoria_id) if f.categoria_id is not None else 0  # type: ignore[arg-type]
        acc_id = int(f.cuenta_id)  # type: ignore[arg-type]
        cat_nombre = categorias.get(cat_id, "")
        movimientos.append(
            {
                "id": fid,
                "fecha": f.fecha,
                "hora": format_hora(f.hora),  # type: ignore[arg-type]
                "descripcion": str(f.descripcion or cat_nombre or "—"),
                "monto": round(monto, 2),
                "tipo_movimiento": tipo_val,
                "cuenta_id": acc_id,
                "cuenta_nombre": cuentas.get(acc_id, ""),
                "categoria_id": cat_id,
                "categoria_nombre": cat_nombre,
                "estado": "Confirmado" if is_completed else "Pendiente",
                "completado": is_completed,
            }
        )

    liquidez_actual = _calcular_liquidez_actual(db, usuario_id)
    ing_pend = round(ing_pend, 2)
    egr_pend = round(egr_pend, 2)
    total_pagado = round(total_pagado, 2)
    liquidez_proyectada = round(liquidez_actual + ing_pend - egr_pend, 2)

    from services.tarjetas_service import obtener_vencimientos_mes

    vencimientos_tarjetas = obtener_vencimientos_mes(db, usuario_id, year, month)

    return {
        "year": year,
        "month": month,
        "liquidez_actual": liquidez_actual,
        "ingresos_programados_pendientes": ing_pend,
        "egresos_programados_pendientes": egr_pend,
        "total_pagado": total_pagado,
        "liquidez_proyectada": liquidez_proyectada,
        "ocurrencias": ocurrencias,
        "movimientos": movimientos,
        "vencimientos_tarjetas": vencimientos_tarjetas,
    }


def obtener_proximos_pagos(
    db: Session, usuario_id: str, year: int, month: int, limit: int = 5
) -> list[dict]:
    cal = obtener_calendario_mes(db, usuario_id, year, month)
    pendientes = [o for o in cal["ocurrencias"] if o["estado"] != "Pagado"]
    return [
        {
            "compromiso_id": o["compromiso_id"],
            "titulo": o["titulo"],
            "monto": o["monto"],
            "tipo_movimiento": o["tipo_movimiento"],
            "fecha_programada": o["fecha_programada"].isoformat(),
        }
        for o in pendientes[:limit]
    ]


def ejecutar_compromiso(
    db: Session,
    usuario_id: str,
    compromiso_id: int,
    fecha_programada: date,
    monto_override=None,
    cuenta_id_override: int | None = None,
    fecha_pago: date | None = None,
) -> dict:
    comp = (
        db.query(Compromiso)
        .filter(Compromiso.id == compromiso_id, Compromiso.usuario_id == usuario_id)
        .first()
    )
    if not comp:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Compromiso no encontrado"
        )

    user_tz = get_user_timezone(db, usuario_id)
    hoy = today_local(user_tz)
    effective_fecha = fecha_pago or fecha_programada
    if effective_fecha > hoy:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No se pueden aprobar movimientos con fecha futura",
        )

    existing = (
        db.query(CompromisoEjecucion)
        .filter(
            CompromisoEjecucion.compromiso_id == comp.id,
            CompromisoEjecucion.fecha_programada == fecha_programada,
        )
        .first()
    )
    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Este pago programado ya fue registrado",
        )

    cuenta_id = cuenta_id_override or int(comp.cuenta_id)  # type: ignore[arg-type]
    cuenta = (
        db.query(Cuenta)
        .filter(Cuenta.id == cuenta_id, Cuenta.usuario_id == usuario_id)
        .first()
    )
    if not cuenta:
        raise HTTPException(status_code=404, detail="Cuenta no encontrada")

    monto = monto_override if monto_override is not None else comp.monto
    tipo_mov = str(comp.tipo_movimiento)

    flujo = Flujo(
        usuario_id=usuario_id,
        fecha=effective_fecha,
        hora=current_local_time(user_tz),
        descripcion=str(comp.titulo),
        categoria_id=comp.categoria_id,
        cuenta_id=cuenta_id,
        tipo_movimiento=tipo_mov,
        tipo_egreso="Fijo" if tipo_mov == "Egreso" else None,
        estado="Confirmado",
        monto=monto,
    )
    db.add(flujo)
    db.flush()

    ejecucion = CompromisoEjecucion(
        compromiso_id=comp.id,
        usuario_id=usuario_id,
        fecha_programada=fecha_programada,
        flujo_id=flujo.id,
    )
    db.add(ejecucion)
    db.commit()
    db.refresh(ejecucion)

    return {
        "id": int(ejecucion.id),  # type: ignore[arg-type]
        "compromiso_id": int(comp.id),  # type: ignore[arg-type]
        "fecha_programada": ejecucion.fecha_programada,
        "flujo_id": int(flujo.id),  # type: ignore[arg-type]
        "estado": "Pagado",
    }


def revertir_ejecucion_compromiso(
    db: Session,
    usuario_id: str,
    compromiso_id: int,
    fecha_programada: date,
) -> dict:
    comp = (
        db.query(Compromiso)
        .filter(Compromiso.id == compromiso_id, Compromiso.usuario_id == usuario_id)
        .first()
    )
    if not comp:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Compromiso no encontrado"
        )

    ejecucion = (
        db.query(CompromisoEjecucion)
        .filter(
            CompromisoEjecucion.compromiso_id == comp.id,
            CompromisoEjecucion.usuario_id == usuario_id,
            CompromisoEjecucion.fecha_programada == fecha_programada,
        )
        .first()
    )
    if not ejecucion:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No se encontró una ejecución para esa fecha",
        )

    flujo_id = ejecucion.flujo_id
    db.delete(ejecucion)
    if flujo_id is not None:
        flujo = (
            db.query(Flujo)
            .filter(Flujo.id == flujo_id, Flujo.usuario_id == usuario_id)
            .first()
        )
        if flujo is not None:
            db.delete(flujo)

    db.commit()

    return {
        "compromiso_id": int(comp.id),  # type: ignore[arg-type]
        "fecha_programada": fecha_programada,
        "completado": False,
        "estado": "Vencido" if fecha_programada < today_local() else "Pendiente",
    }
