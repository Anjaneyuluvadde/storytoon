from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class Position(StrEnum):
    """Allowed horizontal character placement slots in a scene."""

    LEFT = "left"
    CENTER = "center"
    RIGHT = "right"


class Camera(StrEnum):
    """Allowed camera motion presets for a scene."""

    STATIC = "static"
    SLOW_ZOOM_IN = "slow_zoom_in"
    SLOW_ZOOM_OUT = "slow_zoom_out"
    PAN_LEFT = "pan_left"
    PAN_RIGHT = "pan_right"


class TimeOfDay(StrEnum):
    """Allowed lighting / time-of-day categories for a scene."""

    DAY = "day"
    EVENING = "evening"
    NIGHT = "night"
    INDOOR = "indoor"


class Emotion(StrEnum):
    """Allowed dialogue emotions mapped to character expressions."""

    NEUTRAL = "neutral"
    HAPPY = "happy"
    ANGRY = "angry"
    SAD = "sad"
    SURPRISED = "surprised"


def _strip_non_empty(value: str, field_name: str) -> str:
    stripped = value.strip()
    if not stripped:
        raise ValueError(f"{field_name} must not be empty.")
    return stripped


def _validate_frame_range(start_frame: int | None, end_frame: int | None) -> None:
    if start_frame is not None and end_frame is not None and end_frame < start_frame:
        raise ValueError("end_frame must be greater than or equal to start_frame.")


class _StrictSceneModel(BaseModel):
    """Base model forbidding unknown extra fields and non-finite floats."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class DialogueLine(_StrictSceneModel):
    """Single spoken or narrated line inside a scene."""

    speaker: str
    text: str
    emotion: Emotion
    action: str | None = None
    audio_path: str | None = None
    duration_sec: float | None = Field(default=None, ge=0.0)
    start_sec: float | None = Field(default=None, ge=0.0)
    start_frame: int | None = Field(default=None, ge=0)
    end_frame: int | None = Field(default=None, ge=0)

    @field_validator("speaker")
    @classmethod
    def _validate_speaker(cls, value: str) -> str:
        return _strip_non_empty(value, "speaker")

    @field_validator("action", "audio_path")
    @classmethod
    def _strip_optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return value.strip()

    @model_validator(mode="after")
    def _check_frames(self) -> "DialogueLine":
        _validate_frame_range(self.start_frame, self.end_frame)
        return self


class SceneCharacter(_StrictSceneModel):
    """Character placement and initial visual state in a scene."""

    id: str
    position: Position
    pose: str
    expression: str

    @field_validator("id")
    @classmethod
    def _validate_id(cls, value: str) -> str:
        return _strip_non_empty(value, "character id")

    @field_validator("pose", "expression")
    @classmethod
    def _strip_visual_key(cls, value: str) -> str:
        return value.strip()


class Scene(_StrictSceneModel):
    """Single cartoon scene matching the Scene JSON contract."""

    id: int = Field(..., ge=1)
    background: str
    time_of_day: TimeOfDay
    camera: Camera
    music: str | None = None
    sfx: list[str] = Field(default_factory=list)
    characters: list[SceneCharacter] = Field(default_factory=list)
    dialogue: list[DialogueLine] = Field(default_factory=list)
    duration_sec: float | None = Field(default=None, ge=0.0)
    start_frame: int | None = Field(default=None, ge=0)
    end_frame: int | None = Field(default=None, ge=0)

    @field_validator("background")
    @classmethod
    def _validate_background(cls, value: str) -> str:
        return _strip_non_empty(value, "background")

    @field_validator("music")
    @classmethod
    def _strip_music(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return value.strip()

    @field_validator("sfx")
    @classmethod
    def _strip_sfx(cls, items: list[str]) -> list[str]:
        return [item.strip() for item in items]

    @model_validator(mode="after")
    def _check_frames(self) -> "Scene":
        _validate_frame_range(self.start_frame, self.end_frame)
        return self


class SceneDocument(_StrictSceneModel):
    """Root Scene JSON contract returned by the script analyzer and editor."""

    title: str
    scenes: list[Scene] = Field(..., min_length=1)

    @field_validator("title")
    @classmethod
    def _validate_title(cls, value: str) -> str:
        return _strip_non_empty(value, "title")
