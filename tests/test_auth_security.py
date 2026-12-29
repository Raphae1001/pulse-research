import runpy
import time
from datetime import UTC, datetime

import pyotp
import pytest

from pulse import timeutil
from pulse.auth import security
from pulse.auth.security import (
    LOCKOUT_SECONDS,
    MAX_FAILED_ATTEMPTS,
    SESSION_MAX_AGE_SECONDS,
    clear_failed_attempts,
    create_session_token,
    generate_totp_secret,
    hash_password,
    is_locked_out,
    read_session_token,
    record_failed_attempt,
    verify_password,
    verify_totp,
)

SECRET_KEY = "test-secret-key"


def test_hash_password_is_not_the_plaintext():
    hashed = hash_password("correct horse battery staple")
    assert hashed != "correct horse battery staple"


def test_verify_password_accepts_the_right_password():
    hashed = hash_password("correct horse battery staple")
    assert verify_password("correct horse battery staple", hashed) is True


def test_verify_password_rejects_the_wrong_password():
    hashed = hash_password("correct horse battery staple")
    assert verify_password("wrong password", hashed) is False


def test_verify_totp_accepts_the_current_code():
    secret = generate_totp_secret()
    code = pyotp.TOTP(secret).now()
    assert verify_totp(secret, code) is True


def test_verify_totp_rejects_a_wrong_code():
    secret = generate_totp_secret()
    wrong_secret = generate_totp_secret()
    while wrong_secret == secret:
        wrong_secret = generate_totp_secret()
    code = pyotp.TOTP(wrong_secret).now()
    assert verify_totp(secret, code) is False


def test_session_token_round_trips():
    token = create_session_token(user_id=7, username="alice", secret_key=SECRET_KEY)
    payload = read_session_token(token, secret_key=SECRET_KEY)
    assert payload is not None
    assert (payload.user_id, payload.username) == (7, "alice")


def test_session_token_rejects_a_tampered_signature():
    token = create_session_token(user_id=7, username="alice", secret_key=SECRET_KEY)
    # Flips the FIRST character (part of the payload, never a base64
    # padding position) rather than the last: tampering the last
    # character of a base64url string can land on a "don't care" bit
    # that decodes to the same byte, making the token still valid by
    # coincidence roughly 1 time in 4 -- a real, if rare, source of
    # flakiness this way avoids entirely.
    tampered = ("a" if token[0] != "a" else "b") + token[1:]
    assert read_session_token(tampered, secret_key=SECRET_KEY) is None


def test_session_token_rejects_the_wrong_secret_key():
    token = create_session_token(user_id=7, username="alice", secret_key=SECRET_KEY)
    assert read_session_token(token, secret_key="a-different-key") is None


@pytest.mark.parametrize(
    ("configured", "expected"),
    [(None, "pulse_session"), ("", "pulse_session"), ("pulse_demo_session", "pulse_demo_session")],
)
def test_session_cookie_name_defaults_unless_configured(monkeypatch, configured, expected):
    monkeypatch.delenv("PULSE_SESSION_COOKIE_NAME", raising=False)
    if configured is not None:
        monkeypatch.setenv("PULSE_SESSION_COOKIE_NAME", configured)
    assert runpy.run_path(security.__file__)["SESSION_COOKIE_NAME"] == expected


def test_login_checks_ignore_the_frozen_demo_clock(monkeypatch):
    """One-time codes and session age follow the real clock, whatever
    `utcnow()` returns during a replay."""
    replayed = datetime(2025, 5, 7, tzinfo=UTC)
    monkeypatch.setattr(timeutil, "_frozen_at", replayed)
    totp = pyotp.TOTP(generate_totp_secret())
    assert verify_totp(totp.secret, totp.now()) is True
    assert verify_totp(totp.secret, totp.at(replayed)) is False

    token = create_session_token(user_id=7, username="alice", secret_key=SECRET_KEY)
    assert read_session_token(token, secret_key=SECRET_KEY) is not None
    later = time.time() + SESSION_MAX_AGE_SECONDS + 5
    monkeypatch.setattr(time, "time", lambda: later)
    assert read_session_token(token, secret_key=SECRET_KEY) is None


class TestLockout:
    def test_not_locked_out_with_no_failed_attempts(self):
        clear_failed_attempts("lockout-test-user-1")
        assert is_locked_out("lockout-test-user-1") is False

    def test_locks_out_after_max_failed_attempts(self):
        username = "lockout-test-user-2"
        clear_failed_attempts(username)
        for _ in range(MAX_FAILED_ATTEMPTS):
            assert is_locked_out(username) is False
            record_failed_attempt(username)
        assert is_locked_out(username) is True
        clear_failed_attempts(username)

    def test_clear_failed_attempts_lifts_the_lockout(self):
        username = "lockout-test-user-3"
        clear_failed_attempts(username)
        for _ in range(MAX_FAILED_ATTEMPTS):
            record_failed_attempt(username)
        assert is_locked_out(username) is True
        clear_failed_attempts(username)
        assert is_locked_out(username) is False

    def test_old_attempts_outside_the_lockout_window_do_not_count(self, monkeypatch):
        username = "lockout-test-user-4"
        clear_failed_attempts(username)
        fake_now = [1_000_000.0]
        monkeypatch.setattr(time, "monotonic", lambda: fake_now[0])
        for _ in range(MAX_FAILED_ATTEMPTS):
            record_failed_attempt(username)
        assert is_locked_out(username) is True

        fake_now[0] += LOCKOUT_SECONDS + 1
        assert is_locked_out(username) is False
