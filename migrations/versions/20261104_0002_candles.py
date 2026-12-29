"""candles, candle_imports, broker_quotes

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-04
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "candles",
        sa.Column("instrument", sa.String(length=16), nullable=False),
        sa.Column("timeframe", sa.String(length=3), nullable=False),
        sa.Column("ts", sa.DateTime(timezone=True), nullable=False),
        sa.Column("open_bid", sa.Numeric(precision=12, scale=5), nullable=False),
        sa.Column("high_bid", sa.Numeric(precision=12, scale=5), nullable=False),
        sa.Column("low_bid", sa.Numeric(precision=12, scale=5), nullable=False),
        sa.Column("close_bid", sa.Numeric(precision=12, scale=5), nullable=False),
        sa.Column("open_ask", sa.Numeric(precision=12, scale=5), nullable=False),
        sa.Column("high_ask", sa.Numeric(precision=12, scale=5), nullable=False),
        sa.Column("low_ask", sa.Numeric(precision=12, scale=5), nullable=False),
        sa.Column("close_ask", sa.Numeric(precision=12, scale=5), nullable=False),
        sa.Column("volume", sa.Numeric(precision=18, scale=6), nullable=False),
        sa.Column("spread", sa.Numeric(precision=12, scale=5), nullable=False),
        sa.Column("source", sa.String(length=32), nullable=False),
        sa.Column("source_version", sa.String(length=32), nullable=False),
        sa.Column("ingested_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("instrument", "timeframe", "ts", name=op.f("pk_candles")),
    )

    op.create_table(
        "candle_imports",
        sa.Column("instrument", sa.String(length=16), nullable=False),
        sa.Column("trading_day", sa.Date(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("bar_count", sa.Integer(), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("source_version", sa.String(length=32), nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("instrument", "trading_day", name=op.f("pk_candle_imports")),
    )

    op.create_table(
        "broker_quotes",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("instrument", sa.String(length=16), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("bid", sa.Numeric(precision=12, scale=5), nullable=False),
        sa.Column("ask", sa.Numeric(precision=12, scale=5), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_broker_quotes")),
    )
    op.create_index(
        "ix_broker_quotes_instrument_observed_at",
        "broker_quotes",
        ["instrument", "observed_at"],
    )


def downgrade() -> None:
    op.drop_table("broker_quotes")
    op.drop_table("candle_imports")
    op.drop_table("candles")
