"""trades.ml_n_episodes, trades.taken (live page)

Revision ID: 0015
Revises: 0014
Create Date: 2026-11-18
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0015"
down_revision: str | None = "0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Alongside ml_confidence (0013): the KNN shadow model's own number of
    # independent episodes, not just the number of similar situations --
    # null until a shadow model actually scores a candidate.
    op.add_column("trades", sa.Column("ml_n_episodes", sa.Integer(), nullable=True))
    # The taken / not taken button on each alert -- null = not yet
    # answered, true/false = the user's own record of whether they
    # actually took this signal at their broker.
    op.add_column("trades", sa.Column("taken", sa.Boolean(), nullable=True))


def downgrade() -> None:
    op.drop_column("trades", "taken")
    op.drop_column("trades", "ml_n_episodes")
