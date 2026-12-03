import re
import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.timeline import TimelineDocument

ProjectLanguage = Literal["auto", "hi", "en"]
ProjectStatus = Literal["draft", "analyzing", "analyzed", "needs_review", "failed"]
VoiceStatus = Literal["draft", "voicing", "voiced", "voice_failed"]
RenderStatus = Literal["queued", "rendering", "done", "failed", "cancelled"]
RenderQuality = Literal["draft", "final"]

_AUDIO_KEY_PATTERN = re.compile(r"^audio/[0-9a-f]{64}\.wav$")
_OUTPUT_KEY_PATTERN = re.compile(
    r"^output/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}_[0-9a-f]{16}\.mp4$"
)


class ProjectCreate(BaseModel):
    """Request payload for creating a StoryToon project."""

    model_config = ConfigDict(extra="forbid")

    title: str = Field(..., min_length=1, max_length=200)
    script: str = Field(..., min_length=1)
    selected_characters: list[str] = Field(..., min_length=1, max_length=20)
    language: ProjectLanguage = "auto"

    @field_validator("title", "script")
    @classmethod
    def _strip_non_empty(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Field must not be empty.")
        return stripped

    @field_validator("selected_characters")
    @classmethod
    def _normalize_characters(cls, items: list[str]) -> list[str]:
        cleaned: list[str] = []
        seen: set[str] = set()
        for raw_id in items:
            char_id = raw_id.strip()
            if not char_id:
                raise ValueError("Character IDs must not be empty.")
            if char_id not in seen:
                seen.add(char_id)
                cleaned.append(char_id)
        if not cleaned:
            raise ValueError("At least one character must be selected.")
        return cleaned


class VoiceProjectRequest(BaseModel):
    """Optional request payload for POST /projects/{id}/voice."""

    model_config = ConfigDict(extra="forbid")

    allow_needs_review: bool = False


def build_audio_urls(scene_json: dict[str, Any] | None) -> dict[str, str]:
    """Build relative /media/storage/audio/<hash>.wav URLs from stored audio_path keys."""
    if not isinstance(scene_json, dict):
        return {}
    scenes = scene_json.get("scenes")
    if not isinstance(scenes, list):
        return {}
    urls: dict[str, str] = {}
    for scene in scenes:
        if not isinstance(scene, dict):
            continue
        dialogue = scene.get("dialogue")
        if not isinstance(dialogue, list):
            continue
        for line in dialogue:
            if not isinstance(line, dict):
                continue
            audio_path = line.get("audio_path")
            if isinstance(audio_path, str) and _AUDIO_KEY_PATTERN.match(audio_path):
                filename = audio_path.split("/", 1)[1]
                urls[audio_path] = f"/media/storage/audio/{filename}"
    return urls


class ProjectResponse(BaseModel):
    """Public API representation of a stored project."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    script: str
    language: ProjectLanguage
    selected_characters: list[str]
    status: ProjectStatus
    voice_status: VoiceStatus | None = None
    render_status: RenderStatus | None = None
    render_quality: RenderQuality | None = None
    render_scenes_done: int = 0
    render_scenes_total: int = 0
    render_output_key: str | None = None
    render_error: str | None = None
    scene_json: dict[str, Any] | None = None
    audio_urls: dict[str, str] = Field(default_factory=dict)
    timeline_json: dict[str, Any] | None = None
    warnings: list[str] = Field(default_factory=list)
    error_message: str | None = None
    created_at: datetime
    updated_at: datetime

    @model_validator(mode="after")
    def _populate_audio_urls(self) -> "ProjectResponse":
        if not self.audio_urls and self.scene_json is not None:
            self.audio_urls = build_audio_urls(self.scene_json)
        return self


class TimelineResponse(BaseModel):
    """API representation of a project's authoritative timeline and disk snapshot status."""

    project_id: uuid.UUID
    timeline: TimelineDocument
    snapshot_path: str
    is_stale: bool
    error: str | None = None


class RenderProjectRequest(BaseModel):
    """Optional configuration payload for POST /projects/{id}/render."""

    model_config = ConfigDict(extra="forbid")

    quality: RenderQuality = "draft"
    subtitles: bool = False
    watermark: bool = False
    no_music: bool = False
    no_sfx: bool = False
    allow_long: bool = False


class RenderStatusResponse(BaseModel):
    """API representation of a project's video render state, progress, and download key."""

    project_id: uuid.UUID
    state: RenderStatus | None = None
    quality: RenderQuality | None = None
    scenes_done: int = 0
    scenes_total: int = 0
    error: str | None = None
    download_key: str | None = None
    download_url: str | None = None
    is_stale: bool = False


def build_output_download_url(output_key: str | None) -> str | None:
    """Build relative /media/storage/output/<filename> URL from a validated output key."""
    if not isinstance(output_key, str) or not _OUTPUT_KEY_PATTERN.match(output_key):
        return None
    filename = output_key.split("/", 1)[1]
    return f"/media/storage/output/{filename}"
