"""add users table, project owner FK, and unified pipeline job fields

Revision ID: 0004_add_users_and_project_owner
Revises: 0003_add_project_render_fields
Create Date: 2026-12-03 17:00:00.000000+00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0004_add_users_and_project_owner"
down_revision: str | Sequence[str] | None = "0003_add_project_render_fields"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("email", sa.String(length=254), nullable=False),
        sa.Column("password_hash", sa.String(length=512), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_users_email", "users", ["email"], unique=True)

    # Clear pre-auth unowned dev projects (dev data only) before adding NOT NULL user_id FK.
    op.execute(sa.text("DELETE FROM projects"))

    with op.batch_alter_table("projects") as batch_op:
        batch_op.add_column(sa.Column("user_id", sa.Uuid(as_uuid=True), nullable=False))
        batch_op.add_column(sa.Column("job_type", sa.String(length=32), nullable=True))
        batch_op.add_column(sa.Column("job_stage", sa.String(length=32), nullable=True))
        batch_op.add_column(
            sa.Column("job_percent", sa.Integer(), nullable=False, server_default="0")
        )
        batch_op.add_column(sa.Column("job_error", sa.Text(), nullable=True))
        batch_op.add_column(sa.Column("celery_task_id", sa.String(length=128), nullable=True))
        batch_op.create_foreign_key(
            "fk_projects_user_id_users",
            "users",
            ["user_id"],
            ["id"],
            ondelete="CASCADE",
        )
    op.create_index("ix_projects_user_id", "projects", ["user_id"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_projects_user_id", table_name="projects")
    with op.batch_alter_table("projects") as batch_op:
        batch_op.drop_constraint("fk_projects_user_id_users", type_="foreignkey")
        batch_op.drop_column("celery_task_id")
        batch_op.drop_column("job_error")
        batch_op.drop_column("job_percent")
        batch_op.drop_column("job_stage")
        batch_op.drop_column("job_type")
        batch_op.drop_column("user_id")

    op.drop_index("ix_users_email", table_name="users")
    op.drop_table("users")
