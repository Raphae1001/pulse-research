"""Test fixtures.

Tests run against a real PostgreSQL 16 (`pulse_test` database in docker compose).
"""

import os
import secrets
from collections.abc import Iterator

# The API refuses every login without PULSE_SESSION_SECRET_KEY, and there is
# deliberately no default. The tests use a random key of their own, so they
# also run on a fresh clone. Set before the settings are first read.
os.environ["PULSE_SESSION_SECRET_KEY"] = secrets.token_hex(32)

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from pulse.api.main import app
from pulse.config import Settings
from pulse.db.session import get_session

TEST_DB_URL = Settings().test_database_url


def alembic_config(url: str) -> Config:
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", url)
    cfg.attributes["configure_logger"] = False
    return cfg


@pytest.fixture(scope="session")
def engine() -> Iterator[Engine]:
    assert "test" in TEST_DB_URL, f"refusing to run tests on a non-test database: {TEST_DB_URL}"
    eng = create_engine(TEST_DB_URL, connect_args={"options": "-c timezone=UTC"})
    with eng.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public"))
    command.upgrade(alembic_config(TEST_DB_URL), "head")
    yield eng
    eng.dispose()


@pytest.fixture
def session(engine: Engine) -> Iterator[Session]:
    """Each test runs in a transaction rolled back at the end."""
    conn = engine.connect()
    trans = conn.begin()
    sess = sessionmaker(bind=conn, join_transaction_mode="create_savepoint")()
    try:
        yield sess
    finally:
        sess.close()
        trans.rollback()
        conn.close()


@pytest.fixture
def client(session: Session) -> Iterator[TestClient]:
    app.dependency_overrides[get_session] = lambda: session
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()
