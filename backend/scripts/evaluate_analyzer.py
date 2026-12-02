"""Evaluate the StoryToon script analyzer across all scripts in samples/."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.config import Settings  # noqa: E402
from app.schemas.projects import ProjectLanguage  # noqa: E402
from app.services.analyzer import analyze_script  # noqa: E402
from app.services.asset_library import AssetLibrary  # noqa: E402
from app.services.llm import LLMProvider, LLMResponse  # noqa: E402

SAMPLES_DIR = REPO_ROOT / "samples"


class _MockLLMProvider:
    provider_name = "mock"

    def generate(
        self,
        system: str,
        user: str,
        max_tokens: int,
        timeout_sec: float,
    ) -> LLMResponse:
        _ = (system, max_tokens, timeout_sec)
        is_hindi = "सुबह की हल्की धूप" in user or "रामू" in user

        if is_hindi:
            payload = {
                "title": "नूडल्स की गाड़ी",
                "scenes": [
                    {
                        "id": 1,
                        "background": "village_road_day",
                        "time_of_day": "day",
                        "camera": "slow_zoom_in",
                        "music": "light_village",
                        "sfx": ["birds"],
                        "characters": [
                            {
                                "id": "ramu",
                                "position": "left",
                                "pose": "standing",
                                "expression": "happy",
                            },
                            {
                                "id": "sita",
                                "position": "right",
                                "pose": "back_view",
                                "expression": "neutral",
                            },
                        ],
                        "dialogue": [
                            {
                                "speaker": "narrator",
                                "text": "सुबह की हल्की धूप में गाँव की कच्ची सड़क पर चिड़ियाँ चहचहा रही थीं।",
                                "emotion": "neutral",
                            },
                            {
                                "speaker": "ramu",
                                "text": "सुप्रभात सीता! आज मौसम बहुत सुहावना है।",
                                "emotion": "happy",
                                "action": "pointing",
                            },
                            {
                                "speaker": "sita",
                                "text": "हाँ रामू, बिल्कुल!",
                                "emotion": "happy",
                            },
                        ],
                    },
                    {
                        "id": 2,
                        "background": "shop_interior",
                        "time_of_day": "indoor",
                        "camera": "static",
                        "music": "light_village",
                        "sfx": ["door_knock"],
                        "characters": [
                            {
                                "id": "ramu",
                                "position": "left",
                                "pose": "pointing",
                                "expression": "surprised",
                            },
                            {
                                "id": "sita",
                                "position": "right",
                                "pose": "standing",
                                "expression": "neutral",
                            },
                        ],
                        "dialogue": [
                            {
                                "speaker": "ramu",
                                "text": "अरे देखो, किसी ने दरवाज़ा खटखटाया है!",
                                "emotion": "surprised",
                                "action": "pointing",
                            }
                        ],
                    },
                ],
            }
        else:
            payload = {
                "title": "Evening Tea and Noodles",
                "scenes": [
                    {
                        "id": 1,
                        "background": "village_road_day",
                        "time_of_day": "day",
                        "camera": "pan_right",
                        "music": "light_village",
                        "sfx": ["birds"],
                        "characters": [
                            {
                                "id": "ramu",
                                "position": "left",
                                "pose": "standing",
                                "expression": "happy",
                            },
                            {
                                "id": "sita",
                                "position": "right",
                                "pose": "walking",
                                "expression": "happy",
                            },
                        ],
                        "dialogue": [
                            {
                                "speaker": "ramu",
                                "text": "Good morning, Sita! Look at the road today.",
                                "emotion": "happy",
                            },
                            {
                                "speaker": "narrator",
                                "text": (
                                    "Together they turned a simple wooden cart "
                                    "into a gathering spot."
                                ),
                                "emotion": "neutral",
                            },
                        ],
                    }
                ],
            }

        return LLMResponse(
            text=json.dumps(payload, ensure_ascii=False),
            input_tokens=100,
            output_tokens=200,
        )


def _detect_language(filename: str) -> ProjectLanguage:
    lower = filename.lower()
    if "hindi" in lower or "_hi" in lower:
        return "hi"
    if "english" in lower or "_en" in lower:
        return "en"
    return "auto"


def run_evaluation(*, use_mock: bool = False) -> int:
    """Run analyzer across samples/*.txt and print summary metrics."""
    sample_files = sorted(SAMPLES_DIR.glob("*.txt"))
    if not sample_files:
        print(f"No sample scripts found in {SAMPLES_DIR}")
        return 1

    library = AssetLibrary.load(REPO_ROOT / "assets")
    if use_mock:
        settings = Settings(
            app_env="test",
            database_url="postgresql+psycopg://storytoon:storytoon@localhost:5432/storytoon",
            llm_provider="gemini",
            gemini_api_key="AIza-mock-eval-key",
            _env_file=None,
        )
        provider: LLMProvider | None = _MockLLMProvider()
    else:
        settings = Settings()
        provider = None

    total_needs_review = 0
    total_fallback_fixes = 0
    total_gt3_scenes = 0

    for sample_path in sample_files:
        script_text = sample_path.read_text(encoding="utf-8")
        word_count = len(script_text.split())
        lang = _detect_language(sample_path.name)
        result = analyze_script(
            script=script_text,
            selected_characters=["ramu", "sita"],
            language=lang,
            library=library,
            settings=settings,
            provider=provider,
        )
        scenes = result.document.scenes
        scene_count = len(scenes)
        total_lines = sum(len(scene.dialogue) for scene in scenes)
        avg_lines = total_lines / scene_count if scene_count else 0.0
        gt3_scenes = sum(1 for scene in scenes if len(scene.characters) > 3)

        if result.status == "needs_review":
            total_needs_review += 1
        total_fallback_fixes += result.fallback_fixes_count
        total_gt3_scenes += gt3_scenes

        print(
            f"[{sample_path.name}] words={word_count} status={result.status} "
            f"scenes={scene_count} avg_lines={avg_lines:.2f} "
            f"fallback_fixes={result.fallback_fixes_count} "
            f"scenes_gt_3_chars={gt3_scenes} "
            f"remaining_errors={len(result.remaining_errors)}"
        )

    print(
        f"SUMMARY: scripts={len(sample_files)} needs_review={total_needs_review} "
        f"fallback_fixes={total_fallback_fixes} scenes_gt_3_chars={total_gt3_scenes}"
    )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Evaluate StoryToon script analyzer on samples/")
    parser.add_argument(
        "--mock",
        action="store_true",
        help="Use a deterministic mock Anthropic client instead of calling the live API.",
    )
    args = parser.parse_args()
    return run_evaluation(use_mock=bool(args.mock))


if __name__ == "__main__":
    raise SystemExit(main())
