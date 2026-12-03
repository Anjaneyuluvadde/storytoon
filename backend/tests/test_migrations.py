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
from app.models.user import User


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
        assert "users" in inspector.get_table_names()
        user_cols = {col["name"] for col in inspector.get_columns("users")}
        assert {"id", "email", "password_hash", "created_at"} <= user_cols

        assert "projects" in inspector.get_table_names()
        col_names = {col["name"] for col in inspector.get_columns("projects")}
        assert {
            "id",
            "user_id",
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
            "job_type",
            "job_stage",
            "job_percent",
            "job_error",
            "celery_task_id",
            "scene_json",
            "timeline_json",
            "warnings",
            "error_message",
            "created_at",
            "updated_at",
        } <= col_names
    finally:
        engine.dispose()

    command.downgrade(cfg, "0003_add_project_render_fields")
    engine = create_db_engine(db_url, storage_dir=tmp_path)
    try:
        inspector = inspect(engine)
        assert "users" not in inspector.get_table_names()
        col_names_v3 = {col["name"] for col in inspector.get_columns("projects")}
        assert "user_id" not in col_names_v3
        assert "job_stage" not in col_names_v3
        assert "render_status" in col_names_v3
    finally:
        engine.dispose()

    # Insert an unowned pre-auth dev project at revision 0003; upgrading to 0004 deletes it cleanly.
    engine = create_db_engine(db_url, storage_dir=tmp_path)
    try:
        from sqlalchemy import text

        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO projects "
                    "(id, title, script, language, selected_characters, "
                    "status, warnings, created_at, updated_at) "
                    "VALUES (:id, 'Dev', 'Script', 'en', '[]', "
                    "'draft', '[]', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')"
                ),
                {"id": uuid.uuid4().hex},
            )
    finally:
        engine.dispose()

    command.upgrade(cfg, "head")
    engine = create_db_engine(db_url, storage_dir=tmp_path)
    try:
        from sqlalchemy import text

        with engine.connect() as conn:
            count = conn.execute(text("SELECT COUNT(*) FROM projects")).scalar_one()
            assert count == 0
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
    user_id = uuid.uuid4()

    engine = create_db_engine(db_url, storage_dir=tmp_path)
    try:
        with Session(engine) as session:
            session.add(
                User(
                    id=user_id,
                    email="utc@example.com",
                    password_hash="argon2-test-placeholder",  # noqa: S106
                    created_at=local_ts,
                )
            )
            session.flush()
            session.add(
                Project(
                    id=project_id,
                    user_id=user_id,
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
