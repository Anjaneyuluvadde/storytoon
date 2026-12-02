import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from app.config import ConfigurationError, Settings, load_settings
from app.health import probe_database, probe_redis
from app.main import create_app


def _test_settings(
    *,
    database_url: str = "postgresql+psycopg://storytoon:storytoon@localhost:5432/storytoon",
    redis_url: str | None = "redis://localhost:6379/0",
) -> Settings:
    return Settings(
        app_env="test",
        database_url=database_url,
        redis_url=redis_url,
        _env_file=None,
    )


def test_health_reports_ok_when_dependencies_reachable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GET /health returns ok for app, database, and redis when reachable."""
    monkeypatch.setattr("app.health.probe_database", lambda _url: "ok")
    monkeypatch.setattr("app.health.probe_redis", lambda _url: "ok")

    client = TestClient(create_app(_test_settings()))
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {
        "app": "ok",
        "database": "ok",
        "redis": "ok",
    }


def test_health_reports_unavailable_when_dependencies_down(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GET /health does not crash and reports unavailable when DB and Redis are down."""
    def _refused(*_args: object, **_kwargs: object) -> object:
        raise OSError("Connection refused")

    monkeypatch.setattr("app.health.socket.create_connection", _refused)

    client = TestClient(create_app(_test_settings()))
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {
        "app": "ok",
        "database": "unavailable",
        "redis": "unavailable",
    }


def test_health_reports_not_configured_for_missing_optional_redis(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GET /health reports not_configured when redis_url is unset."""
    monkeypatch.setattr("app.health.probe_database", lambda _url: "ok")

    client = TestClient(create_app(_test_settings(redis_url=None)))
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {
        "app": "ok",
        "database": "ok",
        "redis": "not_configured",
    }


def test_probe_database_and_redis_with_mock_sockets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Probes handle ok, unreachable, and not_configured states cleanly."""
    assert probe_database(None) == "not_configured"
    assert probe_database("") == "not_configured"
    assert probe_redis(None) == "not_configured"
    assert probe_redis("") == "not_configured"

    mock_conn = MagicMock()
    mock_conn.__enter__.return_value = mock_conn
    mock_conn.recv.return_value = b"+PONG\r\n"
    monkeypatch.setattr("app.health.socket.create_connection", lambda *_a, **_kw: mock_conn)

    assert probe_database("postgresql+psycopg://u:p@localhost:5432/db") == "ok"
    assert probe_redis("redis://localhost:6379/0") == "ok"

    mock_conn.recv.return_value = b"-ERR auth required\r\n"
    assert probe_redis("redis://localhost:6379/0") == "unavailable"


def test_missing_required_env_fails_fast(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Missing DATABASE_URL fails fast with a clear ConfigurationError."""
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.chdir(tmp_path)
    empty_env = tmp_path / ".env"
    empty_env.write_text("", encoding="utf-8")

    with pytest.raises(ConfigurationError) as exc_info:
        load_settings(env_file=empty_env)

    message = str(exc_info.value)
    assert "DATABASE_URL" in message
    assert "Missing or invalid required environment variable" in message


def test_app_startup_fails_fast_without_database_url(tmp_path: Path) -> None:
    """Importing app.main without DATABASE_URL fails fast with exit code != 0."""
    clean_env = {k: v for k, v in os.environ.items() if k != "DATABASE_URL"}
    clean_env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1])

    result = subprocess.run(  # noqa: S603
        [sys.executable, "-c", "import app.main"],
        cwd=tmp_path,
        env=clean_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode != 0
    assert "ConfigurationError" in result.stderr
    assert "DATABASE_URL" in result.stderr


def test_settings_redact_secret_keys() -> None:
    """Secret API keys are never leaked in string representations."""
    settings = Settings(
        app_env="test",
        database_url="postgresql+psycopg://u:p@localhost:5432/db",
        anthropic_api_key="sk-ant-secret-value",
        elevenlabs_api_key="el-secret-value",
        azure_speech_key="az-secret-value",
        _env_file=None,
    )
    rendered = repr(settings)
    assert "sk-ant-secret-value" not in rendered
    assert "el-secret-value" not in rendered
    assert "az-secret-value" not in rendered


def test_settings_reject_invalid_fps() -> None:
    """Invalid FPS values fail validation."""
    with pytest.raises(ValueError):
        Settings(
            app_env="test",
            database_url="postgresql+psycopg://u:p@localhost:5432/db",
            video_fps=0,
            _env_file=None,
        )


def test_settings_resolve_relative_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Relative asset and storage paths resolve cleanly to absolute paths."""
    monkeypatch.chdir(tmp_path)
    settings = Settings(
        app_env="test",
        database_url="postgresql+psycopg://u:p@localhost:5432/db",
        assets_dir=Path("assets"),
        storage_dir=Path("storage"),
        _env_file=None,
    )
    assert settings.assets_dir == (tmp_path / "assets").resolve()
    assert settings.storage_dir == (tmp_path / "storage").resolve()


def test_narrator_voice_config_per_provider_and_language(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Narrator voice settings resolve per provider and language from config/env."""
    monkeypatch.setenv("NARRATOR_VOICE_AZURE_HI", "hi-IN-MadhurNeural")
    monkeypatch.setenv("NARRATOR_VOICE_ELEVENLABS_EN", "custom-el-en-voice")

    settings = _test_settings()
    assert settings.get_narrator_voice("azure", "hi") == "hi-IN-MadhurNeural"
    assert settings.get_narrator_voice("azure", "en") == "en-IN-NeerjaNeural"
    assert settings.get_narrator_voice("elevenlabs", "hi") == "narrator-elevenlabs-hi"
    assert settings.get_narrator_voice("elevenlabs", "en") == "custom-el-en-voice"
