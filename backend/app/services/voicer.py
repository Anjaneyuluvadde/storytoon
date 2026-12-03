import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from app.config import Settings
from app.schemas.projects import ProjectLanguage
from app.schemas.scene import SceneDocument
from app.services.asset_library import AssetLibrary
from app.services.scene_validator import parse_scene_document
from app.services.tts import (
    TTSLanguage,
    TTSProvider,
    TTSProviderName,
    create_tts_provider,
    resolve_line_provider_and_voice,
)

logger = logging.getLogger("storytoon.voicer")


class VoicingError(RuntimeError):
    """Base error for project voicing failures."""


class VoicingPreconditionError(VoicingError):
    """Raised when a project cannot be voiced due to status, schema, or cost guard."""


class VoicingLineError(VoicingError):
    """Raised when synthesizing a specific dialogue line fails after prior lines succeeded."""

    def __init__(
        self,
        message: str,
        *,
        scene_id: int,
        line_index: int,
        updated_scene_json: dict[str, Any],
        cause: Exception,
    ) -> None:
        super().__init__(message)
        self.scene_id = scene_id
        self.line_index = line_index
        self.updated_scene_json = updated_scene_json
        self.cause = cause


@dataclass(frozen=True)
class VoicingResult:
    """Completed voicing output for a project's SceneDocument."""

    document: SceneDocument
    synthesized_count: int
    cached_count: int
    total_characters: int


def detect_line_language(text: str, project_language: ProjectLanguage) -> TTSLanguage:
    """Resolve line TTS language; in 'auto' mode, detect Devanagari characters per line."""
    if project_language == "hi":
        return "hi"
    if project_language == "en":
        return "en"
    for ch in text:
        if 0x0900 <= ord(ch) <= 0x097F:
            return "hi"
    return "en"


def count_dialogue_characters(document: SceneDocument) -> int:
    """Count total trimmed dialogue characters across all scenes."""
    return sum(
        len(line.text.strip())
        for scene in document.scenes
        for line in scene.dialogue
    )


def clear_scene_audio_fields(scene_json: dict[str, Any]) -> dict[str, Any]:
    """Return a deep copy of scene_json with all TTS/timeline fields cleared."""
    doc, errors = parse_scene_document(scene_json)
    if errors or doc is None:
        return scene_json
    cleared_scenes = []
    for scene in doc.scenes:
        cleared_lines = [
            line.model_copy(
                update={
                    "audio_path": None,
                    "duration_sec": None,
                    "start_sec": None,
                    "start_frame": None,
                    "end_frame": None,
                }
            )
            for line in scene.dialogue
        ]
        cleared_scenes.append(
            scene.model_copy(update={"dialogue": cleared_lines, "duration_sec": None})
        )
    return doc.model_copy(update={"scenes": cleared_scenes}).model_dump(mode="json")


def voice_project_scenes(
    *,
    scene_json: dict[str, Any],
    project_language: ProjectLanguage,
    library: AssetLibrary,
    settings: Settings,
    provider: TTSProvider | None = None,
    provider_factory: Callable[[TTSProviderName], TTSProvider] | None = None,
    project_id: str | None = None,
) -> VoicingResult:
    """Synthesize every dialogue line in scene_json, enforcing cost guard and caching."""
    document, parse_errors = parse_scene_document(scene_json)
    if parse_errors or document is None:
        joined = "; ".join(parse_errors[:5]) or "Invalid scene_json."
        raise VoicingPreconditionError(f"Cannot voice invalid Scene JSON: {joined}")

    total_chars = count_dialogue_characters(document)
    if total_chars > settings.max_tts_characters_per_project:
        raise VoicingPreconditionError(
            f"Project has {total_chars} dialogue characters, exceeding "
            f"MAX_TTS_CHARACTERS_PER_PROJECT ({settings.max_tts_characters_per_project})."
        )

    provider_cache: dict[TTSProviderName, TTSProvider] = {}

    def _get_provider(name: TTSProviderName) -> TTSProvider:
        if provider is not None:
            return provider
        if name not in provider_cache:
            if provider_factory is not None:
                provider_cache[name] = provider_factory(name)
            else:
                provider_cache[name] = create_tts_provider(name, settings)
        return provider_cache[name]

    updated_scenes = [
        scene.model_copy(update={"dialogue": list(scene.dialogue)})
        for scene in document.scenes
    ]
    synthesized_count = 0
    cached_count = 0

    for scene in updated_scenes:
        for line_idx, line in enumerate(scene.dialogue):
            line_num = line_idx + 1
            try:
                line_lang = detect_line_language(line.text, project_language)
                target_provider_name, voice_id = resolve_line_provider_and_voice(
                    speaker=line.speaker,
                    line_language=line_lang,
                    library=library,
                    settings=settings,
                )
                active_provider = _get_provider(target_provider_name)
                result = active_provider.synthesize(
                    text=line.text,
                    voice=voice_id,
                    language=line_lang,
                )
            except Exception as exc:
                partial_doc = document.model_copy(update={"scenes": updated_scenes})
                raise VoicingLineError(
                    f"Voicing failed at scene {scene.id}, line {line_num} "
                    f"(speaker={line.speaker}): {exc}",
                    scene_id=scene.id,
                    line_index=line_num,
                    updated_scene_json=partial_doc.model_dump(mode="json"),
                    cause=exc,
                ) from exc

            if result.cached:
                cached_count += 1
            else:
                synthesized_count += 1

            scene.dialogue[line_idx] = line.model_copy(
                update={
                    "audio_path": result.audio_path,
                    "duration_sec": result.duration_sec,
                }
            )

    final_doc = document.model_copy(update={"scenes": updated_scenes})
    logger.info(
        "Voiced project_id=%s scenes=%d lines=%d synthesized=%d cached=%d chars=%d",
        project_id or "standalone",
        len(final_doc.scenes),
        synthesized_count + cached_count,
        synthesized_count,
        cached_count,
        total_chars,
    )
    return VoicingResult(
        document=final_doc,
        synthesized_count=synthesized_count,
        cached_count=cached_count,
        total_characters=total_chars,
    )
