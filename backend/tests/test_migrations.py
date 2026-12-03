import uuid
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

from alembic.config import Config
from sqlalchemy import inspect
from sqlalchemy.orm import Session

from alembic import command
from app.config import Settings
from app.db import create_db_engine
from app.models.project import Project


def _alembic_config(db_url: str, storage_dir: Path) -> Config:
    backend_dir = Path(__file__).resolve().parents[1]
    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    cfg.set_main_option("storytoon.storage_dir", str(storage_dir))
    return cfg


def test_alembic_upgrade_head_and_downgrade_base(tmp_path: Path) -> None:
    """Alembic upgrade head creates projects table and downgrade base removes it cleanly."""
    db_url = f"sqlite:///{(tmp_path / 'mig_test.db').as_posix()}"
    cfg = _alembic_config(db_url, tmp_path)

    command.upgrade(cfg, "head")
    engine = create_db_engine(db_url, storage_dir=tmp_path)
    try:
        inspector = inspect(engine)
        assert "projects" in inspector.get_table_names()
        col_names = {col["name"] for col in inspector.get_columns("projects")}
        assert {
            "id",
            "title",
            "script",
            "language",
            "selected_characters",
            "status",
            "voice_status",
            "render_status",
            "render_quality",
            "render_scenes_done",
            "render_scenes_total",
            "render_output_key",
            "render_timeline_hash",
            "render_error",
            "render_pid",
            "scene_json",
            "timeline_json",
            "warnings",
            "error_message",
            "created_at",
            "updated_at",
        } <= col_names
    finally:
        engine.dispose()

    command.downgrade(cfg, "0002_add_project_voice_status")
    engine = create_db_engine(db_url, storage_dir=tmp_path)
    try:
        inspector = inspect(engine)
        col_names_v2 = {col["name"] for col in inspector.get_columns("projects")}
        assert "voice_status" in col_names_v2
        assert "render_status" not in col_names_v2
        assert "render_pid" not in col_names_v2
    finally:
        engine.dispose()

    command.downgrade(cfg, "0001_create_projects_table")
    engine = create_db_engine(db_url, storage_dir=tmp_path)
    try:
        inspector = inspect(engine)
        assert "projects" in inspector.get_table_names()
        col_names_v1 = {col["name"] for col in inspector.get_columns("projects")}
        assert "voice_status" not in col_names_v1
    finally:
        engine.dispose()

    command.downgrade(cfg, "base")
    engine = create_db_engine(db_url, storage_dir=tmp_path)
    try:
        inspector = inspect(engine)
        assert "projects" not in inspector.get_table_names()
    finally:
        engine.dispose()

    command.upgrade(cfg, "head")
    engine = create_db_engine(db_url, storage_dir=tmp_path)
    try:
        inspector = inspect(engine)
        assert "projects" in inspector.get_table_names()
    finally:
        engine.dispose()


def test_project_timestamps_round_trip_as_utc(tmp_path: Path) -> None:
    """Project created_at and updated_at persist and read back as timezone-aware UTC."""
    db_url = f"sqlite:///{(tmp_path / 'utc_test.db').as_posix()}"
    cfg = _alembic_config(db_url, tmp_path)
    command.upgrade(cfg, "head")

    _ = Settings(app_env="test", database_url=db_url, storage_dir=tmp_path, _env_file=None)
    ist = timezone(timedelta(hours=5, minutes=30))
    local_ts = datetime(2026, 12, 2, 15, 30, 0, tzinfo=ist)
    expected_utc = local_ts.astimezone(UTC)
    project_id = uuid.uuid4()

    engine = create_db_engine(db_url, storage_dir=tmp_path)
    try:
        with Session(engine) as session:
            session.add(
                Project(
                    id=project_id,
                    title="UTC Check",
                    script="Ramu walks down the road.",
                    language="en",
                    selected_characters=["ramu"],
                    status="draft",
                    voice_status="voiced",
                    warnings=[],
                    created_at=local_ts,
                    updated_at=local_ts,
                )
            )
            session.commit()

        with Session(engine) as session:
            loaded = session.get(Project, project_id)
            assert loaded is not None
            assert loaded.voice_status == "voiced"
            assert loaded.created_at.tzinfo == UTC
            assert loaded.updated_at.tzinfo == UTC
            assert loaded.created_at == expected_utc
            assert loaded.updated_at == expected_utc
    finally:
        engine.dispose()
