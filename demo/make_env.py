"""Writes demo/demo.env with throwaway random values (never committed)."""

import base64
import secrets
from pathlib import Path

target = Path(__file__).with_name("demo.env")
db_password = secrets.token_hex(12)
values = {
    "POSTGRES_USER": "pulse_demo",
    "POSTGRES_PASSWORD": db_password,
    "POSTGRES_DB": "pulse_demo",
    "PULSE_DATABASE_URL": f"postgresql+psycopg://pulse_demo:{db_password}@db:5432/pulse_demo",
    "PULSE_TRADING_MODE": "demo",
    "PULSE_SESSION_SECRET_KEY": secrets.token_hex(32),
    "PULSE_SESSION_COOKIE_NAME": "pulse_demo_session",
    "DEMO_USERNAME": "demo",
    "DEMO_PASSWORD": secrets.token_urlsafe(12),
    "DEMO_TOTP_SECRET": base64.b32encode(secrets.token_bytes(20)).decode(),
}
target.write_text("".join(f"{key}={value}\n" for key, value in values.items()))
target.chmod(0o600)
print(f"wrote {target}")
