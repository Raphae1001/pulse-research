from unittest.mock import patch

import pyotp

from pulse.api import system_routes
from pulse.auth.security import clear_failed_attempts, hash_password
from pulse.db.models import User
from pulse.ml.shadow import ShadowModel
from pulse.timeutil import utcnow
from pulse.worker.heartbeat import beat

USERNAME = "test-system-routes-user"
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


def test_requires_auth(client):
    response = client.get("/system/status")
    assert response.status_code == 401


def test_status_with_no_heartbeats_and_no_shadow_models(session, client):
    _login(session, client)

    with patch.object(system_routes, "load_shadow_model", return_value=None):
        response = client.get("/system/status")

    assert response.status_code == 200
    body = response.json()
    assert body["database"] == "ok"
    assert body["worker"]["stale"] is True
    assert body["worker"]["last_seen_at"] is None
    assert all(feed["stale"] is True for feed in body["feeds"])
    assert body["backup"]["configured"] is False
    assert body["backup"]["stale"] is False  # not configured -- not flagged stale
    assert all(not m["loaded"] for m in body["shadow_models"])


def test_status_reflects_fresh_heartbeats_and_a_loaded_shadow_model(session, client):
    _login(session, client)
    beat(session, service=system_routes.WORKER_SERVICE)
    beat(session, service="live.xauusd")

    fake_shadow = ShadowModel(
        model=object(), feature_columns=["f1"], instrument="XAUUSD",
        trained_through="2026-11-01", k=25,
    )
    with patch.object(
        system_routes, "load_shadow_model",
        side_effect=lambda instrument: fake_shadow if instrument == "XAUUSD" else None,
    ):
        response = client.get("/system/status")

    assert response.status_code == 200
    body = response.json()
    assert body["worker"]["stale"] is False
    xauusd_feed = next(f for f in body["feeds"] if f["service"] == "live.xauusd")
    assert xauusd_feed["stale"] is False

    xauusd_model = next(m for m in body["shadow_models"] if m["instrument"] == "XAUUSD")
    assert xauusd_model["loaded"] is True
    assert xauusd_model["k"] == 25
    assert xauusd_model["trained_through"] == "2026-11-01"
