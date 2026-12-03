import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from app.config import REPO_ROOT, ConfigurationError, Settings, load_settings
from app.db import ping_database, resolve_database_url
from app.health import probe_database, probe_redis
from app.main import create_app


def _test_settings(
    *,
    database_url: str = "postgresql+psycopg://storytoon:storytoon@localhost:5432/storytoon",
    redis_url: str | None = "redis://localhost:6379/0",
    storage_dir: Path | None = None,
) -> Settings:
    if storage_dir is not None:
        return Settings(
            app_env="test",
            database_url=database_url,
            redis_url=redis_url,
            storage_dir=storage_dir,
            _env_file=None,
        )
    return Settings(
        app_env="test",
        database_url=database_url,
        redis_url=redis_url,
        _env_file=None,
    )


def test_health_reports_ok_when_dependencies_reachable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GET /health returns ok for app, database (via real SELECT 1), and redis when reachable."""
    db_url = f"sqlite:///{(tmp_path / 'health.db').as_posix()}"
    monkeypatch.setattr("app.health.probe_redis", lambda _url: "ok")

    client = TestClient(create_app(_test_settings(database_url=db_url, storage_dir=tmp_path)))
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

    client = TestClient(
        create_app(
            _test_settings(
                database_url="postgresql+psycopg://storytoon:storytoon@127.0.0.1:59999/storytoon"
            )
        )
    )
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {
        "app": "ok",
        "database": "unavailable",
        "redis": "unavailable",
    }


def test_health_reports_not_configured_for_missing_optional_redis(
    tmp_path: Path,
) -> None:
    """GET /health reports not_configured when redis_url is unset."""
    db_url = f"sqlite:///{(tmp_path / 'health_noredis.db').as_posix()}"

    client = TestClient(
        create_app(_test_settings(database_url=db_url, redis_url=None, storage_dir=tmp_path))
    )
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {
        "app": "ok",
        "database": "ok",
        "redis": "not_configured",
    }


def test_probe_database_uses_sqlalchemy_select_1_and_redis_mock_sockets(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Probes execute real SELECT 1 for DB and handle unreachable/not_configured cleanly."""
    assert probe_database(None) == "not_configured"
    assert probe_database("") == "not_configured"
    assert probe_redis(None) == "not_configured"
    assert probe_redis("") == "not_configured"

    db_url = f"sqlite:///{(tmp_path / 'probe.db').as_posix()}"
    assert ping_database(db_url, storage_dir=tmp_path) is True
    assert probe_database(db_url, storage_dir=tmp_path) == "ok"
    assert (
        probe_database("postgresql+psycopg://u:p@127.0.0.1:59999/db", timeout_sec=1.0)
        == "unavailable"
    )

    mock_conn = MagicMock()
    mock_conn.__enter__.return_value = mock_conn
    mock_conn.recv.return_value = b"+PONG\r\n"
    monkeypatch.setattr("app.health.socket.create_connection", lambda *_a, **_kw: mock_conn)

    assert probe_redis("redis://localhost:6379/0") == "ok"

    mock_conn.recv.return_value = b"-ERR auth required\r\n"
    assert probe_redis("redis://localhost:6379/0") == "unavailable"


def test_resolve_database_url_constrains_local_db_inside_storage(tmp_path: Path) -> None:
    """Local file DB paths resolve inside storage/ and reject traversal or outside paths."""
    resolved = resolve_database_url("sqlite:///./storage/dev.db")
    assert resolved.endswith("/storage/dev.db")

    for bad_url in (
        "sqlite:///:memory:",
        "sqlite:///./storage/../escape.db",
        "sqlite:///./storage/%2e%2e/escape.db",
        f"sqlite:///{(tmp_path / 'outside.db').as_posix()}",
    ):
        with pytest.raises(ValueError):
            resolve_database_url(bad_url)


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
    # Override any local repo-root .env so the subprocess has an empty DATABASE_URL.
    clean_env["DATABASE_URL"] = ""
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
        gemini_api_key="AIzaSyFakeGeminiSecretValue1234567890",
        anthropic_api_key="sk-ant-secret-value",
        elevenlabs_api_key="el-secret-value",
        azure_speech_key="az-secret-value",
        _env_file=None,
    )
    rendered = repr(settings)
    assert "AIzaSyFakeGeminiSecretValue1234567890" not in rendered
    assert "sk-ant-secret-value" not in rendered
    assert "el-secret-value" not in rendered
    assert "az-secret-value" not in rendered


def test_settings_llm_provider_and_model_defaults(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """LLM_PROVIDER and LLM_MODEL load from environment with provider-appropriate defaults."""
    monkeypatch.delenv("LLM_PROVIDER", raising=False)
    monkeypatch.delenv("LLM_MODEL", raising=False)

    gemini_default = Settings(
        app_env="test",
        database_url="postgresql+psycopg://u:p@localhost:5432/db",
        _env_file=None,
    )
    assert gemini_default.llm_provider == "gemini"
    assert gemini_default.llm_model == "gemini-3.8-flash"
    assert gemini_default.llm_max_output_tokens == 16000
    assert gemini_default.llm_thinking_level == "low"
    assert gemini_default.llm_transient_max_attempts == 3

    anthropic_default = Settings(
        app_env="test",
        database_url="postgresql+psycopg://u:p@localhost:5432/db",
        llm_provider="anthropic",
        _env_file=None,
    )
    assert anthropic_default.llm_provider == "anthropic"
    assert anthropic_default.llm_model == "claude-sonnet-5-5"

    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setenv("LLM_MODEL", "gemini-4-hydrogen")
    monkeypatch.setenv("LLM_MAX_OUTPUT_TOKENS", "24000")
    monkeypatch.setenv("LLM_THINKING_LEVEL", "high")
    monkeypatch.setenv("LLM_TRANSIENT_MAX_ATTEMPTS", "2")
    from_env = Settings(
        app_env="test",
        database_url="postgresql+psycopg://u:p@localhost:5432/db",
        _env_file=None,
    )
    assert from_env.llm_provider == "gemini"
    assert from_env.llm_model == "gemini-4-hydrogen"
    assert from_env.llm_max_output_tokens == 24000
    assert from_env.llm_thinking_level == "high"
    assert from_env.llm_transient_max_attempts == 2
    assert from_env.tts_provider == "fake"
    assert from_env.max_tts_characters_per_project == 20000

    for invalid_level in ("minimal", "xhigh", "none", ""):
        monkeypatch.setenv("LLM_THINKING_LEVEL", invalid_level)
        with pytest.raises(ConfigurationError, match="LLM_THINKING_LEVEL"):
            load_settings(env_file=Path("nonexistent.env"))


def test_settings_tts_validation_rejects_hostile_region_and_voice_ids() -> None:
    """AZURE_SPEECH_REGION and narrator voice IDs reject unsafe or hostile values."""
    for bad_region in ("", "CentralIndia", "eastus.evil.com", "central/india", "east us"):
        with pytest.raises(ValueError):
            Settings(
                app_env="test",
                database_url="postgresql+psycopg://u:p@localhost:5432/db",
                azure_speech_region=bad_region,
                _env_file=None,
            )

    for bad_voice in ("", "../admin", "voice\"onload=1", "hi IN voice"):
        with pytest.raises(ValueError):
            Settings(
                app_env="test",
                database_url="postgresql+psycopg://u:p@localhost:5432/db",
                narrator_voice_azure_hi=bad_voice,
                _env_file=None,
            )


def test_settings_reject_invalid_fps() -> None:
    """VIDEO_FPS accepts only 24, 25, 30, 50, 60 and rejects all other values."""
    for valid_fps in (24, 25, 30, 50, 60):
        ok = Settings(
            app_env="test",
            database_url="postgresql+psycopg://u:p@localhost:5432/db",
            video_fps=valid_fps,
            _env_file=None,
        )
        assert ok.video_fps == valid_fps

    for bad_fps in (0, 15, 29, 29.97, 120):
        with pytest.raises(ValueError):
            Settings(
                app_env="test",
                database_url="postgresql+psycopg://u:p@localhost:5432/db",
                video_fps=bad_fps,
                _env_file=None,
            )


def test_settings_resolve_relative_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Relative asset and storage paths resolve against REPO_ROOT regardless of cwd."""
    monkeypatch.chdir(tmp_path)
    settings = Settings(
        app_env="test",
        database_url="postgresql+psycopg://u:p@localhost:5432/db",
        assets_dir=Path("./assets"),
        storage_dir=Path("./storage"),
        _env_file=None,
    )
    assert settings.assets_dir == (REPO_ROOT / "assets").resolve()
    assert settings.storage_dir == (REPO_ROOT / "storage").resolve()
    assert settings.render_cooldown_sec == 5.0


def test_app_lifespan_starts_from_repo_root_and_backend_after_alembic_upgrade(
    tmp_path: Path,
) -> None:
    """app.main lifespan starts cleanly from both REPO_ROOT and backend/ on a fresh migrated DB."""
    backend_dir = REPO_ROOT / "backend"
    storage_dir = tmp_path / "storage"
    storage_dir.mkdir(parents=True, exist_ok=True)
    db_url = f"sqlite:///{(storage_dir / 'lifespan_startup.db').as_posix()}"

    env = {
        k: v
        for k, v in os.environ.items()
        if k not in ("ASSETS_DIR", "STORAGE_DIR", "DATABASE_URL")
    }
    env["APP_ENV"] = "test"
    env["ASSETS_DIR"] = "./assets"
    env["STORAGE_DIR"] = str(storage_dir)
    env["DATABASE_URL"] = db_url
    env["PYTHONPATH"] = str(backend_dir)

    mig_res = subprocess.run(  # noqa: S603
        [sys.executable, "-m", "alembic", "-c", "backend/alembic.ini", "upgrade", "head"],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert mig_res.returncode == 0, f"Alembic upgrade failed: {mig_res.stderr}"

    startup_code = "\n".join(
        [
            "from fastapi.testclient import TestClient",
            "from app.main import app",
            "with TestClient(app, headers={'X-Requested-With': 'StoryToon'}) as client:",
            "    h = client.get('/health')",
            "    assert h.status_code == 200 and h.json()['database'] == 'ok', h.text",
            "    creds = {'email': 'boot@example.com', 'password': 'strong-password-123'}",
            "    reg = client.post('/auth/register', json=creds)",
            "    assert reg.status_code in (201, 409), reg.text",
            "    if reg.status_code == 409:",
            "        assert client.post('/auth/login', json=creds).status_code == 200",
            "    c = client.get('/characters')",
            "    assert c.status_code == 200 and len(c.json()) >= 2, c.text",
        ]
    )
    for workdir in (REPO_ROOT, backend_dir):
        res = subprocess.run(  # noqa: S603
            [sys.executable, "-c", startup_code],
            cwd=workdir,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert res.returncode == 0, (
            f"App lifespan startup failed from {workdir}:\n"
            f"STDOUT: {res.stdout}\nSTDERR: {res.stderr}"
        )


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
