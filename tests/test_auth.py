from datetime import datetime, timedelta, timezone

from models.refresh_token import RefreshToken


def test_login_sets_httponly_refresh_cookie_and_rejects_bad_credentials(client, test_user):
    bad = client.post(
        "/auth/login",
        json={"correo": test_user.correo, "password": "wrong-password"},
    )
    assert bad.status_code == 401

    res = client.post(
        "/auth/login",
        json={"correo": test_user.correo, "password": "TestPass123!"},
        headers={"User-Agent": "PocketBrowserTest/1.0"},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["access_token"]
    assert body["refresh_token"]

    set_cookie = res.headers.get("set-cookie", "")
    assert "pocket_refresh_token=" in set_cookie
    assert "HttpOnly" in set_cookie
    assert "Max-Age=" in set_cookie


def test_refresh_with_cookie_rotates_token_and_invalidates_previous(client, test_user):
    login_res = client.post(
        "/auth/login",
        json={"correo": test_user.correo, "password": "TestPass123!"},
    )
    old_refresh = login_res.json()["refresh_token"]

    # Simulate closing/reopening browser: only cookie is present, no body and no Authorization header.
    client.headers.pop("Authorization", None)
    refresh_res = client.post("/auth/refresh")
    assert refresh_res.status_code == 200
    new_body = refresh_res.json()
    assert new_body["access_token"]
    assert new_body["refresh_token"] != old_refresh

    # Reusing the previous refresh token must fail.
    reuse_res = client.post("/auth/refresh", json={"refresh_token": old_refresh})
    assert reuse_res.status_code == 401


def test_refresh_accepts_body_token_for_capacitor_clients(client, test_user):
    login_res = client.post(
        "/auth/login",
        json={"correo": test_user.correo, "password": "TestPass123!"},
    )
    refresh_tok = login_res.json()["refresh_token"]
    client.cookies.clear()

    res = client.post("/auth/refresh", json={"refresh_token": refresh_tok})
    assert res.status_code == 200
    assert res.json()["access_token"]
    assert res.json()["refresh_token"] != refresh_tok


def test_expired_refresh_token_is_rejected_and_deleted(client, db_session, test_user):
    expired_token = "expired-refresh-token-value"
    db_session.add(
        RefreshToken(
            usuario_id=test_user.id,
            token=expired_token,
            expira=datetime.now(timezone.utc) - timedelta(minutes=5),
        )
    )
    db_session.flush()

    res = client.post("/auth/refresh", json={"refresh_token": expired_token})
    assert res.status_code == 401
    assert db_session.query(RefreshToken).filter_by(token=expired_token).first() is None


def test_logout_revokes_refresh_token_and_clears_cookie(client, db_session, test_user):
    login_res = client.post(
        "/auth/login",
        json={"correo": test_user.correo, "password": "TestPass123!"},
    )
    refresh_tok = login_res.json()["refresh_token"]

    logout_res = client.post("/auth/logout")
    assert logout_res.status_code == 200
    assert db_session.query(RefreshToken).filter_by(token=refresh_tok).first() is None

    after_res = client.post("/auth/refresh", json={"refresh_token": refresh_tok})
    assert after_res.status_code == 401


def test_sessions_list_and_logout_all_revokes_every_device(client, db_session, test_user):
    login_1 = client.post(
        "/auth/login",
        json={"correo": test_user.correo, "password": "TestPass123!"},
        headers={"User-Agent": "Device-A"},
    )
    tok_1 = login_1.json()["refresh_token"]
    access_1 = login_1.json()["access_token"]

    login_2 = client.post(
        "/auth/login",
        json={"correo": test_user.correo, "password": "TestPass123!"},
        headers={"User-Agent": "Device-B"},
    )
    tok_2 = login_2.json()["refresh_token"]

    headers = {"Authorization": f"Bearer {access_1}"}
    sessions_res = client.get("/auth/sessions", headers=headers)
    assert sessions_res.status_code == 200
    sessions = sessions_res.json()
    assert len(sessions) == 2

    logout_all_res = client.post("/auth/logout-all", headers=headers)
    assert logout_all_res.status_code == 200

    assert client.post("/auth/refresh", json={"refresh_token": tok_1}).status_code == 401
    assert client.post("/auth/refresh", json={"refresh_token": tok_2}).status_code == 401
