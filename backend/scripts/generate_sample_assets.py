"""Generate small, labeled placeholder assets with aligned foot anchors."""

from __future__ import annotations

import json
import math
import struct
import wave
from pathlib import Path

from PIL import Image, ImageDraw

REPO_ROOT = Path(__file__).resolve().parents[2]
ASSETS_DIR = REPO_ROOT / "assets"

CHAR_WIDTH = 256
CHAR_HEIGHT = 384
FOOT_ROW_Y = 350

BG_WIDTH = 1920
BG_HEIGHT = 1080


def _write_wav(path: Path, freq_hz: float, duration_sec: float, amplitude: float = 0.08) -> None:
    sample_rate = 16000
    num_frames = int(sample_rate * duration_sec)
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wav_file:
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)
        wav_file.setframerate(sample_rate)
        frames = bytearray()
        for i in range(num_frames):
            value = int(
                amplitude * 32767 * math.sin(2.0 * math.pi * freq_hz * (i / sample_rate))
            )
            frames.extend(struct.pack("<h", value))
        wav_file.writeframes(bytes(frames))


def _draw_character_pose(
    path: Path,
    name: str,
    pose: str,
    body_color: tuple[int, int, int, int],
) -> None:
    img = Image.new("RGBA", (CHAR_WIDTH, CHAR_HEIGHT), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Head circle
    draw.ellipse((88, 48, 168, 128), fill=(245, 208, 169, 255), outline=(30, 41, 59, 255), width=3)

    # Torso
    torso_top = 132 if pose != "sitting" else 168
    torso_bottom = 250 if pose != "sitting" else 270
    draw.rounded_rectangle(
        (78, torso_top, 178, torso_bottom),
        radius=16,
        fill=body_color,
        outline=(30, 41, 59, 255),
        width=3,
    )

    # Pose-specific arms
    if pose == "pointing":
        draw.line((178, 165, 236, 150), fill=(30, 41, 59, 255), width=8)
        draw.line((78, 165, 48, 225), fill=(30, 41, 59, 255), width=8)
    elif pose == "side_view":
        draw.line((138, 165, 195, 220), fill=(30, 41, 59, 255), width=8)
    else:
        draw.line((78, 165, 48, 225), fill=(30, 41, 59, 255), width=8)
        draw.line((178, 165, 208, 225), fill=(30, 41, 59, 255), width=8)

    # Legs + shoes anchored at exact FOOT_ROW_Y (inclusive bottom row)
    leg_left_x = 96 if pose != "walking" else 84
    leg_right_x = 160 if pose != "walking" else 172
    draw.line((104, torso_bottom, leg_left_x, FOOT_ROW_Y - 10), fill=(30, 41, 59, 255), width=10)
    draw.line((152, torso_bottom, leg_right_x, FOOT_ROW_Y - 10), fill=(30, 41, 59, 255), width=10)

    draw.rectangle(
        (leg_left_x - 14, FOOT_ROW_Y - 12, leg_left_x + 14, FOOT_ROW_Y),
        fill=(15, 23, 42, 255),
    )
    draw.rectangle(
        (leg_right_x - 14, FOOT_ROW_Y - 12, leg_right_x + 14, FOOT_ROW_Y),
        fill=(15, 23, 42, 255),
    )

    if pose == "back_view":
        draw.ellipse((88, 48, 168, 128), fill=(51, 65, 85, 255), outline=(15, 23, 42, 255), width=3)

    draw.text((86, 185), f"{name}\n{pose}", fill=(255, 255, 255, 255))
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, format="PNG", optimize=True)


def _draw_expression_overlay(path: Path, expression: str) -> None:
    img = Image.new("RGBA", (CHAR_WIDTH, CHAR_HEIGHT), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Eyes aligned to head (88..168, 48..128)
    eye_y = 82
    draw.ellipse((106, eye_y - 4, 114, eye_y + 4), fill=(15, 23, 42, 255))
    draw.ellipse((142, eye_y - 4, 150, eye_y + 4), fill=(15, 23, 42, 255))

    if expression == "angry":
        draw.line((102, 70, 118, 76), fill=(185, 28, 28, 255), width=3)
        draw.line((154, 70, 138, 76), fill=(185, 28, 28, 255), width=3)
    elif expression == "happy":
        draw.arc((112, 92, 144, 112), start=0, end=180, fill=(15, 23, 42, 255), width=3)
    elif expression == "sad":
        draw.arc((112, 100, 144, 120), start=180, end=360, fill=(15, 23, 42, 255), width=3)
    elif expression == "surprised":
        draw.ellipse((121, 96, 135, 112), outline=(15, 23, 42, 255), width=3)
    else:
        draw.line((116, 104, 140, 104), fill=(15, 23, 42, 255), width=3)

    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, format="PNG", optimize=True)


def _draw_mouth_overlay(path: Path, is_open: bool) -> None:
    img = Image.new("RGBA", (CHAR_WIDTH, CHAR_HEIGHT), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    if is_open:
        draw.ellipse(
            (116, 98, 140, 114),
            fill=(153, 27, 27, 255),
            outline=(15, 23, 42, 255),
            width=2,
        )
    else:
        draw.line((116, 106, 140, 106), fill=(15, 23, 42, 255), width=3)
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, format="PNG", optimize=True)


def _draw_background(
    path: Path,
    tag: str,
    bg_color: tuple[int, int, int],
    accent: tuple[int, int, int],
) -> None:
    img = Image.new("RGB", (BG_WIDTH, BG_HEIGHT), bg_color)
    draw = ImageDraw.Draw(img)
    # Ground band and simple landmark banner
    draw.rectangle((0, 780, BG_WIDTH, BG_HEIGHT), fill=accent)
    draw.rectangle((660, 440, 1260, 620), fill=(15, 23, 42), outline=(248, 250, 252), width=4)
    draw.text((860, 520), f"BG: {tag}", fill=(248, 250, 252))
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, format="PNG", optimize=True)


def generate_all(assets_dir: Path = ASSETS_DIR) -> None:
    """Create sample characters, backgrounds, SFX, and music assets with manifests."""
    poses = ["standing", "pointing", "walking", "sitting", "back_view", "side_view"]
    expressions = ["neutral", "happy", "angry", "sad", "surprised"]

    characters = [
        {
            "id": "ramu",
            "display_name": "Ramu",
            "voices": {
                "azure": {"voice_id": "hi-IN-MadhurNeural", "language": "hi"},
                "elevenlabs": {"voice_id": "placeholder_elevenlabs_ramu", "language": "hi"},
            },
            "color": (37, 99, 235, 255),
        },
        {
            "id": "sita",
            "display_name": "Sita",
            "voices": {
                "azure": {"voice_id": "hi-IN-SwaraNeural", "language": "hi"},
                "elevenlabs": {"voice_id": "placeholder_elevenlabs_sita", "language": "hi"},
            },
            "color": (219, 39, 119, 255),
        },
    ]

    for char in characters:
        char_id = str(char["id"])
        char_dir = assets_dir / "characters" / char_id
        pose_map: dict[str, str] = {}
        expr_map: dict[str, str] = {}

        for pose in poses:
            rel = f"poses/{pose}.png"
            _draw_character_pose(char_dir / rel, char_id, pose, char["color"])  # type: ignore[arg-type]
            pose_map[pose] = rel

        for expr in expressions:
            rel = f"expressions/{expr}.png"
            _draw_expression_overlay(char_dir / rel, expr)
            expr_map[expr] = rel

        _draw_mouth_overlay(char_dir / "expressions/mouth_open.png", is_open=True)
        _draw_mouth_overlay(char_dir / "expressions/mouth_closed.png", is_open=False)

        manifest = {
            "id": char_id,
            "display_name": char["display_name"],
            "voices": char["voices"],
            "default_pose": "standing",
            "poses": pose_map,
            "expressions": expr_map,
            "mouth_open": "expressions/mouth_open.png",
            "mouth_closed": "expressions/mouth_closed.png",
        }
        (char_dir / "manifest.json").write_text(
            json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
        )

    backgrounds = [
        {
            "tag": "village_road_day",
            "description": "Sunny dirt road lined with village huts in daylight.",
            "time_of_day": "day",
            "indoor_outdoor": "outdoor",
            "file": "village_road_day.png",
            "bg": (135, 206, 235),
            "accent": (180, 134, 82),
        },
        {
            "tag": "shop_interior",
            "description": "Small wooden tea and noodle shop counter indoors.",
            "time_of_day": "indoor",
            "indoor_outdoor": "indoor",
            "file": "shop_interior.png",
            "bg": (214, 180, 140),
            "accent": (120, 81, 45),
        },
        {
            "tag": "night_street",
            "description": "Quiet street lit by warm lampposts at night.",
            "time_of_day": "night",
            "indoor_outdoor": "outdoor",
            "file": "night_street.png",
            "bg": (15, 23, 42),
            "accent": (51, 65, 85),
        },
        {
            "tag": "banyan_tree",
            "description": "Large banyan tree gathering spot at evening dusk.",
            "time_of_day": "evening",
            "indoor_outdoor": "outdoor",
            "file": "banyan_tree.png",
            "bg": (234, 149, 86),
            "accent": (74, 124, 68),
        },
        {
            "tag": "home_interior_lamp",
            "description": "Cozy living room lit by a table lamp indoors.",
            "time_of_day": "indoor",
            "indoor_outdoor": "indoor",
            "file": "home_interior_lamp.png",
            "bg": (92, 68, 52),
            "accent": (146, 108, 72),
        },
    ]

    bg_manifest: list[dict[str, str]] = []
    bg_dir = assets_dir / "backgrounds"
    for item in backgrounds:
        _draw_background(
            bg_dir / str(item["file"]),
            str(item["tag"]),
            item["bg"],  # type: ignore[arg-type]
            item["accent"],  # type: ignore[arg-type]
        )
        bg_manifest.append(
            {
                "tag": str(item["tag"]),
                "description": str(item["description"]),
                "time_of_day": str(item["time_of_day"]),
                "indoor_outdoor": str(item["indoor_outdoor"]),
                "file": str(item["file"]),
            }
        )
    (bg_dir / "manifest.json").write_text(
        json.dumps(bg_manifest, indent=2) + "\n", encoding="utf-8"
    )

    sfx_items = [
        {
            "tag": "birds",
            "description": "Morning birds chirping outdoors.",
            "file": "birds.wav",
            "freq": 880.0,
        },
        {
            "tag": "door_knock",
            "description": "Three knocks on a wooden door.",
            "file": "door_knock.wav",
            "freq": 220.0,
        },
    ]
    sfx_manifest: list[dict[str, str]] = []
    for sfx in sfx_items:
        _write_wav(
            assets_dir / "sfx" / str(sfx["file"]),
            float(sfx["freq"]),  # type: ignore[arg-type]
            0.4,
        )
        sfx_manifest.append(
            {
                "tag": str(sfx["tag"]),
                "description": str(sfx["description"]),
                "file": str(sfx["file"]),
            }
        )
    (assets_dir / "sfx" / "manifest.json").write_text(
        json.dumps(sfx_manifest, indent=2) + "\n", encoding="utf-8"
    )

    music_items = [
        {
            "tag": "light_village",
            "description": "Cheerful acoustic village background loop.",
            "mood": "light",
            "file": "light_village.wav",
            "freq": 440.0,
        },
        {
            "tag": "tense",
            "description": "Low suspenseful background loop.",
            "mood": "tense",
            "file": "tense.wav",
            "freq": 196.0,
        },
        {
            "tag": "sad",
            "description": "Gentle melancholic background loop.",
            "mood": "sad",
            "file": "sad.wav",
            "freq": 293.66,
        },
    ]
    music_manifest: list[dict[str, str]] = []
    for track in music_items:
        _write_wav(assets_dir / "music" / str(track["file"]), float(track["freq"]), 0.8)  # type: ignore[arg-type]
        music_manifest.append(
            {
                "tag": str(track["tag"]),
                "description": str(track["description"]),
                "mood": str(track["mood"]),
                "file": str(track["file"]),
            }
        )
    (assets_dir / "music" / "manifest.json").write_text(
        json.dumps(music_manifest, indent=2) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    generate_all()
    print(f"Generated sample assets in {ASSETS_DIR}")
