import pyotp
from sqlalchemy import select

from pulse.api import auth_routes
from pulse.audit import LOGIN_FAILED, LOGIN_LOCKED_OUT, LOGIN_SUCCESS
from pulse.auth import dependencies
from pulse.auth.security import MAX_FAILED_ATTEMPTS, clear_failed_attempts, hash_password
from pulse.config import get_settings
from pulse.db.models import AuditLogEntry, User
from pulse.timeutil import utcnow

USERNAME = "test-auth-routes-user"
PASSWORD = "correct horse battery staple"


def _create_user(session) -> str:
    secret = pyotp.random_base32()
    session.add(
        User(
            username=USERNAME, password_hash=hash_password(PASSWORD), totp_secret=secret,
            created_at=utcnow(),
        )
    )
    session.commit()
    clear_failed_attempts(USERNAME)
    return secret


def _login(client, secret: str, *, password: str = PASSWORD):
    code = pyotp.TOTP(secret).now()
    return client.post(
        "/auth/login", json={"username": USERNAME, "password": password, "totp_code": code}
    )


def test_login_with_correct_credentials_succeeds_and_sets_a_cookie(session, client):
    secret = _create_user(session)
    response = _login(client, secret)
    assert response.status_code == 200
    assert response.json() == {"username": USERNAME}
    assert "pulse_session" in response.cookies


def test_login_with_wrong_password_is_rejected(session, client):
    secret = _create_user(session)
    response = _login(client, secret, password="wrong password")
    assert response.status_code == 401


def test_login_with_wrong_totp_code_is_rejected(session, client):
    _create_user(session)
    response = client.post(
        "/auth/login", json={"username": USERNAME, "password": PASSWORD, "totp_code": "000000"}
    )
    assert response.status_code in (401, 429)


def test_login_with_unknown_username_is_rejected(session, client):
    clear_failed_attempts("nobody-with-this-name")
    response = client.post(
        "/auth/login",
        json={"username": "nobody-with-this-name", "password": "x", "totp_code": "000000"},
    )
    assert response.status_code == 401


def test_me_without_a_session_cookie_is_unauthorized(client):
    response = client.get("/auth/me")
    assert response.status_code == 401


def test_login_and_sessions_are_refused_without_a_session_key(session, client, monkeypatch):
    """An empty or missing PULSE_SESSION_SECRET_KEY must never fall back
    to a known key, even for a browser that already holds a cookie."""
    secret = _create_user(session)
    _login(client, secret)
    assert client.get("/auth/me").status_code == 200
    for missing in (None, ""):
        settings = get_settings().model_copy(update={"session_secret_key": missing})
        for module in (auth_routes, dependencies):
            monkeypatch.setattr(module, "get_settings", lambda s=settings: s)
        assert _login(client, secret).status_code == 500
        assert client.get("/auth/me").status_code == 500


def test_me_with_a_valid_session_cookie_returns_the_user(session, client):
    secret = _create_user(session)
    _login(client, secret)
    response = client.get("/auth/me")
    assert response.status_code == 200
    assert response.json() == {"username": USERNAME}


def test_logout_clears_the_session(session, client):
    secret = _create_user(session)
    _login(client, secret)
    assert client.get("/auth/me").status_code == 200

    logout_response = client.post("/auth/logout")
    assert logout_response.status_code == 200
    assert client.get("/auth/me").status_code == 401


def test_repeated_failures_lock_the_account_out(session, client):
    secret = _create_user(session)
    for _ in range(MAX_FAILED_ATTEMPTS):
        _login(client, secret, password="wrong password")

    locked_response = _login(client, secret)  # even the real password, now locked out
    assert locked_response.status_code == 429
    clear_failed_attempts(USERNAME)


def test_successful_login_writes_an_audit_log_entry(session, client):
    secret = _create_user(session)
    _login(client, secret)
    entry = session.scalar(select(AuditLogEntry).where(AuditLogEntry.event_type == LOGIN_SUCCESS))
    assert entry is not None
    assert entry.detail == {"username": USERNAME}


def test_failed_login_writes_an_audit_log_entry(session, client):
    secret = _create_user(session)
    _login(client, secret, password="wrong password")
    entry = session.scalar(select(AuditLogEntry).where(AuditLogEntry.event_type == LOGIN_FAILED))
    assert entry is not None
    assert entry.detail == {"username": USERNAME}


def test_lockout_writes_an_audit_log_entry(session, client):
    secret = _create_user(session)
    for _ in range(MAX_FAILED_ATTEMPTS):
        _login(client, secret, password="wrong password")
    _login(client, secret)  # this one is the lockout itself

    entry = session.scalar(
        select(AuditLogEntry).where(AuditLogEntry.event_type == LOGIN_LOCKED_OUT)
    )
    assert entry is not None
    clear_failed_attempts(USERNAME)
