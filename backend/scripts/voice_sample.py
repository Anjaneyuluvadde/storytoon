"""Offline end-to-end voicing check for the Hindi sample using FakeTTSProvider."""

from __future__ import annotations

import json
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.config import Settings  # noqa: E402
from app.services.analyzer import analyze_script  # noqa: E402
from app.services.asset_library import AssetLibrary  # noqa: E402
from app.services.tts import FakeTTSProvider  # noqa: E402
from app.services.voicer import voice_project_scenes  # noqa: E402
from scripts.evaluate_analyzer import _MockLLMProvider  # noqa: E402


def main() -> int:
    """Analyze and voice samples/hindi_noodle_cart.txt offline using FakeTTSProvider."""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    hindi_path = REPO_ROOT / "samples" / "hindi_noodle_cart.txt"
    script_text = hindi_path.read_text(encoding="utf-8")

    library = AssetLibrary.load(REPO_ROOT / "assets")
    settings = Settings(
        app_env="test",
        database_url="sqlite:///./storage/dev.db",
        assets_dir=REPO_ROOT / "assets",
        storage_dir=REPO_ROOT / "storage",
        tts_provider="fake",
        _env_file=None,
    )

    analyzed = analyze_script(
        script=script_text,
        selected_characters=["ramu", "sita"],
        language="hi",
        library=library,
        settings=settings,
        provider=_MockLLMProvider(),
    )
    fake_tts = FakeTTSProvider(storage_dir=settings.storage_dir)
    voiced = voice_project_scenes(
        scene_json=analyzed.document.model_dump(mode="json"),
        project_language="hi",
        library=library,
        settings=settings,
        provider=fake_tts,
        project_id="sample_hindi_noodle_cart",
    )

    scene_payload = voiced.document.model_dump(mode="json")
    print(
        f"STATUS=voiced scenes={len(voiced.document.scenes)} "
        f"synthesized={voiced.synthesized_count} cached={voiced.cached_count} "
        f"total_chars={voiced.total_characters}"
    )
    for scene in voiced.document.scenes:
        for idx, line in enumerate(scene.dialogue, start=1):
            print(
                f"scene={scene.id} line={idx} speaker={line.speaker} "
                f"audio_path={line.audio_path} duration_sec={line.duration_sec}"
            )
    print("SCENE_JSON:")
    print(json.dumps(scene_payload, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
