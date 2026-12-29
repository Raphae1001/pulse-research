from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import inspect

from pulse.db.base import Base
from tests.conftest import TEST_DB_URL, alembic_config


def test_models_match_migrations(engine):
    """Fails if a model was changed without a migration."""
    with engine.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    assert diff == []


def test_downgrade_upgrade_roundtrip(engine):
    cfg = alembic_config(TEST_DB_URL)
    command.downgrade(cfg, "base")
    assert "service_heartbeats" not in inspect(engine).get_table_names()
    command.upgrade(cfg, "head")
    assert "service_heartbeats" in inspect(engine).get_table_names()
