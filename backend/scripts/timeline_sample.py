"""Offline end-to-end timeline build for the Hindi sample using FakeTTSProvider."""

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
from app.services.timeline import build_timeline  # noqa: E402
from app.services.tts import FakeTTSProvider  # noqa: E402
from app.services.voicer import voice_project_scenes  # noqa: E402
from scripts.evaluate_analyzer import _MockLLMProvider  # noqa: E402


def main() -> int:
    """Analyze, voice (fake), and build timeline.json for samples/hindi_noodle_cart.txt."""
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
    timeline = build_timeline(
        voiced.document,
        library,
        settings,
        voice_status="voiced",
    )

    print(
        f"TIMELINE_SUMMARY: version={timeline.version} fps={timeline.fps} "
        f"size={timeline.width}x{timeline.height} scenes={len(timeline.scenes)} "
        f"total_frames={timeline.total_frames} source_hash={timeline.source_hash}"
    )
    print("FRAME_TABLE:")
    print(
        "kind   | scene | line | speaker  | start_frame | end_frame | duration_frames | scope"
    )
    print(
        "-------+-------+------+----------+-------------+-----------+-----------------+------------"
    )
    for scene in timeline.scenes:
        print(
            f"scene  | {scene.id:<5} | -    | -        | "
            f"{scene.start_frame:<11} | {scene.end_frame:<9} | "
            f"{scene.duration_frames:<15} | global"
        )
        for idx, line in enumerate(scene.lines, start=1):
            print(
                f"line   | {scene.id:<5} | {idx:<4} | {line.speaker:<8} | "
                f"{line.start_frame:<11} | {line.end_frame:<9} | "
                f"{line.duration_frames:<15} | scene-local"
            )
    print("TIMELINE_JSON:")
    print(json.dumps(timeline.model_dump(mode="json"), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
