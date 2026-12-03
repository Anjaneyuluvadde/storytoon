import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.scene import Camera, Emotion, Position, TimeOfDay

TIMELINE_SCHEMA_VERSION: Literal["1.0"] = "1.0"
AUDIO_KEY_PATTERN = re.compile(r"^audio/[0-9a-f]{64}\.wav$")
SHA256_HEX_PATTERN = re.compile(r"^[0-9a-f]{64}$")


def _validate_relative_asset_key(value: str, field_name: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"{field_name} must not be empty.")
    if "\\" in cleaned or cleaned.startswith("/") or ":" in cleaned:
        raise ValueError(f"{field_name} must be a relative forward-slash key: '{value}'.")
    parts = cleaned.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise ValueError(f"{field_name} contains invalid path segments: '{value}'.")
    return cleaned


class _StrictTimelineModel(BaseModel):
    """Base model forbidding extra fields and non-finite floats."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class TimelineCharacter(_StrictTimelineModel):
    """Character visual assignment with pre-resolved assets-relative PNG keys."""

    id: str = Field(..., min_length=1)
    position: Position
    pose: str = Field(..., min_length=1)
    expression: str = Field(..., min_length=1)
    pose_path: str = Field(
        ...,
        description="Assets-relative forward-slash PNG key for the character's initial pose.",
    )
    expression_path: str = Field(
        ...,
        description="Assets-relative forward-slash PNG key for the character's initial expression.",
    )
    mouth_open_path: str | None = Field(
        default=None,
        description="Optional assets-relative forward-slash PNG key for open mouth overlay.",
    )
    mouth_closed_path: str | None = Field(
        default=None,
        description="Optional assets-relative forward-slash PNG key for closed mouth overlay.",
    )

    @field_validator("pose_path", "expression_path")
    @classmethod
    def _validate_required_asset_key(cls, value: str) -> str:
        return _validate_relative_asset_key(value, "character asset path")

    @field_validator("mouth_open_path", "mouth_closed_path")
    @classmethod
    def _validate_optional_asset_key(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _validate_relative_asset_key(value, "character mouth asset path")


class TimelineLine(_StrictTimelineModel):
    """Single spoken or narrated dialogue line with scene-local frame timings."""

    speaker: str = Field(..., min_length=1)
    emotion: Emotion
    action: str | None = None
    emotion_expression_path: str | None = Field(
        default=None,
        description=(
            "Resolved assets-relative PNG key for speaker's line emotion expression, "
            "or null for narrator."
        ),
    )
    action_pose_path: str | None = Field(
        default=None,
        description=(
            "Resolved assets-relative PNG key for speaker's line action pose when action is set."
        ),
    )
    subtitle: str = Field(
        ...,
        min_length=1,
        description="Dialogue text passed strictly for subtitle rendering.",
    )
    audio_path: str = Field(
        ...,
        description="Storage-relative forward-slash key matching audio/<64-hex>.wav.",
    )
    duration_sec: float = Field(..., gt=0.0)
    start_frame: int = Field(
        ...,
        ge=0,
        description="Scene-local inclusive start frame within the containing scene.",
    )
    end_frame: int = Field(
        ...,
        gt=0,
        description="Scene-local exclusive end frame within the containing scene.",
    )
    duration_frames: int = Field(
        ...,
        gt=0,
        description="Line frame count (end_frame - start_frame).",
    )

    @field_validator("emotion_expression_path", "action_pose_path")
    @classmethod
    def _validate_optional_line_asset_key(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _validate_relative_asset_key(value, "line asset path")

    @field_validator("audio_path")
    @classmethod
    def _validate_audio_key(cls, value: str) -> str:
        cleaned = value.strip()
        if not AUDIO_KEY_PATTERN.match(cleaned):
            raise ValueError("audio_path must match ^audio/[0-9a-f]{64}\\.wav$.")
        return cleaned

    @model_validator(mode="after")
    def _validate_frame_span(self) -> "TimelineLine":
        if self.end_frame <= self.start_frame:
            raise ValueError("TimelineLine end_frame must be greater than start_frame.")
        if self.duration_frames != self.end_frame - self.start_frame:
            raise ValueError("TimelineLine duration_frames must equal end_frame - start_frame.")
        return self


class TimelineScene(_StrictTimelineModel):
    """Single scene entry with global video frame offsets and scene-local lines."""

    id: int = Field(..., ge=1)
    start_frame: int = Field(
        ...,
        ge=0,
        description="Global inclusive start frame in the final assembled video.",
    )
    end_frame: int = Field(
        ...,
        gt=0,
        description="Global exclusive end frame in the final assembled video.",
    )
    duration_frames: int = Field(
        ...,
        gt=0,
        description="Total scene frames (end_frame - start_frame); sum of pads, lines, and gaps.",
    )
    background: str = Field(
        ...,
        description="Assets-relative forward-slash PNG key for the scene background.",
    )
    time_of_day: TimeOfDay
    camera: Camera
    music: str | None = Field(
        default=None,
        description="Optional assets-relative forward-slash WAV key for background music.",
    )
    sfx: list[str] = Field(
        default_factory=list,
        description="List of assets-relative forward-slash WAV keys for scene SFX.",
    )
    characters: list[TimelineCharacter] = Field(default_factory=list)
    lines: list[TimelineLine] = Field(..., min_length=1)

    @field_validator("background")
    @classmethod
    def _validate_background_key(cls, value: str) -> str:
        return _validate_relative_asset_key(value, "background")

    @field_validator("music")
    @classmethod
    def _validate_music_key(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _validate_relative_asset_key(value, "music")

    @field_validator("sfx")
    @classmethod
    def _validate_sfx_keys(cls, items: list[str]) -> list[str]:
        return [_validate_relative_asset_key(item, "sfx") for item in items]

    @model_validator(mode="after")
    def _validate_scene_frames_and_lines(self) -> "TimelineScene":
        if self.end_frame <= self.start_frame:
            raise ValueError("TimelineScene end_frame must be greater than start_frame.")
        if self.duration_frames != self.end_frame - self.start_frame:
            raise ValueError("TimelineScene duration_frames must equal end_frame - start_frame.")

        prev_end = 0
        for idx, line in enumerate(self.lines):
            if line.start_frame < prev_end:
                raise ValueError(
                    f"TimelineLine[{idx}] start_frame ({line.start_frame}) overlaps "
                    f"or precedes prior end ({prev_end})."
                )
            if line.end_frame > self.duration_frames:
                raise ValueError(
                    f"TimelineLine[{idx}] end_frame ({line.end_frame}) exceeds "
                    f"scene duration_frames ({self.duration_frames})."
                )
            prev_end = line.end_frame
        return self


class TimelineDocument(_StrictTimelineModel):
    """Root frame-exact timeline contract consumed by Remotion and FFmpeg pipelines.

    Frame conventions:
    - Scene `start_frame` and `end_frame` (exclusive) are global positions in the final video.
    - Dialogue line `start_frame` and `end_frame` (exclusive) are scene-local within each scene.
    - Scenes are contiguous back-to-back (`scene[i].start_frame == scene[i-1].end_frame`).
    """

    version: Literal["1.0"] = TIMELINE_SCHEMA_VERSION
    fps: Literal[24, 25, 30, 50, 60]
    width: int = Field(..., ge=320, le=7680)
    height: int = Field(..., ge=240, le=4320)
    total_frames: int = Field(..., gt=0)
    source_hash: str = Field(..., pattern=r"^[0-9a-f]{64}$")
    scenes: list[TimelineScene] = Field(..., min_length=1)

    @field_validator("source_hash")
    @classmethod
    def _validate_source_hash(cls, value: str) -> str:
        cleaned = value.strip()
        if not SHA256_HEX_PATTERN.match(cleaned):
            raise ValueError("source_hash must be a 64-character lowercase SHA-256 hex digest.")
        return cleaned

    @model_validator(mode="after")
    def _validate_global_contiguity(self) -> "TimelineDocument":
        expected_start = 0
        for idx, scene in enumerate(self.scenes):
            if scene.start_frame != expected_start:
                raise ValueError(
                    f"TimelineScene[{idx}] start_frame ({scene.start_frame}) must equal "
                    f"expected contiguous offset ({expected_start})."
                )
            expected_start = scene.end_frame

        if self.total_frames != expected_start:
            raise ValueError(
                f"total_frames ({self.total_frames}) must equal sum of scene frames "
                f"({expected_start})."
            )
        return self
