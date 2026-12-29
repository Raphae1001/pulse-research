"""widen trials.strategy

Revision ID: 0008
Revises: 0007
Create Date: 2026-11-12

Found running the H1-only edge hypotheses for WTIUSD: generator-name +
granularity-suffix labels (e.g. "hyp_asian_range_mean_reversion_h1",
34 chars) exceed the original String(32) column.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column("trials", "strategy", type_=sa.String(length=64), existing_nullable=False)


def downgrade() -> None:
    op.alter_column("trials", "strategy", type_=sa.String(length=32), existing_nullable=False)
