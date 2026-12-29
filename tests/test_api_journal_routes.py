import pyotp
from sqlalchemy import select

from pulse.audit import JOURNAL_TRADE_CLOSED, JOURNAL_TRADE_CREATED
from pulse.auth.security import clear_failed_attempts, hash_password
from pulse.db.models import AuditLogEntry, User
from pulse.timeutil import utcnow

USERNAME = "test-journal-routes-user"
PASSWORD = "correct horse battery staple"


def _login(session, client) -> None:
    secret = pyotp.random_base32()
    session.add(
        User(
            username=USERNAME, password_hash=hash_password(PASSWORD), totp_secret=secret,
            created_at=utcnow(),
        )
    )
    session.commit()
    clear_failed_attempts(USERNAME)
    code = pyotp.TOTP(secret).now()
    response = client.post(
        "/auth/login", json={"username": USERNAME, "password": PASSWORD, "totp_code": code}
    )
    assert response.status_code == 200


def _create_trade(client, *, direction="long", entry=2000.0, stop=1.0) -> dict:
    response = client.post(
        "/journal/trades",
        json={
            "instrument": "XAUUSD", "direction": direction, "ts": "2026-01-05T10:00:00Z",
            "real_entry_price": entry, "stop_distance": stop, "notes": "test entry",
        },
    )
    assert response.status_code == 201
    return response.json()


def test_journal_requires_auth(client):
    assert client.get("/journal/trades").status_code == 401
    assert client.post("/journal/trades", json={}).status_code == 401


def test_create_and_list_a_manual_trade(session, client):
    _login(session, client)
    created = _create_trade(client)
    assert created["instrument"] == "XAUUSD"
    assert created["status"] == "open"
    assert created["real_entry_price"] == "2000.00000"

    listed = client.get("/journal/trades").json()
    assert len(listed) == 1
    assert listed[0]["id"] == created["id"]


def test_create_rejects_a_non_positive_stop_distance(session, client):
    _login(session, client)
    response = client.post(
        "/journal/trades",
        json={
            "instrument": "XAUUSD", "direction": "long", "ts": "2026-01-05T10:00:00Z",
            "real_entry_price": 2000.0, "stop_distance": 0,
        },
    )
    assert response.status_code == 422


def test_close_a_long_trade_computes_a_positive_r_multiple(session, client):
    _login(session, client)
    created = _create_trade(client, direction="long", entry=2000.0, stop=1.0)

    response = client.patch(
        f"/journal/trades/{created['id']}/close",
        json={"exit_ts": "2026-01-05T12:00:00Z", "real_exit_price": 2002.0},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "closed"
    assert body["r_multiple_gross"] == "2.0000"


def test_close_a_short_trade_computes_r_in_the_right_direction(session, client):
    _login(session, client)
    created = _create_trade(client, direction="short", entry=2000.0, stop=1.0)

    response = client.patch(
        f"/journal/trades/{created['id']}/close",
        json={"exit_ts": "2026-01-05T12:00:00Z", "real_exit_price": 1998.0},
    )
    assert response.status_code == 200
    assert response.json()["r_multiple_gross"] == "2.0000"


def test_closing_an_already_closed_trade_conflicts(session, client):
    _login(session, client)
    created = _create_trade(client)
    client.patch(
        f"/journal/trades/{created['id']}/close",
        json={"exit_ts": "2026-01-05T12:00:00Z", "real_exit_price": 2002.0},
    )
    second = client.patch(
        f"/journal/trades/{created['id']}/close",
        json={"exit_ts": "2026-01-05T13:00:00Z", "real_exit_price": 2003.0},
    )
    assert second.status_code == 409


def test_closing_a_nonexistent_trade_is_not_found(session, client):
    _login(session, client)
    response = client.patch(
        "/journal/trades/999999/close",
        json={"exit_ts": "2026-01-05T12:00:00Z", "real_exit_price": 2002.0},
    )
    assert response.status_code == 404


def test_list_filters_by_instrument(session, client):
    _login(session, client)
    _create_trade(client)
    response = client.post(
        "/journal/trades",
        json={
            "instrument": "NSXUSD", "direction": "long", "ts": "2026-01-05T10:00:00Z",
            "real_entry_price": 28000.0, "stop_distance": 50.0,
        },
    )
    assert response.status_code == 201

    xau_only = client.get("/journal/trades", params={"instrument": "XAUUSD"}).json()
    assert len(xau_only) == 1
    assert xau_only[0]["instrument"] == "XAUUSD"


def test_creating_a_trade_writes_an_audit_log_entry(session, client):
    _login(session, client)
    created = _create_trade(client)

    entry = session.scalar(
        select(AuditLogEntry).where(AuditLogEntry.event_type == JOURNAL_TRADE_CREATED)
    )
    assert entry is not None
    assert entry.detail["trade_id"] == created["id"]


def test_closing_a_trade_writes_an_audit_log_entry(session, client):
    _login(session, client)
    created = _create_trade(client)
    client.patch(
        f"/journal/trades/{created['id']}/close",
        json={"exit_ts": "2026-01-05T12:00:00Z", "real_exit_price": 2002.0},
    )

    entry = session.scalar(
        select(AuditLogEntry).where(AuditLogEntry.event_type == JOURNAL_TRADE_CLOSED)
    )
    assert entry is not None
    assert entry.detail["trade_id"] == created["id"]
