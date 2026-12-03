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
JobStage = Literal[
    "queued",
    "analyzing",
    "voicing",
    "building_timeline",
    "rendering_scenes",
    "concatenating",
    "done",
    "failed",
    "cancelled",
]

_AUDIO_KEY_PATTERN = re.compile(r"^audio/[0-9a-f]{64}\.wav$")
_OUTPUT_KEY_PATTERN = re.compile(
    r"^output/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}_[0-9a-f]{16}\.mp4$"
)


def _normalize_selected_characters(items: list[str]) -> list[str]:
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
        return _normalize_selected_characters(items)


class ProjectUpdate(BaseModel):
    """Request payload for updating a project's title, script, language, or characters."""

    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=1, max_length=200)
    script: str | None = Field(default=None, min_length=1)
    selected_characters: list[str] | None = Field(default=None, min_length=1, max_length=20)
    language: ProjectLanguage | None = None

    @field_validator("title", "script")
    @classmethod
    def _strip_optional_non_empty(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        if not stripped:
            raise ValueError("Field must not be empty.")
        return stripped

    @field_validator("selected_characters")
    @classmethod
    def _normalize_optional_characters(cls, items: list[str] | None) -> list[str] | None:
        if items is None:
            return None
        return _normalize_selected_characters(items)

    @model_validator(mode="after")
    def _require_any_field(self) -> "ProjectUpdate":
        if (
            self.title is None
            and self.script is None
            and self.selected_characters is None
            and self.language is None
        ):
            raise ValueError("At least one field must be provided for update.")
        return self


class ProjectScenesUpdate(BaseModel):
    """Request payload for PUT /projects/{id}/scenes."""

    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=1, max_length=200)
    scenes: list[dict[str, Any]] = Field(..., min_length=1)

    @field_validator("title")
    @classmethod
    def _strip_optional_title(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        if not stripped:
            raise ValueError("Title must not be empty.")
        return stripped


class VoiceProjectRequest(BaseModel):
    """Optional request payload for POST /projects/{id}/voice."""

    model_config = ConfigDict(extra="forbid")

    allow_needs_review: bool = False


def build_audio_urls(
    scene_json: dict[str, Any] | None,
    project_id: uuid.UUID | None = None,
) -> dict[str, str]:
    """Build project-scoped relative audio URLs from stored audio_path keys."""
    if not isinstance(scene_json, dict) or project_id is None:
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
                urls[audio_path] = f"/projects/{project_id}/media/audio/{filename}"
    return urls


class ProjectResponse(BaseModel):
    """Public API representation of a stored project."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    user_id: uuid.UUID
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
    job_type: str | None = None
    job_stage: JobStage | None = None
    job_percent: int = 0
    job_error: str | None = None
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
            self.audio_urls = build_audio_urls(self.scene_json, self.id)
        return self


class ProjectListResponse(BaseModel):
    """Paginated list of user-owned projects."""

    items: list[ProjectResponse]
    total: int
    limit: int
    offset: int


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


class GenerateProjectRequest(RenderProjectRequest):
    """Optional configuration payload for POST /projects/{id}/generate."""

    allow_needs_review: bool = False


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


class ProjectStatusResponse(BaseModel):
    """Unified job & pipeline status response for GET /projects/{id}/status and generate/cancel."""

    project_id: uuid.UUID
    job_type: str | None = None
    stage: JobStage | None = None
    percent: int = 0
    scenes_done: int = 0
    scenes_total: int = 0
    analysis_status: ProjectStatus
    voice_status: VoiceStatus | None = None
    render_status: RenderStatus | None = None
    error: str | None = None
    download_url: str | None = None
    is_stale: bool = False


def build_output_download_url(
    output_key: str | None,
    project_id: uuid.UUID | None = None,
) -> str | None:
    """Build project-scoped download URL from a validated output key."""
    if not isinstance(output_key, str) or not _OUTPUT_KEY_PATTERN.match(output_key):
        return None
    if project_id is None:
        return None
    filename = output_key.split("/", 1)[1]
    if not filename.startswith(f"{project_id}_"):
        return None
    return f"/projects/{project_id}/render/download"
