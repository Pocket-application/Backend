import smtplib
from email.message import EmailMessage

from core.settings import settings

_outbox: list[dict[str, str]] = []


def get_outbox() -> list[dict[str, str]]:
    return list(_outbox)


def clear_outbox() -> None:
    _outbox.clear()


def send_password_reset_email(to_email: str, reset_url: str) -> None:
    if settings.smtp_host:
        msg = EmailMessage()
        msg["Subject"] = "Pocket — Restablecer contraseña / Reset password"
        msg["From"] = settings.smtp_from
        msg["To"] = to_email
        msg.set_content(
            f"Usa este enlace para restablecer tu contraseña:\n{reset_url}\n\n"
            f"Use this link to reset your password:\n{reset_url}\n"
        )
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=10) as server:
            server.starttls()
            if settings.smtp_user and settings.smtp_password:
                server.login(settings.smtp_user, settings.smtp_password)
            server.send_message(msg)
        return

    _outbox.append({"to": to_email, "reset_url": reset_url})
