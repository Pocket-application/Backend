from datetime import date, datetime, time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy.orm import Session

from core.settings import settings


def is_valid_timezone(tz_name: str | None) -> bool:
    if not tz_name or not str(tz_name).strip():
        return False
    try:
        ZoneInfo(str(tz_name).strip())
        return True
    except (ZoneInfoNotFoundError, KeyError, ValueError):
        return False


def get_app_tz(tz_name: str | None = None) -> ZoneInfo:
    if tz_name:
        try:
            return ZoneInfo(str(tz_name).strip())
        except (ZoneInfoNotFoundError, KeyError, ValueError):
            pass
    return ZoneInfo(settings.app_timezone)


def get_user_timezone(db: Session, usuario_id: str) -> str:
    from models.preferencia import UsuarioPreferencia

    pref = db.get(UsuarioPreferencia, usuario_id)
    if pref and pref.zona_horaria and is_valid_timezone(str(pref.zona_horaria)):
        return str(pref.zona_horaria)
    return settings.app_timezone


def now_local(tz_name: str | None = None) -> datetime:
    return datetime.now(get_app_tz(tz_name))


def today_local(tz_name: str | None = None) -> date:
    return now_local(tz_name).date()


def current_local_time(tz_name: str | None = None) -> time:
    return now_local(tz_name).time().replace(second=0, microsecond=0)


def to_local_date(value: datetime | date | None, tz_name: str | None = None) -> date:
    if value is None:
        return today_local(tz_name)
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            return value.astimezone(get_app_tz(tz_name)).date()
        return value.date()
    return value


def to_local_time(
    value: datetime | time | str | None, tz_name: str | None = None
) -> time:
    if value is None:
        return current_local_time(tz_name)
    if isinstance(value, datetime):
        local_dt = value.astimezone(get_app_tz(tz_name)) if value.tzinfo is not None else value
        return local_dt.time().replace(second=0, microsecond=0)
    if isinstance(value, time):
        return time(value.hour, value.minute)
    raw = str(value).strip()
    parts = raw.split(":")
    if len(parts) >= 2:
        return time(int(parts[0]), int(parts[1]))
    return current_local_time(tz_name)


def format_hora(value: time | str | None) -> str:
    if value is None:
        return "12:00"
    if isinstance(value, time):
        return value.strftime("%H:%M")
    raw = str(value).strip()
    parts = raw.split(":")
    if len(parts) >= 2:
        return f"{int(parts[0]):02d}:{int(parts[1]):02d}"
    return "12:00"
