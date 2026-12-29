"""Application settings, loaded from environment variables / `.env` (never committed)."""

from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="PULSE_", extra="ignore")

    env: Literal["dev", "test", "prod"] = "dev"
    # Trading mode shown as a coloured banner in the UI: real / paper / demo.
    trading_mode: Literal["real", "paper", "demo"] = "paper"

    database_url: str = Field(
        default="postgresql+psycopg://pulse:pulse@localhost:55432/pulse",
        description="SQLAlchemy URL of the PostgreSQL database.",
    )

    test_database_url: str = "postgresql+psycopg://pulse:pulse@localhost:55432/pulse_test"

    worker_heartbeat_seconds: int = Field(default=30, ge=5)
    log_level: str = "INFO"

    # Free FRED/ALFRED API key (fred.stlouisfed.org/docs/api/api_key.html),
    # used for NFP/CPI/PCE/GDP release dates (pulse.marketdata.macro_calendar).
    fred_api_key: str | None = None

    # Signs the PWA's session cookie (pulse.auth.security) -- a random
    # value generated once and kept in .env, never a code default: that
    # would let anyone who reads this repo forge a session for every
    # PULSE install that didn't change it.
    session_secret_key: str | None = None

    # Daily encrypted DB backup (pulse.backup.db_backup): a local
    # encrypted file under `backup_dir` (bind-mounted from the host --
    # see docker-compose.yml). Both unset = the backup job logs a
    # warning and skips, rather than failing the whole worker.
    backup_dir: str | None = None
    backup_passphrase: str | None = None

    # Capital.com read-only market-data feed
    # (pulse.marketdata.capital_com), demo account. Session-based: api_key
    # + identifier (login email) + password (the API key's own password,
    # not the account password). Read-only -- never positions or orders
    # (tests/test_capital_com_read_only.py). All three unset = the live
    # engine stays on the Yahoo feed, labeled "PAPER retardé" (delayed).
    capital_api_key: str | None = None
    capital_identifier: str | None = None
    capital_password: str | None = None
    capital_base_url: str = "https://demo-api-capital.backend-capital.com"


@lru_cache
def get_settings() -> Settings:
    return Settings()
