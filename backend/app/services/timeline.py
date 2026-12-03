import hashlib
import json
import math
import os
import re
import uuid
from decimal import ROUND_CEILING, Decimal
from pathlib import Path
from typing import Any, Literal, cast

from app.config import ALLOWED_VIDEO_FPS, Settings
from app.schemas.scene import SceneDocument
from app.schemas.timeline import (
    TIMELINE_SCHEMA_VERSION,
    TimelineCharacter,
    TimelineDocument,
    TimelineLine,
    TimelineScene,
)
from app.services.asset_library import AssetLibrary, AssetLibraryError
from app.services.scene_validator import parse_scene_document, validate_against_library

_STORAGE_AUDIO_KEY_PATTERN = re.compile(r"^audio/[0-9a-f]{64}\.wav$")


class TimelineError(RuntimeError):
    """Base error for timeline building and snapshot verification."""


class TimelineValidationError(TimelineError):
    """Raised when voiced scene data, audio files, or timeline bounds are invalid."""


def _seconds_to_ms_decimal(seconds: float) -> Decimal:
    """Round float seconds to milliseconds and convert via string (never Decimal(float))."""
    if not math.isfinite(seconds) or seconds < 0.0:
        raise TimelineValidationError(
            f"Duration seconds must be finite and >= 0, got {seconds!r}."
        )
    millis = round(seconds * 1000.0)
    if seconds > 0.0 and millis == 0:
        millis = 1
    return Decimal(str(millis)) / Decimal("1000")


def seconds_to_frames(seconds: float, fps: int) -> int:
    """Convert non-negative seconds to exact integer frames via millisecond rounding + ceiling."""
    if fps not in ALLOWED_VIDEO_FPS:
        allowed = ", ".join(str(item) for item in sorted(ALLOWED_VIDEO_FPS))
        raise TimelineValidationError(f"VIDEO_FPS must be one of {allowed}; got {fps}.")
    sec_dec = _seconds_to_ms_decimal(seconds)
    raw_frames = sec_dec * Decimal(str(fps))
    return int(raw_frames.to_integral_value(rounding=ROUND_CEILING))


def resolve_safe_storage_audio_path(storage_dir: Path, audio_key: str | None) -> Path:
    """Validate audio/<64-hex>.wav under storage/audio/ with no symlink escape and size > 0."""
    if not isinstance(audio_key, str):
        raise TimelineValidationError("Dialogue line is missing audio_path.")
    cleaned = audio_key.strip()
    if not _STORAGE_AUDIO_KEY_PATTERN.match(cleaned):
        raise TimelineValidationError(
            f"Invalid audio_path '{audio_key}': must match audio/<64-hex>.wav."
        )

    filename = cleaned.split("/", 1)[1]
    audio_dir = (storage_dir / "audio").resolve()
    candidate = audio_dir / filename
    if candidate.is_symlink():
        raise TimelineValidationError(f"Audio path cannot be a symlink: '{cleaned}'.")
    resolved = candidate.resolve()
    if resolved.parent != audio_dir:
        raise TimelineValidationError(f"Audio path escapes storage/audio/: '{cleaned}'.")
    if not resolved.is_file():
        raise TimelineValidationError(f"Missing audio file on disk: '{cleaned}'.")
    if resolved.stat().st_size <= 0:
        raise TimelineValidationError(f"Audio file is empty (0 bytes): '{cleaned}'.")
    return resolved


def canonical_json_sha256(payload: Any) -> str:
    """Return lowercase SHA-256 hex digest of canonical compact UTF-8 JSON."""
    encoded = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _resolve_scene_assets(
    scene_document: SceneDocument, library: AssetLibrary
) -> list[dict[str, Any]]:
    """Resolve all library tags in scene_document into assets-relative forward-slash paths."""
    resolved_scenes: list[dict[str, Any]] = []
    for scene in scene_document.scenes:
        try:
            background_path = library.get_background_asset_path(scene.background)
            music_path = (
                library.get_music_asset_path(scene.music) if scene.music is not None else None
            )
            sfx_paths = [library.get_sfx_asset_path(tag) for tag in scene.sfx]

            char_entries: list[dict[str, Any]] = []
            for char in scene.characters:
                pose_path = library.get_character_pose_asset_path(char.id, char.pose)
                expression_path = library.get_character_expression_asset_path(
                    char.id, char.expression
                )
                mouth_open_path, mouth_closed_path = library.get_character_mouth_asset_paths(
                    char.id
                )
                char_entries.append(
                    {
                        "id": char.id,
                        "position": char.position.value,
                        "pose": char.pose,
                        "expression": char.expression,
                        "pose_path": pose_path,
                        "expression_path": expression_path,
                        "mouth_open_path": mouth_open_path,
                        "mouth_closed_path": mouth_closed_path,
                    }
                )

            line_entries: list[dict[str, Any]] = []
            for line in scene.dialogue:
                if line.speaker == "narrator":
                    emotion_expression_path = None
                    action_pose_path = None
                else:
                    emotion_expression_path = library.get_character_expression_asset_path(
                        line.speaker, line.emotion.value
                    )
                    action_pose_path = (
                        library.get_character_pose_asset_path(line.speaker, line.action)
                        if line.action is not None
                        else None
                    )
                line_entries.append(
                    {
                        "speaker": line.speaker,
                        "text": line.text,
                        "emotion": line.emotion.value,
                        "action": line.action,
                        "emotion_expression_path": emotion_expression_path,
                        "action_pose_path": action_pose_path,
                        "audio_path": line.audio_path,
                        "duration_sec": line.duration_sec,
                    }
                )
        except AssetLibraryError as exc:
            raise TimelineValidationError(str(exc)) from exc

        resolved_scenes.append(
            {
                "id": scene.id,
                "background": scene.background,
                "background_path": background_path,
                "time_of_day": scene.time_of_day.value,
                "camera": scene.camera.value,
                "music": scene.music,
                "music_path": music_path,
                "sfx": list(scene.sfx),
                "sfx_paths": sfx_paths,
                "characters": char_entries,
                "dialogue": line_entries,
            }
        )
    return resolved_scenes


def compute_timeline_source_hash(
    scene_document: SceneDocument,
    library: AssetLibrary,
    settings: Settings,
) -> str:
    """Compute canonical SHA-256 hash over scene inputs, resolved asset paths, and config."""
    resolved_scenes = _resolve_scene_assets(scene_document, library)
    payload = {
        "schema_version": TIMELINE_SCHEMA_VERSION,
        "fps": settings.video_fps,
        "width": settings.video_width,
        "height": settings.video_height,
        "scene_start_pad_ms": round(settings.scene_start_pad_sec * 1000.0),
        "line_gap_ms": round(settings.line_gap_sec * 1000.0),
        "scene_end_pad_ms": round(settings.scene_end_pad_sec * 1000.0),
        "scenes": resolved_scenes,
    }
    return canonical_json_sha256(payload)


def build_timeline(
    scene_document: SceneDocument,
    library: AssetLibrary,
    settings: Settings,
    *,
    voice_status: str | None = "voiced",
) -> TimelineDocument:
    """Build a frame-exact TimelineDocument from a voiced SceneDocument."""
    if voice_status != "voiced":
        raise TimelineValidationError(
            f"Project voice_status must be 'voiced' before building timeline "
            f"(got {voice_status!r})."
        )

    if not scene_document.scenes:
        raise TimelineValidationError("SceneDocument contains no scenes.")
    if len(scene_document.scenes) > settings.max_scenes:
        raise TimelineValidationError(
            f"Project has {len(scene_document.scenes)} scenes, exceeding MAX_SCENES "
            f"({settings.max_scenes})."
        )

    lib_errors = validate_against_library(scene_document, library)
    if lib_errors:
        joined = "; ".join(lib_errors[:5])
        raise TimelineValidationError(f"SceneDocument failed library validation: {joined}")

    fps = settings.video_fps
    start_pad_frames = seconds_to_frames(settings.scene_start_pad_sec, fps)
    gap_frames = seconds_to_frames(settings.line_gap_sec, fps)
    end_pad_frames = seconds_to_frames(settings.scene_end_pad_sec, fps)

    resolved_scenes = _resolve_scene_assets(scene_document, library)
    source_hash = compute_timeline_source_hash(scene_document, library, settings)

    timeline_scenes: list[TimelineScene] = []
    global_cursor = 0

    for scene_idx, (scene, resolved) in enumerate(
        zip(scene_document.scenes, resolved_scenes, strict=True)
    ):
        if len(scene.dialogue) > settings.max_lines_per_scene:
            raise TimelineValidationError(
                f"Scene {scene.id} has {len(scene.dialogue)} lines, exceeding "
                f"MAX_LINES_PER_SCENE ({settings.max_lines_per_scene})."
            )

        characters = [
            TimelineCharacter(
                id=char["id"],
                position=char["position"],
                pose=char["pose"],
                expression=char["expression"],
                pose_path=char["pose_path"],
                expression_path=char["expression_path"],
                mouth_open_path=char["mouth_open_path"],
                mouth_closed_path=char["mouth_closed_path"],
            )
            for char in resolved["characters"]
        ]

        local_cursor = start_pad_frames
        timeline_lines: list[TimelineLine] = []

        for line_idx, (line, resolved_line) in enumerate(
            zip(scene.dialogue, resolved["dialogue"], strict=True)
        ):
            if not line.text.strip():
                raise TimelineValidationError(
                    f"Scene {scene.id}, line {line_idx + 1} has empty dialogue text."
                )
            resolve_safe_storage_audio_path(settings.storage_dir, line.audio_path)

            if (
                line.duration_sec is None
                or not math.isfinite(line.duration_sec)
                or line.duration_sec <= 0.0
            ):
                raise TimelineValidationError(
                    f"Scene {scene.id}, line {line_idx + 1} duration_sec must be > 0 "
                    f"(got {line.duration_sec!r})."
                )
            line_frames = seconds_to_frames(line.duration_sec, fps)
            if line_frames <= 0:
                raise TimelineValidationError(
                    f"Scene {scene.id}, line {line_idx + 1} resolved to 0 frames."
                )

            if line_idx > 0:
                local_cursor += gap_frames

            line_start = local_cursor
            line_end = line_start + line_frames
            local_cursor = line_end

            timeline_lines.append(
                TimelineLine(
                    speaker=line.speaker,
                    emotion=line.emotion,
                    action=line.action,
                    emotion_expression_path=resolved_line["emotion_expression_path"],
                    action_pose_path=resolved_line["action_pose_path"],
                    subtitle=line.text,
                    audio_path=cast(str, line.audio_path),
                    duration_sec=line.duration_sec,
                    start_frame=line_start,
                    end_frame=line_end,
                    duration_frames=line_frames,
                )
            )

        scene_duration_frames = local_cursor + end_pad_frames
        scene_start_frame = global_cursor
        scene_end_frame = scene_start_frame + scene_duration_frames
        global_cursor = scene_end_frame

        timeline_scenes.append(
            TimelineScene(
                id=scene.id,
                start_frame=scene_start_frame,
                end_frame=scene_end_frame,
                duration_frames=scene_duration_frames,
                background=resolved["background_path"],
                time_of_day=scene.time_of_day,
                camera=scene.camera,
                music=resolved["music_path"],
                sfx=resolved["sfx_paths"],
                characters=characters,
                lines=timeline_lines,
            )
        )

        # Fail early if running total already exceeds MAX_VIDEO_MINUTES.
        max_frames = settings.max_video_minutes * 60 * fps
        if global_cursor > max_frames:
            raise TimelineValidationError(
                f"Timeline duration ({global_cursor} frames at scene {scene_idx + 1}) "
                f"exceeds MAX_VIDEO_MINUTES={settings.max_video_minutes} ({max_frames} frames)."
            )

    return TimelineDocument(
        version=TIMELINE_SCHEMA_VERSION,
        fps=cast(Literal[24, 25, 30, 50, 60], fps),
        width=settings.video_width,
        height=settings.video_height,
        total_frames=global_cursor,
        source_hash=source_hash,
        scenes=timeline_scenes,
    )


def timeline_snapshot_rel_key(project_id: uuid.UUID) -> str:
    """Return storage-relative forward-slash key for a project's timeline snapshot."""
    return f"timelines/{project_id}.json"


def timeline_snapshot_path(storage_dir: Path, project_id: uuid.UUID) -> Path:
    """Resolve the safe storage/timelines/<uuid>.json path inside storage_dir."""
    timelines_dir = (storage_dir / "timelines").resolve()
    candidate = timelines_dir / f"{project_id}.json"
    if candidate.is_symlink() or candidate.resolve().parent != timelines_dir:
        raise TimelineValidationError("Timeline snapshot path escapes storage/timelines/.")
    return candidate


def write_timeline_atomic(
    timeline: TimelineDocument,
    project_id: uuid.UUID,
    storage_dir: Path,
) -> Path:
    """Atomically write TimelineDocument JSON to storage/timelines/<uuid>.json."""
    dest_path = timeline_snapshot_path(storage_dir, project_id)
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    rendered = (
        json.dumps(timeline.model_dump(mode="json"), indent=2, ensure_ascii=False) + "\n"
    ).encode("utf-8")

    token = uuid.uuid4().hex[:12]
    tmp_path = dest_path.parent / f".{dest_path.stem}.{token}.tmp"
    try:
        tmp_path.write_bytes(rendered)
        os.replace(tmp_path, dest_path)
    finally:
        tmp_path.unlink(missing_ok=True)
    return dest_path


def is_project_timeline_stale(
    *,
    timeline_json: dict[str, Any] | None,
    scene_json: dict[str, Any] | None,
    voice_status: str | None,
    library: AssetLibrary,
    settings: Settings,
) -> tuple[bool, TimelineDocument | None]:
    """Return (is_stale, parsed_timeline) comparing source_hash against current scene & settings."""
    if timeline_json is None:
        return True, None
    timeline = TimelineDocument.model_validate(timeline_json)
    if voice_status != "voiced" or scene_json is None:
        return True, timeline
    scene_doc, parse_errors = parse_scene_document(scene_json)
    if parse_errors or scene_doc is None:
        return True, timeline
    current_hash = compute_timeline_source_hash(scene_doc, library, settings)
    return current_hash != timeline.source_hash, timeline
