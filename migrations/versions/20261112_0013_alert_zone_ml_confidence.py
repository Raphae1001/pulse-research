"""trades.entry_zone_low/high, ml_confidence (alert format)

Revision ID: 0013
Revises: 0012
Create Date: 2026-11-12
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0013"
down_revision: str | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("trades", sa.Column("entry_zone_low", sa.Numeric(12, 5), nullable=True))
    op.add_column("trades", sa.Column("entry_zone_high", sa.Numeric(12, 5), nullable=True))
    # Placeholder for the ML model: always NULL until a real model
    # exists and scores a candidate.
    op.add_column("trades", sa.Column("ml_confidence", sa.Numeric(5, 4), nullable=True))


def downgrade() -> None:
    op.drop_column("trades", "ml_confidence")
    op.drop_column("trades", "entry_zone_high")
    op.drop_column("trades", "entry_zone_low")
