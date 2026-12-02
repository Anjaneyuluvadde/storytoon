import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

ProjectLanguage = Literal["auto", "hi", "en"]
ProjectStatus = Literal["draft", "analyzing", "analyzed", "needs_review", "failed"]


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


class ProjectResponse(BaseModel):
    """Public API representation of a stored project."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    script: str
    language: ProjectLanguage
    selected_characters: list[str]
    status: ProjectStatus
    scene_json: dict[str, Any] | None = None
    timeline_json: dict[str, Any] | None = None
    warnings: list[str] = Field(default_factory=list)
    error_message: str | None = None
    created_at: datetime
    updated_at: datetime
