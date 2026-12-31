import os

# Configure isolated test environment BEFORE importing application modules.
os.environ["DATABASE_URL"] = "postgresql+psycopg://postgres:testpassword@127.0.0.1:55499/pocket_test"
os.environ["DB_SCHEMA"] = "finanzas"
os.environ["SECRET_KEY"] = "pocket-test-secret-key-not-for-prod"
os.environ["LOG_SIGNING_KEY"] = "pocket-test-log-signing-key-not-for-prod"
os.environ["ACCESS_TOKEN_EXPIRE_MINUTES"] = "30"
os.environ["ALGORITHM"] = "HS256"
os.environ["REDIS_HOST"] = "127.0.0.1"

import pytest
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

import database
import middleware.logging as logging_middleware
from core.settings import settings
from db_schema_updates import ensure_pocket_schema
from dependencies import get_db
from main import app
from models.usuario import Usuario
from security_tokens import create_access_token, get_password_hash

assert "pocket_test" in settings.database_url and "55499" in settings.database_url, (
    "ABORT: tests must only run against pocket_test DB on port 55499"
)

test_engine = create_engine(
    settings.database_url,
    pool_pre_ping=True,
    connect_args={"options": f"-c search_path={settings.db_schema}"},
)


class _NonClosingSessionProxy:
    """Delegates all operations to the savepoint-scoped test session without closing it."""

    def __init__(self, session: Session):
        self._session = session

    def __getattr__(self, name: str):
        return getattr(self._session, name)

    def close(self) -> None:
        pass

    def __enter__(self) -> "_NonClosingSessionProxy":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        pass


@pytest.fixture(scope="session", autouse=True)
def setup_test_schema():
    ensure_pocket_schema(test_engine, settings.db_schema)


@pytest.fixture(autouse=True)
def reset_rate_limit():
    logging_middleware._rate_limit_store.clear()
    yield
    logging_middleware._rate_limit_store.clear()


@pytest.fixture
def db_session(monkeypatch):
    connection = test_engine.connect()
    transaction = connection.begin()
    session = Session(
        bind=connection,
        join_transaction_mode="create_savepoint",
        autocommit=False,
        autoflush=False,
    )

    proxy = _NonClosingSessionProxy(session)
    factory = lambda: proxy  # noqa: E731

    monkeypatch.setattr(database, "SessionLocal", factory)
    monkeypatch.setattr(logging_middleware, "SessionLocal", factory)

    def _override_get_db():
        yield session

    app.dependency_overrides[get_db] = _override_get_db

    try:
        yield session
    finally:
        app.dependency_overrides.clear()
        session.close()
        transaction.rollback()
        connection.close()


@pytest.fixture
def client(db_session):
    with TestClient(app) as c:
        yield c


@pytest.fixture
async def async_client(db_session):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        yield ac


@pytest.fixture
def test_user(db_session) -> Usuario:
    user = Usuario(
        id="TST000001",
        nombre="Ana",
        apellido="Prueba",
        correo="ana.prueba@example.com",
        telefono="3001234567",
        password=get_password_hash("TestPass123!"),
        verificado=True,
        rol="user",
    )
    db_session.add(user)
    db_session.flush()
    db_session.refresh(user)
    return user


@pytest.fixture
def auth_headers(test_user: Usuario) -> dict[str, str]:
    token = create_access_token(str(test_user.id), str(test_user.rol))
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def auth_client(client: TestClient, auth_headers: dict[str, str]) -> TestClient:
    client.headers.update(auth_headers)
    return client


@pytest.fixture
async def async_auth_client(async_client: AsyncClient, auth_headers: dict[str, str]) -> AsyncClient:
    async_client.headers.update(auth_headers)
    return async_client
