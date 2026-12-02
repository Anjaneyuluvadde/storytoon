from collections.abc import Iterator
from functools import lru_cache
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import REPO_ROOT, Settings


class Base(DeclarativeBase):
    """Declarative base for portable StoryToon SQLAlchemy models."""


def resolve_database_url(database_url: str, storage_dir: Path | None = None) -> str:
    """Validate database_url and ensure any SQLite file path stays safely inside storage/."""
    raw = database_url.strip()
    if not raw:
        raise ValueError("DATABASE_URL must not be empty.")

    url = make_url(raw)
    if not url.drivername.startswith("sqlite"):
        return raw

    db_path_raw = (url.database or "").strip()
    if not db_path_raw or db_path_raw == ":memory:":
        raise ValueError("SQLite DATABASE_URL must reference a file path inside storage/.")
    if "%2e" in db_path_raw.lower() or ".." in Path(db_path_raw).parts:
        raise ValueError("SQLite database path must not contain traversal segments.")

    candidate = Path(db_path_raw)
    resolved = candidate.resolve() if candidate.is_absolute() else (REPO_ROOT / candidate).resolve()

    allowed_roots = [(REPO_ROOT / "storage").resolve()]
    if storage_dir is not None:
        allowed_roots.append(storage_dir.resolve())

    if not any(resolved.is_relative_to(root) for root in allowed_roots):
        raise ValueError(
            f"SQLite database path '{resolved}' must reside inside storage/."
        )

    resolved.parent.mkdir(parents=True, exist_ok=True)
    return f"sqlite:///{resolved.as_posix()}"


def _configure_sqlite_connection(dbapi_connection: Any, _connection_record: Any) -> None:
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA busy_timeout=5000")
    finally:
        cursor.close()


def create_db_engine(
    database_url: str,
    storage_dir: Path | None = None,
    *,
    connect_timeout_sec: int | None = None,
) -> Engine:
    """Create a configured SQLAlchemy Engine for the given database URL."""
    resolved_url = resolve_database_url(database_url, storage_dir=storage_dir)
    parsed = make_url(resolved_url)

    if parsed.drivername.startswith("sqlite"):
        engine = create_engine(
            resolved_url,
            connect_args={"check_same_thread": False},
            pool_pre_ping=True,
        )
        event.listen(engine, "connect", _configure_sqlite_connection)
        return engine

    connect_args: dict[str, Any] = {}
    if connect_timeout_sec is not None and "connect_timeout" not in parsed.query:
        connect_args["connect_timeout"] = connect_timeout_sec

    return create_engine(
        resolved_url,
        connect_args=connect_args,
        pool_pre_ping=True,
    )


@lru_cache(maxsize=8)
def _cached_engine(resolved_url: str, storage_dir_str: str) -> Engine:
    return create_db_engine(resolved_url, storage_dir=Path(storage_dir_str))


def get_engine(settings: Settings) -> Engine:
    """Return a cached SQLAlchemy Engine for the configured application settings."""
    resolved_storage = settings.storage_dir.resolve()
    resolved_url = resolve_database_url(settings.database_url, storage_dir=resolved_storage)
    return _cached_engine(resolved_url, str(resolved_storage))


def get_session_factory(settings: Settings) -> sessionmaker[Session]:
    """Return a sessionmaker bound to the configured application engine."""
    return sessionmaker(
        bind=get_engine(settings),
        autoflush=False,
        expire_on_commit=False,
    )


def get_db_session(settings: Settings) -> Iterator[Session]:
    """Yield a transactional SQLAlchemy Session and close it after use."""
    factory = get_session_factory(settings)
    with factory() as session:
        yield session


def ping_database(
    database_url: str,
    storage_dir: Path | None = None,
    *,
    timeout_sec: float = 1.0,
) -> bool:
    """Execute SELECT 1 via SQLAlchemy and return True if the database is reachable."""
    engine: Engine | None = None
    try:
        engine = create_db_engine(
            database_url,
            storage_dir=storage_dir,
            connect_timeout_sec=max(1, int(timeout_sec)),
        )
        with engine.connect() as conn:
            result = conn.execute(text("SELECT 1")).scalar_one()
            return bool(result == 1)
    except (SQLAlchemyError, ValueError, OSError):
        return False
    finally:
        if engine is not None:
            engine.dispose()
