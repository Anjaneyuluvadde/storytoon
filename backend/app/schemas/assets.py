import re
from typing import Literal

from pydantic import BaseModel, Field, field_validator

SLUG_PATTERN = re.compile(r"^[a-z0-9_]+$")
VOICE_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
LiveTTSProvider = Literal["azure", "elevenlabs"]


def _validate_slug(value: str, field_name: str) -> str:
    stripped = value.strip()
    if not SLUG_PATTERN.match(stripped):
        raise ValueError(
            f"{field_name} '{value}' must contain only lowercase letters, digits, and underscores."
        )
    return stripped


class VoiceConfig(BaseModel):
    """Provider-specific voice settings for a character."""

    voice_id: str = Field(..., min_length=1, max_length=128)
    language: Literal["hi", "en"] = "hi"

    @field_validator("voice_id")
    @classmethod
    def _strip_voice_id(cls, value: str) -> str:
        stripped = value.strip()
        if not VOICE_ID_PATTERN.match(stripped):
            raise ValueError(
                "voice_id must contain only letters, digits, hyphens, and underscores."
            )
        return stripped


class CharacterManifest(BaseModel):
    """Manifest schema loaded from assets/characters/<id>/manifest.json."""

    id: str
    display_name: str = Field(..., min_length=1, max_length=80)
    voices: dict[LiveTTSProvider, VoiceConfig] = Field(default_factory=dict)
    default_pose: str
    poses: dict[str, str] = Field(..., min_length=1)
    expressions: dict[str, str] = Field(..., min_length=1)
    mouth_open: str | None = None
    mouth_closed: str | None = None

    @field_validator("id", "default_pose")
    @classmethod
    def _validate_identifier(cls, value: str) -> str:
        return _validate_slug(value, "identifier")

    @field_validator("poses", "expressions")
    @classmethod
    def _validate_layer_keys(cls, mapping: dict[str, str]) -> dict[str, str]:
        validated: dict[str, str] = {}
        for key, rel_path in mapping.items():
            clean_key = _validate_slug(key, "layer key")
            clean_path = rel_path.strip()
            if not clean_path:
                raise ValueError(f"Asset path for '{clean_key}' must not be empty.")
            validated[clean_key] = clean_path
        return validated


class BackgroundManifestItem(BaseModel):
    """Manifest entry in assets/backgrounds/manifest.json."""

    tag: str
    description: str = Field(..., min_length=1, max_length=300)
    time_of_day: Literal["day", "evening", "night", "indoor"]
    indoor_outdoor: Literal["indoor", "outdoor"]
    file: str = Field(..., min_length=1)

    @field_validator("tag")
    @classmethod
    def _validate_tag(cls, value: str) -> str:
        return _validate_slug(value, "background tag")


class SfxManifestItem(BaseModel):
    """Manifest entry in assets/sfx/manifest.json."""

    tag: str
    description: str = Field(..., min_length=1, max_length=300)
    file: str = Field(..., min_length=1)

    @field_validator("tag")
    @classmethod
    def _validate_tag(cls, value: str) -> str:
        return _validate_slug(value, "sfx tag")


class MusicManifestItem(BaseModel):
    """Manifest entry in assets/music/manifest.json."""

    tag: str
    description: str = Field(..., min_length=1, max_length=300)
    mood: str = Field(..., min_length=1, max_length=64)
    file: str = Field(..., min_length=1)

    @field_validator("tag")
    @classmethod
    def _validate_tag(cls, value: str) -> str:
        return _validate_slug(value, "music tag")


class CharacterResponse(BaseModel):
    """Public API representation of a character with relative media URLs."""

    id: str
    display_name: str
    voices: dict[LiveTTSProvider, VoiceConfig]
    default_pose: str
    poses: dict[str, str]
    expressions: dict[str, str]
    mouth_open: str | None = None
    mouth_closed: str | None = None


class BackgroundResponse(BaseModel):
    """Public API representation of a background with relative media URL."""

    tag: str
    description: str
    time_of_day: Literal["day", "evening", "night", "indoor"]
    indoor_outdoor: Literal["indoor", "outdoor"]
    url: str


class MusicResponse(BaseModel):
    """Public API representation of a music track with relative media URL."""

    tag: str
    description: str
    mood: str
    url: str


class SfxResponse(BaseModel):
    """Public API representation of a sound effect with relative media URL."""

    tag: str
    description: str
    url: str
