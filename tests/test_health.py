from models.usuario import Usuario


def test_health_returns_ok(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_health_async_client(async_client):
    response = await async_client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_authenticated_client_returns_current_user(auth_client, test_user):
    response = auth_client.get("/usuarios/me")
    assert response.status_code == 200
    body = response.json()
    assert body["correo"] == test_user.correo
    assert body["nombre"] == test_user.nombre
    assert body["apellido"] == test_user.apellido


def test_database_isolation_rolls_back_between_tests(db_session):
    assert db_session.query(Usuario).count() == 0
