"""widen polymarket_snapshots.market_id

Revision ID: 0007
Revises: 0006
Create Date: 2026-11-09

Polymarket's real conditionId is "0x" + 64 hex chars = 66 characters,
exceeding the original String(64) column -- never caught before
because the collector had never actually matched a real market (see
the topic-tag fix in the same commit range).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column(
        "polymarket_snapshots", "market_id", type_=sa.String(length=96), existing_nullable=False
    )


def downgrade() -> None:
    op.alter_column(
        "polymarket_snapshots", "market_id", type_=sa.String(length=64), existing_nullable=False
    )
