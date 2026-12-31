import csv
import io
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, Query, Security
from fastapi.responses import Response
from sqlalchemy.orm import Session

from core.timezone import today_local
from dependencies import CurrentUser, get_current_user, get_db
from schemas.reportes import DashboardOut, ReportesResumenOut
from services.reportes_service import (
    obtener_dashboard,
    obtener_movimientos_export,
    obtener_reportes_resumen,
)

router = APIRouter(prefix="/reportes", tags=["Reportes"])


@router.get("/dashboard", response_model=DashboardOut)
def dashboard_endpoint(
    range_key: Literal["7D", "1M", "6M", "1A"] = Query(default="1M", alias="range"),
    year: int = Query(default_factory=lambda: today_local().year, ge=2000, le=2100),
    month: int = Query(default_factory=lambda: today_local().month, ge=1, le=12),
    user: CurrentUser = Security(get_current_user),
    db: Session = Depends(get_db),
):
    return obtener_dashboard(db, user.id, range_key, year, month)


@router.get("/resumen", response_model=ReportesResumenOut)
def resumen_endpoint(
    fecha_inicio: date = Query(...),
    fecha_fin: date = Query(...),
    tipo_movimiento: str | None = Query(default=None),
    cuenta_id: int | None = Query(default=None),
    categoria_id: int | None = Query(default=None),
    user: CurrentUser = Security(get_current_user),
    db: Session = Depends(get_db),
):
    return obtener_reportes_resumen(
        db,
        user.id,
        fecha_inicio,
        fecha_fin,
        tipo_movimiento=tipo_movimiento,
        cuenta_id=cuenta_id,
        categoria_id=categoria_id,
    )


@router.get("/export")
def export_endpoint(
    format: Literal["csv", "json"] = Query(default="csv"),
    fecha_inicio: date | None = Query(default=None),
    fecha_fin: date | None = Query(default=None),
    user: CurrentUser = Security(get_current_user),
    db: Session = Depends(get_db),
):
    rows = obtener_movimientos_export(db, user.id, fecha_inicio, fecha_fin)
    if format == "json":
        return {"movimientos": rows}

    buf = io.StringIO()
    fieldnames = [
        "id",
        "fecha",
        "hora",
        "descripcion",
        "tipo_movimiento",
        "categoria",
        "cuenta",
        "estado",
        "monto",
    ]
    writer = csv.DictWriter(buf, fieldnames=fieldnames)
    writer.writeheader()
    writer.writerows(rows)

    return Response(
        content=buf.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="pocket-report.csv"'},
    )
