"""add voice_status column to projects

Revision ID: 0002_add_project_voice_status
Revises: 0001_create_projects_table
Create Date: 2026-12-02 17:35:00.000000+00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0002_add_project_voice_status"
down_revision: str | Sequence[str] | None = "0001_create_projects_table"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "projects",
        sa.Column("voice_status", sa.String(length=32), nullable=True),
    )


def downgrade() -> None:
    with op.batch_alter_table("projects") as batch_op:
        batch_op.drop_column("voice_status")
