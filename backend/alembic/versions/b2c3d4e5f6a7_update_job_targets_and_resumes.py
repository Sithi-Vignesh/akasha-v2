"""update job_targets and resumes

Revision ID: b2c3d4e5f6a7
Revises: a1b2c3d4e5f6
Create Date: 2026-12-22 16:50:00.000000

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "b2c3d4e5f6a7"
down_revision: str | Sequence[str] | None = "a1b2c3d4e5f6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_unique_constraint(
        "uq_job_targets_user_id_jd_hash",
        "job_targets",
        ["user_id", "jd_hash"],
    )
    op.add_column(
        "resumes",
        sa.Column("content", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    )
    op.add_column(
        "resumes",
        sa.Column("model", sa.Text(), nullable=True),
    )
    op.alter_column(
        "resumes",
        "latex",
        existing_type=sa.Text(),
        nullable=True,
    )


def downgrade() -> None:
    op.alter_column(
        "resumes",
        "latex",
        existing_type=sa.Text(),
        nullable=False,
    )
    op.drop_column("resumes", "model")
    op.drop_column("resumes", "content")
    op.drop_constraint(
        "uq_job_targets_user_id_jd_hash",
        "job_targets",
        type_="unique",
    )
