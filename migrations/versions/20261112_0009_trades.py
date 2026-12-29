"""trades

Revision ID: 0009
Revises: 0008
Create Date: 2026-11-12
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "trades",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("mode", sa.String(length=16), nullable=False),
        sa.Column("instrument", sa.String(length=16), nullable=False),
        sa.Column("strategy", sa.String(length=64), nullable=False),
        sa.Column("direction", sa.String(length=8), nullable=False),
        sa.Column("ts", sa.DateTime(timezone=True), nullable=False),
        sa.Column("entry_price", sa.Numeric(precision=12, scale=5), nullable=False),
        sa.Column("stop_distance", sa.Numeric(precision=12, scale=5), nullable=False),
        sa.Column("take_profit_r", sa.Numeric(precision=6, scale=2), nullable=False),
        sa.Column("min_hold_until_ts", sa.DateTime(timezone=True), nullable=False),
        sa.Column("max_hold_until_ts", sa.DateTime(timezone=True), nullable=False),
        sa.Column("risk_accepted", sa.Boolean(), nullable=False),
        sa.Column("rejection_reason", sa.String(length=64), nullable=True),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("outcome", sa.String(length=8), nullable=True),
        sa.Column("exit_ts", sa.DateTime(timezone=True), nullable=True),
        sa.Column("exit_price", sa.Numeric(precision=12, scale=5), nullable=True),
        sa.Column("r_multiple_gross", sa.Numeric(precision=8, scale=4), nullable=True),
        sa.Column("real_entry_price", sa.Numeric(precision=12, scale=5), nullable=True),
        sa.Column("real_exit_price", sa.Numeric(precision=12, scale=5), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_trades")),
    )
    op.create_index(
        "ix_trades_instrument_mode_status", "trades", ["instrument", "mode", "status"]
    )


def downgrade() -> None:
    op.drop_index("ix_trades_instrument_mode_status", table_name="trades")
    op.drop_table("trades")
