from fastapi import APIRouter, Depends, HTTPException, Security
from sqlalchemy.orm import Session

from core.timezone import format_hora
from dependencies import CurrentUser, get_current_user, get_db
from models.categoria import Categoria
from models.compromiso import Compromiso
from models.cuenta import Cuenta
from models.flujo import Flujo
from models.preferencia import UsuarioPreferencia
from models.transferencia import Transferencia
from models.usuario import Usuario
from schemas.usuario import (
    PreferenciasOut,
    PreferenciasUpdate,
    UsuarioCreate,
    UsuarioOut,
    UsuarioUpdateCorreo,
    UsuarioUpdateNombre,
    UsuarioUpdatePassword,
    UsuarioUpdateTelefono,
)
from security_tokens import get_password_hash, verify_password
from services.categorias import crear_categorias_default
from utils.id_generator import generate_unique_user_id

router = APIRouter(prefix="/usuarios", tags=["Usuarios"])


@router.post("/", response_model=UsuarioOut)
def registrar_usuario(data: UsuarioCreate, db: Session = Depends(get_db)):
    if db.query(Usuario).filter(Usuario.correo == data.correo).first():
        raise HTTPException(status_code=400, detail="Correo ya registrado")

    user_id = generate_unique_user_id(db)
    user = Usuario(
        id=user_id,
        nombre=data.nombre,
        apellido=data.apellido,
        correo=data.correo,
        password=get_password_hash(data.password),
        telefono=data.telefono,
        rol="user",
    )

    try:
        db.add(user)
        db.flush()
        crear_categorias_default(user.id, db)
        db.commit()
        db.refresh(user)
    except Exception:
        db.rollback()
        raise HTTPException(status_code=500, detail="Error al registrar el usuario")

    return user


@router.put("/nombre", response_model=UsuarioOut)
def actualizar_nombre(
    data: UsuarioUpdateNombre,
    user: CurrentUser = Security(get_current_user),
    db: Session = Depends(get_db),
):
    usuario = db.get(Usuario, user.id)
    if not usuario:
        raise HTTPException(status_code=404, detail="Usuario no encontrado")
    usuario.nombre = data.nombre  # type: ignore[assignment]
    usuario.apellido = data.apellido  # type: ignore[assignment]
    db.commit()
    db.refresh(usuario)
    return usuario


@router.put("/correo", response_model=UsuarioOut)
def actualizar_correo(
    data: UsuarioUpdateCorreo,
    user: CurrentUser = Security(get_current_user),
    db: Session = Depends(get_db),
):
    if (
        db.query(Usuario)
        .filter(Usuario.correo == data.correo, Usuario.id != user.id)
        .first()
    ):
        raise HTTPException(status_code=400, detail="Correo ya registrado")

    usuario = db.get(Usuario, user.id)
    if not usuario:
        raise HTTPException(status_code=404, detail="Usuario no encontrado")
    usuario.correo = data.correo  # type: ignore[assignment]
    usuario.verificado = False  # type: ignore[assignment]
    db.commit()
    db.refresh(usuario)
    return usuario


@router.put("/telefono", response_model=UsuarioOut)
def actualizar_telefono(
    data: UsuarioUpdateTelefono,
    user: CurrentUser = Security(get_current_user),
    db: Session = Depends(get_db),
):
    usuario = db.get(Usuario, user.id)
    if not usuario:
        raise HTTPException(status_code=404, detail="Usuario no encontrado")
    usuario.telefono = data.telefono  # type: ignore[assignment]
    db.commit()
    db.refresh(usuario)
    return usuario


@router.put("/password")
def actualizar_password(
    data: UsuarioUpdatePassword,
    user: CurrentUser = Security(get_current_user),
    db: Session = Depends(get_db),
):
    usuario = db.get(Usuario, user.id)
    if not usuario:
        raise HTTPException(status_code=404, detail="Usuario no encontrado")

    if not verify_password(data.password_actual, str(usuario.password)):
        raise HTTPException(status_code=400, detail="password actual incorrecta")

    usuario.password = get_password_hash(data.password_nueva)  # type: ignore[assignment]
    db.commit()
    return {"detail": "password actualizada correctamente"}


@router.get("/me", response_model=UsuarioOut)
def get_me(
    user: CurrentUser = Security(get_current_user),
    db: Session = Depends(get_db),
):
    usuario = db.get(Usuario, user.id)
    if not usuario:
        raise HTTPException(status_code=404, detail="Usuario no encontrado")
    return usuario


@router.get("/preferencias", response_model=PreferenciasOut)
def get_preferencias(
    user: CurrentUser = Security(get_current_user),
    db: Session = Depends(get_db),
):
    pref = db.get(UsuarioPreferencia, user.id)
    if not pref:
        return PreferenciasOut(zona_horaria="America/Bogota", zona_horaria_guardada=False)
    return PreferenciasOut(
        moneda=pref.moneda,
        formato_numerico=pref.formato_numerico,
        dia_corte=pref.dia_corte,
        idioma=pref.idioma,
        zona_horaria=pref.zona_horaria or "America/Bogota",
        zona_horaria_guardada=True,
    )


@router.put("/preferencias", response_model=PreferenciasOut)
def update_preferencias(
    data: PreferenciasUpdate,
    user: CurrentUser = Security(get_current_user),
    db: Session = Depends(get_db),
):
    pref = db.get(UsuarioPreferencia, user.id)
    if not pref:
        pref = UsuarioPreferencia(usuario_id=user.id)
        db.add(pref)

    for field, value in data.model_dump(exclude_unset=True).items():
        setattr(pref, field, value)

    db.commit()
    db.refresh(pref)
    return PreferenciasOut(
        moneda=pref.moneda,
        formato_numerico=pref.formato_numerico,
        dia_corte=pref.dia_corte,
        idioma=pref.idioma,
        zona_horaria=pref.zona_horaria or "America/Bogota",
        zona_horaria_guardada=True,
    )


@router.get("/backup")
def get_backup(
    user: CurrentUser = Security(get_current_user),
    db: Session = Depends(get_db),
):
    usuario = db.get(Usuario, user.id)
    if not usuario:
        raise HTTPException(status_code=404, detail="Usuario no encontrado")

    pref = db.get(UsuarioPreferencia, user.id)
    cuentas = db.query(Cuenta).filter(Cuenta.usuario_id == user.id).all()
    categorias = db.query(Categoria).filter(Categoria.usuario_id == user.id).all()
    movimientos = db.query(Flujo).filter(Flujo.usuario_id == user.id).all()
    transferencias = db.query(Transferencia).filter(Transferencia.usuario_id == user.id).all()
    compromisos = db.query(Compromiso).filter(Compromiso.usuario_id == user.id).all()

    return {
        "usuario": {
            "nombre": usuario.nombre,
            "apellido": usuario.apellido,
            "correo": usuario.correo,
            "telefono": usuario.telefono,
        },
        "preferencias": {
            "moneda": pref.moneda if pref else "COP",
            "formato_numerico": pref.formato_numerico if pref else "es-CO",
            "dia_corte": pref.dia_corte if pref else 1,
            "idioma": pref.idioma if pref else "es",
            "zona_horaria": pref.zona_horaria if pref and pref.zona_horaria else "America/Bogota",
        },
        "cuentas": [
            {"id": c.id, "nombre": c.nombre, "tipo": c.tipo, "cupo_credito": float(c.cupo_credito or 0)}
            for c in cuentas
        ],
        "categorias": [
            {
                "id": c.id,
                "nombre": c.nombre,
                "tipo_movimiento": str(
                    c.tipo_movimiento.value if hasattr(c.tipo_movimiento, "value") else c.tipo_movimiento
                ),
                "presupuesto_mensual": float(c.presupuesto_mensual or 0),
            }
            for c in categorias
        ],
        "movimientos": [
            {
                "id": f.id,
                "fecha": f.fecha.isoformat(),
                "hora": format_hora(f.hora),  # type: ignore[arg-type]
                "descripcion": f.descripcion,
                "tipo_movimiento": str(f.tipo_movimiento),
                "estado": str(f.estado),
                "monto": float(f.monto),
                "cuenta_id": f.cuenta_id,
                "categoria_id": f.categoria_id,
                "transferencia_id": f.transferencia_id,
            }
            for f in movimientos
        ],
        "transferencias": [
            {
                "id": t.id,
                "cuenta_origen_id": t.cuenta_origen_id,
                "cuenta_destino_id": t.cuenta_destino_id,
                "monto": float(t.monto),
                "comision": float(t.comision or 0),
                "descripcion": t.descripcion,
                "created_at": t.created_at.isoformat(),
            }
            for t in transferencias
        ],
        "compromisos": [
            {
                "id": c.id,
                "titulo": c.titulo,
                "monto": float(c.monto),
                "tipo_movimiento": str(c.tipo_movimiento),
                "frecuencia": c.frecuencia,
                "fecha_inicio": c.fecha_inicio.isoformat(),
            }
            for c in compromisos
        ],
    }
