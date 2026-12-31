from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

from models.password_reset import PasswordResetToken
from models.refresh_token import RefreshToken
from security_tokens import hash_token
from services.email_service import clear_outbox, get_outbox


def test_forgot_password_stores_hashed_token_and_is_enumeration_safe(client, db_session, test_user):
    clear_outbox()

    ok_res = client.post("/auth/forgot-password", json={"correo": test_user.correo})
    missing_res = client.post("/auth/forgot-password", json={"correo": "nobody@example.com"})

    assert ok_res.status_code == 200
    assert missing_res.status_code == 200
    assert ok_res.json() == missing_res.json()

    outbox = get_outbox()
    assert len(outbox) == 1
    assert outbox[0]["to"] == test_user.correo

    parsed = urlparse(outbox[0]["reset_url"])
    raw_token = parse_qs(parsed.query)["token"][0]
    row = db_session.query(PasswordResetToken).filter_by(usuario_id=test_user.id).first()
    assert row is not None
    assert row.token_hash == hash_token(raw_token)
    assert row.token_hash != raw_token


def test_reset_password_updates_hash_marks_used_and_revokes_sessions(client, db_session, test_user):
    clear_outbox()
    login_res = client.post(
        "/auth/login",
        json={"correo": test_user.correo, "password": "TestPass123!"},
    )
    old_refresh = login_res.json()["refresh_token"]

    client.post("/auth/forgot-password", json={"correo": test_user.correo})
    raw_token = parse_qs(urlparse(get_outbox()[0]["reset_url"]).query)["token"][0]

    reset_res = client.post(
        "/auth/reset-password",
        json={"token": raw_token, "new_password": "NewStrongPassword123!"},
    )
    assert reset_res.status_code == 200

    # Previous refresh token must be revoked.
    assert client.post("/auth/refresh", json={"refresh_token": old_refresh}).status_code == 401

    # Old password fails, new password succeeds.
    assert (
        client.post(
            "/auth/login",
            json={"correo": test_user.correo, "password": "TestPass123!"},
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/auth/login",
            json={"correo": test_user.correo, "password": "NewStrongPassword123!"},
        ).status_code
        == 200
    )

    # Token cannot be reused.
    reuse = client.post(
        "/auth/reset-password",
        json={"token": raw_token, "new_password": "AnotherPassword123!"},
    )
    assert reuse.status_code == 400


def test_reset_password_rejects_expired_token_and_short_password(client, db_session, test_user):
    raw_expired = "expired-reset-token-abc"
    db_session.add(
        PasswordResetToken(
            usuario_id=test_user.id,
            token_hash=hash_token(raw_expired),
            expires_at=datetime.now(timezone.utc) - timedelta(minutes=1),
        )
    )
    db_session.flush()

    exp_res = client.post(
        "/auth/reset-password",
        json={"token": raw_expired, "new_password": "ValidPassword123!"},
    )
    assert exp_res.status_code == 400

    short_res = client.post(
        "/auth/reset-password",
        json={"token": "any-token", "new_password": "short"},
    )
    assert short_res.status_code == 422
