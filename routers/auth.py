import secrets
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, Response, Security
from sqlalchemy.orm import Session

from core.settings import settings
from dependencies import CurrentUser, get_current_user, get_db
from models.password_reset import PasswordResetToken
from models.refresh_token import RefreshToken
from models.usuario import Usuario
from schemas.auth import (
    ForgotPasswordRequest,
    LoginRequest,
    LogoutRequest,
    RefreshRequest,
    ResetPasswordRequest,
    SessionOut,
    TokenResponse,
)
from security_tokens import (
    create_access_token,
    create_refresh_token,
    get_password_hash,
    hash_token,
    verify_password,
)
from services.email_service import send_password_reset_email

router = APIRouter(prefix="/auth", tags=["Auth"])

REFRESH_COOKIE_NAME = "pocket_refresh_token"
GENERIC_FORGOT_MESSAGE = (
    "Si el correo está registrado, recibirás un enlace para restablecer tu contraseña."
)


def _set_refresh_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        key=REFRESH_COOKIE_NAME,
        value=token,
        httponly=True,
        secure=settings.cookie_secure,
        samesite=settings.cookie_samesite,  # type: ignore[arg-type]
        max_age=settings.refresh_token_expire_days * 86400,
        path="/",
    )


def _clear_refresh_cookie(response: Response) -> None:
    response.delete_cookie(
        key=REFRESH_COOKIE_NAME,
        path="/",
        httponly=True,
        samesite=settings.cookie_samesite,  # type: ignore[arg-type]
    )


def _extract_refresh_token(request: Request, body_token: str | None) -> str | None:
    cookie_token = request.cookies.get(REFRESH_COOKIE_NAME)
    return body_token or cookie_token


def _client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


@router.post("/login", response_model=TokenResponse)
def login(
    data: LoginRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
):
    user = db.query(Usuario).filter(Usuario.correo == data.correo).first()

    if not user or not verify_password(data.password, str(user.password)):
        raise HTTPException(status_code=401, detail="Credenciales inválidas")

    access = create_access_token(str(user.id), str(user.rol))
    refresh, exp = create_refresh_token(str(user.id))

    db.add(
        RefreshToken(
            usuario_id=user.id,
            token=refresh,
            expira=exp,
            user_agent=request.headers.get("user-agent"),
            ip_address=_client_ip(request),
            last_used_at=datetime.now(timezone.utc),
        )
    )
    db.commit()

    _set_refresh_cookie(response, refresh)
    return {"access_token": access, "refresh_token": refresh, "token_type": "bearer"}


@router.post("/refresh", response_model=TokenResponse)
def refresh_token(
    request: Request,
    response: Response,
    data: RefreshRequest | None = None,
    db: Session = Depends(get_db),
):
    raw_token = _extract_refresh_token(request, data.refresh_token if data else None)
    if not raw_token:
        raise HTTPException(status_code=401, detail="Refresh token inválido")

    db_token = db.query(RefreshToken).filter(RefreshToken.token == raw_token).first()
    if not db_token:
        raise HTTPException(status_code=401, detail="Refresh token inválido")

    now = datetime.now(timezone.utc)
    if db_token.expira < now:  # type: ignore[operator]
        db.delete(db_token)
        db.commit()
        _clear_refresh_cookie(response)
        raise HTTPException(status_code=401, detail="Refresh token expirado")

    user = db.query(Usuario).filter(Usuario.id == db_token.usuario_id).first()
    if not user:
        raise HTTPException(status_code=401, detail="Usuario no válido")

    user_agent = db_token.user_agent or request.headers.get("user-agent")
    ip_address = _client_ip(request) or db_token.ip_address

    db.delete(db_token)
    new_access = create_access_token(str(user.id), str(user.rol))
    new_refresh, exp = create_refresh_token(str(user.id))

    db.add(
        RefreshToken(
            usuario_id=user.id,
            token=new_refresh,
            expira=exp,
            user_agent=user_agent,
            ip_address=ip_address,
            last_used_at=now,
        )
    )
    db.commit()

    _set_refresh_cookie(response, new_refresh)
    return {
        "access_token": new_access,
        "refresh_token": new_refresh,
        "token_type": "bearer",
    }


@router.post("/logout")
def logout(
    request: Request,
    response: Response,
    data: LogoutRequest | None = None,
    db: Session = Depends(get_db),
):
    raw_token = _extract_refresh_token(request, data.refresh_token if data else None)
    if raw_token:
        token = db.query(RefreshToken).filter(RefreshToken.token == raw_token).first()
        if token:
            db.delete(token)
            db.commit()

    _clear_refresh_cookie(response)
    return {"detail": "Sesión cerrada correctamente"}


@router.get("/sessions", response_model=list[SessionOut])
def list_sessions(
    request: Request,
    user: CurrentUser = Security(get_current_user),
    db: Session = Depends(get_db),
):
    current_cookie = request.cookies.get(REFRESH_COOKIE_NAME)
    now = datetime.now(timezone.utc)
    rows = (
        db.query(RefreshToken)
        .filter(RefreshToken.usuario_id == user.id, RefreshToken.expira >= now)
        .order_by(RefreshToken.last_used_at.desc(), RefreshToken.id.desc())
        .all()
    )
    return [
        SessionOut(
            id=int(row.id),  # type: ignore[arg-type]
            user_agent=row.user_agent,  # type: ignore[arg-type]
            ip_address=row.ip_address,  # type: ignore[arg-type]
            fecha_creacion=row.fecha_creacion,  # type: ignore[arg-type]
            last_used_at=row.last_used_at,  # type: ignore[arg-type]
            current=bool(current_cookie and row.token == current_cookie),
        )
        for row in rows
    ]


@router.post("/logout-all")
def logout_all_sessions(
    response: Response,
    user: CurrentUser = Security(get_current_user),
    db: Session = Depends(get_db),
):
    db.query(RefreshToken).filter(RefreshToken.usuario_id == user.id).delete()
    db.commit()
    _clear_refresh_cookie(response)
    return {"detail": "Todas las sesiones fueron cerradas correctamente"}


@router.post("/forgot-password")
def forgot_password(data: ForgotPasswordRequest, db: Session = Depends(get_db)):
    user = db.query(Usuario).filter(Usuario.correo == data.correo).first()
    if user:
        raw_token = secrets.token_urlsafe(32)
        expires_at = datetime.now(timezone.utc) + timedelta(
            minutes=settings.password_reset_expire_minutes
        )
        db.add(
            PasswordResetToken(
                usuario_id=user.id,
                token_hash=hash_token(raw_token),
                expires_at=expires_at,
            )
        )
        db.commit()

        base_url = settings.frontend_url.rstrip("/")
        reset_url = f"{base_url}/reset-password?token={raw_token}"
        send_password_reset_email(str(user.correo), reset_url)

    return {"detail": GENERIC_FORGOT_MESSAGE}


@router.post("/reset-password")
def reset_password(
    data: ResetPasswordRequest,
    response: Response,
    db: Session = Depends(get_db),
):
    token_hash = hash_token(data.token)
    reset_row = (
        db.query(PasswordResetToken)
        .filter(PasswordResetToken.token_hash == token_hash)
        .first()
    )
    now = datetime.now(timezone.utc)

    if (
        not reset_row
        or reset_row.used_at is not None
        or reset_row.expires_at < now  # type: ignore[operator]
    ):
        raise HTTPException(
            status_code=400,
            detail="El enlace de recuperación es inválido o ha expirado",
        )

    user = db.query(Usuario).filter(Usuario.id == reset_row.usuario_id).first()
    if not user:
        raise HTTPException(status_code=400, detail="Usuario no válido")

    user.password = get_password_hash(data.new_password)  # type: ignore[assignment]
    reset_row.used_at = now  # type: ignore[assignment]
    db.query(RefreshToken).filter(RefreshToken.usuario_id == user.id).delete()
    db.commit()

    _clear_refresh_cookie(response)
    return {"detail": "Contraseña restablecida correctamente"}
