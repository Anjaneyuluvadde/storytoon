"""add render pipeline fields to projects

Revision ID: 0003_add_project_render_fields
Revises: 0002_add_project_voice_status
Create Date: 2026-12-03 13:00:00.000000+00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0003_add_project_render_fields"
down_revision: str | Sequence[str] | None = "0002_add_project_voice_status"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("projects", sa.Column("render_status", sa.String(length=32), nullable=True))
    op.add_column("projects", sa.Column("render_quality", sa.String(length=16), nullable=True))
    op.add_column(
        "projects",
        sa.Column("render_scenes_done", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "projects",
        sa.Column("render_scenes_total", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "projects", sa.Column("render_output_key", sa.String(length=255), nullable=True)
    )
    op.add_column(
        "projects", sa.Column("render_timeline_hash", sa.String(length=64), nullable=True)
    )
    op.add_column("projects", sa.Column("render_error", sa.Text(), nullable=True))
    op.add_column("projects", sa.Column("render_pid", sa.Integer(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("projects") as batch_op:
        batch_op.drop_column("render_pid")
        batch_op.drop_column("render_error")
        batch_op.drop_column("render_timeline_hash")
        batch_op.drop_column("render_output_key")
        batch_op.drop_column("render_scenes_total")
        batch_op.drop_column("render_scenes_done")
        batch_op.drop_column("render_quality")
        batch_op.drop_column("render_status")
