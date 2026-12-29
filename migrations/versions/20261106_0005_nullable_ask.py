"""make candles ask columns and spread nullable (bid-only CSV sources)

Revision ID: 0005
Revises: 0004
Create Date: 2026-11-06
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_ASK_COLUMNS = ["open_ask", "high_ask", "low_ask", "close_ask"]


def upgrade() -> None:
    for column in [*_ASK_COLUMNS, "spread"]:
        op.alter_column("candles", column, existing_type=sa.Numeric(12, 5), nullable=True)


def downgrade() -> None:
    for column in [*_ASK_COLUMNS, "spread"]:
        op.alter_column("candles", column, existing_type=sa.Numeric(12, 5), nullable=False)
