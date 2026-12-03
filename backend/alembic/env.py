import logging
from logging.config import fileConfig
from pathlib import Path

from alembic import context
from app.config import REPO_ROOT, get_settings
from app.db import Base, create_db_engine, resolve_database_url
from app.models import project as _project_models  # noqa: F401
from app.models import user as _user_models  # noqa: F401

config = context.config

if config.config_file_name is not None and not logging.getLogger().handlers:
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = Base.metadata


def _get_url_and_storage() -> tuple[str, Path]:
    settings = get_settings()
    override_url = config.get_main_option("sqlalchemy.url")
    raw_url = override_url if override_url else settings.database_url
    storage_opt = config.get_main_option("storytoon.storage_dir")
    if storage_opt:
        candidate = Path(storage_opt)
        storage_dir = (
            candidate.resolve()
            if candidate.is_absolute()
            else (REPO_ROOT / candidate).resolve()
        )
    else:
        storage_dir = settings.storage_dir
    return raw_url, storage_dir


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode."""
    raw_url, storage_dir = _get_url_and_storage()
    resolved_url = resolve_database_url(raw_url, storage_dir=storage_dir)
    context.configure(
        url=resolved_url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        render_as_batch=True,
        compare_type=True,
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode."""
    raw_url, storage_dir = _get_url_and_storage()
    connectable = create_db_engine(raw_url, storage_dir=storage_dir)
    try:
        with connectable.connect() as connection:
            context.configure(
                connection=connection,
                target_metadata=target_metadata,
                render_as_batch=True,
                compare_type=True,
            )

            with context.begin_transaction():
                context.run_migrations()
    finally:
        connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
