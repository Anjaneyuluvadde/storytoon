import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    DateTime,
    Dialect,
    ForeignKey,
    Integer,
    String,
    Text,
    TypeDecorator,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


def utc_now() -> datetime:
    """Return the current timezone-aware UTC timestamp."""
    return datetime.now(UTC)


class UTCDateTime(TypeDecorator[datetime]):
    """Portable timezone-aware DateTime normalized to UTC across database backends."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(
        self, value: datetime | None, dialect: Dialect
    ) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)

    def process_result_value(
        self, value: datetime | None, dialect: Dialect
    ) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)


class Project(Base):
    """Persisted StoryToon script project and its analyzed Scene JSON."""

    __tablename__ = "projects"

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", name="fk_projects_user_id_users", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    script: Mapped[str] = mapped_column(Text, nullable=False)
    language: Mapped[str] = mapped_column(String(16), nullable=False, default="auto")
    selected_characters: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="draft")
    voice_status: Mapped[str | None] = mapped_column(String(32), nullable=True, default=None)
    render_status: Mapped[str | None] = mapped_column(String(32), nullable=True, default=None)
    render_quality: Mapped[str | None] = mapped_column(String(16), nullable=True, default=None)
    render_scenes_done: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    render_scenes_total: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    render_output_key: Mapped[str | None] = mapped_column(String(255), nullable=True, default=None)
    render_timeline_hash: Mapped[str | None] = mapped_column(
        String(64), nullable=True, default=None
    )
    render_error: Mapped[str | None] = mapped_column(Text, nullable=True, default=None)
    render_pid: Mapped[int | None] = mapped_column(Integer, nullable=True, default=None)
    job_type: Mapped[str | None] = mapped_column(String(32), nullable=True, default=None)
    job_stage: Mapped[str | None] = mapped_column(String(32), nullable=True, default=None)
    job_percent: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    job_error: Mapped[str | None] = mapped_column(Text, nullable=True, default=None)
    celery_task_id: Mapped[str | None] = mapped_column(String(128), nullable=True, default=None)
    scene_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    timeline_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    warnings: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, nullable=False, default=utc_now, onupdate=utc_now
    )
