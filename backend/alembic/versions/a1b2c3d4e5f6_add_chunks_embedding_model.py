"""add chunks.embedding_model

Revision ID: a1b2c3d4e5f6
Revises: 5b4e984a3086
Create Date: 2026-12-21 09:30:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a1b2c3d4e5f6"
down_revision: str | Sequence[str] | None = "5b4e984a3086"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "chunks",
        sa.Column(
            "embedding_model",
            sa.Text(),
            nullable=False,
            server_default="unknown",
        ),
    )


def downgrade() -> None:
    op.drop_column("chunks", "embedding_model")
