"""Export the FastAPI OpenAPI schema deterministically to docs/openapi.json."""

from __future__ import annotations

import json
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.config import Settings  # noqa: E402
from app.main import create_app  # noqa: E402

OPENAPI_PATH = REPO_ROOT / "docs" / "openapi.json"


def render_openapi_json() -> str:
    """Build the canonical development OpenAPI document without touching the database."""
    settings = Settings(
        app_env="development",
        database_url="postgresql+psycopg://storytoon:storytoon@localhost:5432/storytoon",
        assets_dir=REPO_ROOT / "assets",
        storage_dir=REPO_ROOT / "storage",
        _env_file=None,
    )
    app = create_app(settings)
    schema = app.openapi()
    return json.dumps(schema, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def write_openapi_json(output_path: Path = OPENAPI_PATH) -> Path:
    """Write the OpenAPI schema as UTF-8 without BOM and LF line endings."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    rendered = render_openapi_json().replace("\r\n", "\n")
    output_path.write_bytes(rendered.encode("utf-8"))
    return output_path


if __name__ == "__main__":
    written = write_openapi_json()
    print(f"Wrote {written}")
