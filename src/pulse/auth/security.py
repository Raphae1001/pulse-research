"""Password hashing (Argon2id), TOTP verification, and session-cookie
signing for the PWA's single pre-provisioned login (password +
TOTP). Loopback-only (`docker-compose.yml` publishes the
API on 127.0.0.1 alone), so this deliberately stays simple: a
stateless signed cookie (no server-side session store to revoke,
matching a single-user personal tool) and an in-memory failed-login
counter (process-local, resets on a restart) rather than a persisted
lockout -- defense in depth for an interface that isn't reachable from
outside this one Mac in the first place.
"""

import os
import time
from dataclasses import dataclass

import pyotp
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

# Overridable so a second instance on the same host (the demo) does not
# overwrite the first one's cookie: cookies are not scoped by port. Unset
# or empty keeps the default name.
SESSION_COOKIE_NAME = os.environ.get("PULSE_SESSION_COOKIE_NAME") or "pulse_session"
SESSION_MAX_AGE_SECONDS = 24 * 60 * 60
SESSION_SALT = "pulse-session-v1"

MAX_FAILED_ATTEMPTS = 5
LOCKOUT_SECONDS = 15 * 60

_hasher = PasswordHasher()
_failed_attempts: dict[str, list[float]] = {}


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except VerifyMismatchError:
        return False


def generate_totp_secret() -> str:
    return pyotp.random_base32()


def totp_provisioning_uri(secret: str, username: str, issuer: str = "PULSE") -> str:
    return pyotp.TOTP(secret).provisioning_uri(name=username, issuer_name=issuer)


def verify_totp(secret: str, code: str) -> bool:
    """`valid_window=1` accepts the previous/next 30s code too, the
    standard tolerance for normal clock drift between phone and
    server -- not a meaningfully wider forgery window (90s total).
    """
    return pyotp.TOTP(secret).verify(code, valid_window=1)


def is_locked_out(username: str) -> bool:
    attempts = _failed_attempts.get(username, [])
    now = time.monotonic()
    recent = [t for t in attempts if now - t < LOCKOUT_SECONDS]
    _failed_attempts[username] = recent
    return len(recent) >= MAX_FAILED_ATTEMPTS


def record_failed_attempt(username: str) -> None:
    _failed_attempts.setdefault(username, []).append(time.monotonic())


def clear_failed_attempts(username: str) -> None:
    _failed_attempts.pop(username, None)


@dataclass(frozen=True)
class SessionPayload:
    user_id: int
    username: str


def create_session_token(*, user_id: int, username: str, secret_key: str) -> str:
    serializer = URLSafeTimedSerializer(secret_key, salt=SESSION_SALT)
    return serializer.dumps({"user_id": user_id, "username": username})


def read_session_token(token: str, *, secret_key: str) -> SessionPayload | None:
    serializer = URLSafeTimedSerializer(secret_key, salt=SESSION_SALT)
    try:
        data = serializer.loads(token, max_age=SESSION_MAX_AGE_SECONDS)
    except (BadSignature, SignatureExpired):
        return None
    return SessionPayload(user_id=data["user_id"], username=data["username"])
