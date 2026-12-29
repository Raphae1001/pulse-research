"""trades.signal_state replaces trades.risk_accepted

Revision ID: 0012
Revises: 0011
Create Date: 2026-11-12
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("trades", sa.Column("signal_state", sa.String(length=16), nullable=True))

    trades = sa.table(
        "trades",
        sa.column("id", sa.Integer),
        sa.column("direction", sa.String),
        sa.column("risk_accepted", sa.Boolean),
        sa.column("signal_state", sa.String),
    )
    # BUY/SELL for accepted rows (by direction), REJECT for the rest --
    # the only two outcomes "risk_accepted" could ever represent.
    op.execute(
        trades.update()
        .where(trades.c.risk_accepted.is_(True), trades.c.direction == "long")
        .values(signal_state="BUY")
    )
    op.execute(
        trades.update()
        .where(trades.c.risk_accepted.is_(True), trades.c.direction == "short")
        .values(signal_state="SELL")
    )
    op.execute(
        trades.update().where(trades.c.risk_accepted.is_(False)).values(signal_state="REJECT")
    )

    op.alter_column("trades", "signal_state", nullable=False)
    op.drop_column("trades", "risk_accepted")


def downgrade() -> None:
    op.add_column("trades", sa.Column("risk_accepted", sa.Boolean(), nullable=True))

    trades = sa.table(
        "trades",
        sa.column("id", sa.Integer),
        sa.column("signal_state", sa.String),
        sa.column("risk_accepted", sa.Boolean),
    )
    op.execute(
        trades.update()
        .where(trades.c.signal_state.in_(("BUY", "SELL")))
        .values(risk_accepted=True)
    )
    op.execute(
        trades.update()
        .where(trades.c.signal_state.not_in(("BUY", "SELL")))
        .values(risk_accepted=False)
    )

    op.alter_column("trades", "risk_accepted", nullable=False)
    op.drop_column("trades", "signal_state")
