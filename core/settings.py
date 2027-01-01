from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # --------------------------------------------------
    # Database
    # --------------------------------------------------
    database_url: str
    db_schema: str = "public"
    app_timezone: str = "America/Bogota"

    # --------------------------------------------------
    # Security
    # --------------------------------------------------
    secret_key: str
    algorithm: str = "HS256"
    access_token_expire_minutes: int = 30
    refresh_token_expire_days: int = 30
    password_reset_expire_minutes: int = 30
    cookie_secure: bool = False
    cookie_samesite: str = "lax"
    frontend_url: str = "http://localhost:5173/pocket"
    log_signing_key: str

    # --------------------------------------------------
    # Email (optional SMTP; falls back to in-memory outbox in dev/tests)
    # --------------------------------------------------
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_user: str | None = None
    smtp_password: str | None = None
    smtp_from: str = "no-reply@pocket.local"

    # --------------------------------------------------
    # Redis
    # --------------------------------------------------
    redis_host: str = "localhost"
    redis_port: int = 6379
    redis_db: int = 0
    redis_ttl: int = 60 * 5

    # --------------------------------------------------
    # Gemini AI (optional; enables universal multi-bank statement parsing)
    # --------------------------------------------------
    gemini_api_key: str | None = None
    gemini_model: str = "gemini-4-hydrogen"

    # --------------------------------------------------
    # Antigravity Bridge (optional; preferred isolated multi-bank parser)
    # --------------------------------------------------
    antigravity_bridge_url: str | None = None
    antigravity_bridge_api_key: str | None = None
    antigravity_bridge_model: str = "gemini-3.8-flash"

    model_config = SettingsConfigDict(
        env_file=".env",
        case_sensitive=False,
        extra="ignore",
    )


settings = Settings()  # type: ignore[call-arg]
