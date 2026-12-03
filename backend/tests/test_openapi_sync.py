import secrets
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import REPO_ROOT, Settings
from app.main import create_app
from scripts.export_openapi import OPENAPI_PATH, render_openapi_json


def test_docs_openapi_json_is_in_sync() -> None:
    """Fail if FastAPI routes/schemas drifted from committed docs/openapi.json."""
    assert OPENAPI_PATH.is_file(), "docs/openapi.json is missing; run scripts/export_openapi.py."
    disk_text = OPENAPI_PATH.read_bytes().decode("utf-8")
    expected_text = render_openapi_json().replace("\r\n", "\n")
    assert disk_text == expected_text, (
        "docs/openapi.json is out of sync with backend routes/schemas. "
        "Run backend/.venv/Scripts/python.exe backend/scripts/export_openapi.py."
    )


def test_music_and_sfx_endpoints_require_auth_and_return_relative_urls(tmp_path: Path) -> None:
    """GET /music and GET /sfx return manifest items with /media/assets/... URLs."""
    storage_dir = tmp_path / "storage"
    for sub in ("audio", "timelines", "scenes", "output"):
        (storage_dir / sub).mkdir(parents=True, exist_ok=True)
    settings = Settings(
        app_env="test",
        database_url=f"sqlite:///{(storage_dir / 'assets_meta.db').as_posix()}",
        assets_dir=REPO_ROOT / "assets",
        storage_dir=storage_dir,
        jwt_secret_key=secrets.token_urlsafe(48),
        _env_file=None,
    )
    from alembic.config import Config

    from alembic import command

    backend_dir = Path(__file__).resolve().parents[1]
    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    cfg.set_main_option("sqlalchemy.url", settings.database_url)
    cfg.set_main_option("storytoon.storage_dir", str(settings.storage_dir))
    command.upgrade(cfg, "head")

    with TestClient(create_app(settings)) as client:
        assert client.get("/music").status_code == 401
        assert client.get("/sfx").status_code == 401

        reg = client.post(
            "/auth/register",
            json={"email": "assets@example.com", "password": "strongpassword123"},
            headers={"X-Requested-With": "XMLHttpRequest"},
        )
        assert reg.status_code == 201

        music_resp = client.get("/music")
        assert music_resp.status_code == 200
        music_items = music_resp.json()
        assert len(music_items) >= 1
        assert all(item["url"].startswith("/media/assets/music/") for item in music_items)

        sfx_resp = client.get("/sfx")
        assert sfx_resp.status_code == 200
        sfx_items = sfx_resp.json()
        assert len(sfx_items) >= 1
        assert all(item["url"].startswith("/media/assets/sfx/") for item in sfx_items)
