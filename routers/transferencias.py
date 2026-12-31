from datetime import datetime, timezone
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Security, status
from sqlalchemy.orm import Session

from core.cache import cache_delete_pattern
from core.timezone import get_user_timezone, to_local_date, to_local_time
from dependencies import CurrentUser, get_current_user, get_db
from models.categoria import Categoria, TipoMovimientoEnum
from models.cuenta import Cuenta
from models.flujo import Flujo
from models.transferencia import Transferencia
from schemas.transferencia import (
    TransferenciaCreate,
    TransferenciaOut,
    TransferenciaUpdate,
)
from services.cuentas_service import calcular_saldos_por_cuenta

router = APIRouter(prefix="/transferencias", tags=["Transferencias"])

TRANSFER_CATEGORY_NAME = "Transferencias entre cuentas"
FEE_CATEGORY_NAME = "Comisiones bancarias"


def _get_or_create_category(
    db: Session, usuario_id: str, nombre: str, tipo: str
) -> Categoria:
    cat = (
        db.query(Categoria)
        .filter(
            Categoria.usuario_id == usuario_id,
            Categoria.nombre == nombre,
            Categoria.tipo_movimiento == tipo,
        )
        .first()
    )
    if cat is None:
        cat = Categoria(
            usuario_id=usuario_id,
            nombre=nombre,
            tipo_movimiento=TipoMovimientoEnum(tipo),
        )
        db.add(cat)
        db.flush()
    return cat


@router.post("/", response_model=TransferenciaOut)
async def crear_transferencia(
    data: TransferenciaCreate,
    user: CurrentUser = Security(get_current_user),
    db: Session = Depends(get_db),
):
    if data.cuenta_origen_id == data.cuenta_destino_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="La cuenta origen y destino no pueden ser la misma",
        )

    ordered_ids = sorted([data.cuenta_origen_id, data.cuenta_destino_id])
    locked_accounts = (
        db.query(Cuenta)
        .filter(Cuenta.usuario_id == user.id, Cuenta.id.in_(ordered_ids))
        .order_by(Cuenta.id.asc())
        .with_for_update()
        .all()
    )
    accounts_map = {int(c.id): c for c in locked_accounts}  # type: ignore[arg-type]

    origen = accounts_map.get(data.cuenta_origen_id)
    destino = accounts_map.get(data.cuenta_destino_id)
    if not origen or not destino:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Cuenta origen o destino no encontrada",
        )

    comision = Decimal(str(data.comision or 0))
    total_salida = Decimal(str(data.monto)) + comision

    if origen.tipo not in ("tarjeta_credito", "prestamo"):
        saldos_map = calcular_saldos_por_cuenta(db, user.id)
        saldo_origen = Decimal(str(saldos_map.get(data.cuenta_origen_id, 0.0)))
        if saldo_origen < total_salida:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Saldo insuficiente en la cuenta origen",
            )

    try:
        cat_egreso = _get_or_create_category(db, user.id, TRANSFER_CATEGORY_NAME, "Egreso")
        cat_ingreso = _get_or_create_category(db, user.id, TRANSFER_CATEGORY_NAME, "Ingreso")

        user_tz = get_user_timezone(db, user.id)
        created_at = data.created_at or datetime.now(timezone.utc)
        fecha_movimiento = to_local_date(created_at, user_tz)
        hora_movimiento = to_local_time(created_at, user_tz)

        transferencia = Transferencia(
            usuario_id=user.id,
            cuenta_origen_id=data.cuenta_origen_id,
            cuenta_destino_id=data.cuenta_destino_id,
            monto=data.monto,
            comision=comision,
            descripcion=data.descripcion,
            estado="Confirmado",
            created_at=created_at,
        )
        db.add(transferencia)
        db.flush()

        flujos_to_add = [
            Flujo(
                usuario_id=user.id,
                fecha=fecha_movimiento,
                hora=hora_movimiento,
                descripcion=data.descripcion,
                categoria_id=cat_egreso.id,
                cuenta_id=data.cuenta_origen_id,
                tipo_movimiento="Egreso",
                tipo_egreso="Variable",
                estado="Confirmado",
                monto=data.monto,
                transferencia_id=transferencia.id,
            ),
            Flujo(
                usuario_id=user.id,
                fecha=fecha_movimiento,
                hora=hora_movimiento,
                descripcion=data.descripcion,
                categoria_id=cat_ingreso.id,
                cuenta_id=data.cuenta_destino_id,
                tipo_movimiento="Ingreso",
                estado="Confirmado",
                monto=data.monto,
                transferencia_id=transferencia.id,
            ),
        ]

        if comision > 0:
            cat_fee = _get_or_create_category(db, user.id, FEE_CATEGORY_NAME, "Egreso")
            flujos_to_add.append(
                Flujo(
                    usuario_id=user.id,
                    fecha=fecha_movimiento,
                    hora=hora_movimiento,
                    descripcion=f"Comisión: {data.descripcion or 'Transferencia'}",
                    categoria_id=cat_fee.id,
                    cuenta_id=data.cuenta_origen_id,
                    tipo_movimiento="Egreso",
                    tipo_egreso="Variable",
                    estado="Confirmado",
                    monto=comision,
                    transferencia_id=transferencia.id,
                )
            )

        db.add_all(flujos_to_add)
        db.commit()
        db.refresh(transferencia)
    except HTTPException:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Error al crear la transferencia",
        )

    await cache_delete_pattern(f"transferencias:*:{user.id}*")
    await cache_delete_pattern(f"flujo:list:{user.id}")
    await cache_delete_pattern(f"saldos:*:{user.id}*")
    return transferencia


@router.get("/", response_model=list[TransferenciaOut])
async def listar_transferencias(
    user: CurrentUser = Security(get_current_user),
    db: Session = Depends(get_db),
):
    return (
        db.query(Transferencia)
        .filter(Transferencia.usuario_id == user.id)
        .order_by(Transferencia.created_at.desc(), Transferencia.id.desc())
        .all()
    )


@router.get("/{transferencia_id}", response_model=TransferenciaOut)
async def obtener_transferencia(
    transferencia_id: int,
    user: CurrentUser = Security(get_current_user),
    db: Session = Depends(get_db),
):
    transferencia = (
        db.query(Transferencia)
        .filter(Transferencia.id == transferencia_id, Transferencia.usuario_id == user.id)
        .first()
    )
    if not transferencia:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Transferencia no encontrada",
        )
    return transferencia


@router.put("/{transferencia_id}", response_model=TransferenciaOut)
async def actualizar_transferencia(
    transferencia_id: int,
    data: TransferenciaUpdate,
    user: CurrentUser = Security(get_current_user),
    db: Session = Depends(get_db),
):
    transferencia = (
        db.query(Transferencia)
        .filter(Transferencia.id == transferencia_id, Transferencia.usuario_id == user.id)
        .first()
    )
    if not transferencia:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Transferencia no encontrada",
        )

    cuenta_origen = data.cuenta_origen_id or int(transferencia.cuenta_origen_id)  # type: ignore[arg-type]
    cuenta_destino = data.cuenta_destino_id or int(transferencia.cuenta_destino_id)  # type: ignore[arg-type]
    if cuenta_origen == cuenta_destino:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="La cuenta origen y destino no pueden ser la misma",
        )

    for campo, valor in data.model_dump(exclude_unset=True).items():
        setattr(transferencia, campo, valor)

    flujos = (
        db.query(Flujo)
        .filter(Flujo.transferencia_id == transferencia.id, Flujo.usuario_id == user.id)
        .all()
    )
    for flujo in flujos:
        if flujo.tipo_movimiento == "Egreso" and str(flujo.descripcion or "").startswith("Comisión:"):
            flujo.cuenta_id = cuenta_origen  # type: ignore[assignment]
            flujo.monto = transferencia.comision
        else:
            flujo.cuenta_id = cuenta_origen if flujo.tipo_movimiento == "Egreso" else cuenta_destino  # type: ignore[assignment]
            flujo.monto = transferencia.monto
            flujo.descripcion = transferencia.descripcion

    db.commit()
    db.refresh(transferencia)

    await cache_delete_pattern(f"transferencias:*:{user.id}*")
    await cache_delete_pattern(f"flujo:list:{user.id}")
    await cache_delete_pattern(f"saldos:*:{user.id}*")
    return transferencia


@router.delete("/{transferencia_id}", status_code=status.HTTP_204_NO_CONTENT)
async def eliminar_transferencia(
    transferencia_id: int,
    user: CurrentUser = Security(get_current_user),
    db: Session = Depends(get_db),
):
    transferencia = (
        db.query(Transferencia)
        .filter(Transferencia.id == transferencia_id, Transferencia.usuario_id == user.id)
        .first()
    )
    if not transferencia:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Transferencia no encontrada",
        )

    db.query(Flujo).filter(
        Flujo.transferencia_id == transferencia.id, Flujo.usuario_id == user.id
    ).delete(synchronize_session=False)
    db.delete(transferencia)
    db.commit()

    await cache_delete_pattern(f"transferencias:*:{user.id}*")
    await cache_delete_pattern(f"flujo:list:{user.id}")
    await cache_delete_pattern(f"saldos:*:{user.id}*")
