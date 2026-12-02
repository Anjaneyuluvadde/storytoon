"""Export the Scene JSON Contract schema to docs/scene.schema.json."""

from __future__ import annotations

import json
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.schemas.scene import SceneDocument  # noqa: E402

SCHEMA_PATH = REPO_ROOT / "docs" / "scene.schema.json"


def render_scene_schema_json() -> str:
    """Render SceneDocument JSON Schema deterministically with sorted keys and LF endings."""
    schema = SceneDocument.model_json_schema()
    return json.dumps(schema, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def write_scene_schema(output_path: Path = SCHEMA_PATH) -> Path:
    """Write the JSON Schema as UTF-8 without BOM and LF line endings."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    rendered = render_scene_schema_json().replace("\r\n", "\n")
    output_path.write_bytes(rendered.encode("utf-8"))
    return output_path


if __name__ == "__main__":
    written = write_scene_schema()
    print(f"Wrote {written}")
