import json
import uuid
from collections.abc import Iterator
from datetime import timedelta
from typing import Any, cast

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import CursorResult, or_, update
from sqlalchemy.orm import Session

from app.config import Settings
from app.db import get_db_session
from app.models.project import Project, utc_now
from app.schemas.projects import (
    ProjectCreate,
    ProjectLanguage,
    ProjectResponse,
    TimelineResponse,
    VoiceProjectRequest,
)
from app.schemas.timeline import TimelineDocument
from app.services.analyzer import (
    AnalyzerApiError,
    AnalyzerConfigError,
    AnalyzerOutputError,
    analyze_script,
    redact_secret,
)
from app.services.asset_library import AssetLibrary
from app.services.scene_validator import parse_scene_document
from app.services.timeline import (
    TimelineValidationError,
    build_timeline,
    canonical_json_sha256,
    compute_timeline_source_hash,
    timeline_snapshot_path,
    timeline_snapshot_rel_key,
    write_timeline_atomic,
)
from app.services.tts import TTSApiError, TTSAudioError, TTSConfigError, TTSError
from app.services.voicer import (
    VoicingLineError,
    VoicingPreconditionError,
    voice_project_scenes,
)

router = APIRouter(prefix="/projects", tags=["projects"])


def _get_settings(request: Request) -> Settings:
    return cast(Settings, request.app.state.settings)


def _get_library(request: Request) -> AssetLibrary:
    return cast(AssetLibrary, request.app.state.asset_library)


def _get_db(request: Request) -> Iterator[Session]:
    yield from get_db_session(_get_settings(request))


@router.post("", response_model=ProjectResponse, status_code=201)
def create_project(
    payload: ProjectCreate,
    request: Request,
    db: Session = Depends(_get_db),
) -> ProjectResponse:
    """Create a new project after validating script size and selected characters."""
    settings = _get_settings(request)
    library = _get_library(request)

    word_count = len(payload.script.split())
    if word_count > settings.max_script_words:
        raise HTTPException(
            status_code=422,
            detail=(
                f"Script has {word_count} words, exceeding MAX_SCRIPT_WORDS "
                f"({settings.max_script_words})."
            ),
        )

    unknown_chars = [
        char_id for char_id in payload.selected_characters if not library.has_character(char_id)
    ]
    if unknown_chars:
        raise HTTPException(
            status_code=422,
            detail=f"Unknown character id(s): {', '.join(unknown_chars)}.",
        )

    project = Project(
        title=payload.title,
        script=payload.script,
        language=payload.language,
        selected_characters=payload.selected_characters,
        status="draft",
        warnings=[],
    )
    db.add(project)
    db.commit()
    db.refresh(project)
    return ProjectResponse.model_validate(project)


@router.get("/{project_id}", response_model=ProjectResponse)
def get_project(
    project_id: uuid.UUID,
    db: Session = Depends(_get_db),
) -> ProjectResponse:
    """Return a single project by ID."""
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found.")
    return ProjectResponse.model_validate(project)


@router.post("/{project_id}/analyze", response_model=ProjectResponse)
def analyze_project(
    project_id: uuid.UUID,
    request: Request,
    db: Session = Depends(_get_db),
) -> ProjectResponse:
    """Analyze a project's script into Scene JSON using a threadpool worker."""
    settings = _get_settings(request)
    library = _get_library(request)
    provider = getattr(request.app.state, "llm_provider", None)

    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found.")

    now = utc_now()
    stale_cutoff = now - timedelta(seconds=settings.analyzing_stale_timeout_sec)
    claim_stmt = (
        update(Project)
        .where(
            Project.id == project_id,
            or_(Project.status != "analyzing", Project.updated_at <= stale_cutoff),
        )
        .values(
            status="analyzing",
            error_message=None,
            updated_at=now,
        )
    )
    claim_result = cast(CursorResult[Any], db.execute(claim_stmt))
    if claim_result.rowcount == 0:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Project analysis is already in progress.",
        )
    db.commit()
    db.refresh(project)

    api_key_secrets = settings.llm_api_key_secrets()

    try:
        result = analyze_script(
            script=project.script,
            selected_characters=list(project.selected_characters),
            language=cast(ProjectLanguage, project.language),
            library=library,
            settings=settings,
            provider=provider,
        )
    except AnalyzerConfigError as exc:
        safe_msg = redact_secret(str(exc), api_key_secrets)
        project.status = "failed"
        project.error_message = safe_msg
        project.updated_at = utc_now()
        db.commit()
        raise HTTPException(status_code=503, detail=safe_msg) from exc
    except AnalyzerApiError as exc:
        safe_msg = redact_secret(str(exc), api_key_secrets)
        project.status = "failed"
        project.error_message = safe_msg
        project.updated_at = utc_now()
        db.commit()
        raise HTTPException(status_code=502, detail=safe_msg) from exc
    except AnalyzerOutputError as exc:
        safe_msg = redact_secret(str(exc), api_key_secrets)
        project.status = "failed"
        project.error_message = safe_msg
        project.updated_at = utc_now()
        db.commit()
        raise HTTPException(status_code=422, detail=safe_msg) from exc
    except Exception as exc:
        project.status = "failed"
        project.error_message = "Script analysis failed unexpectedly."
        project.updated_at = utc_now()
        db.commit()
        raise HTTPException(
            status_code=500, detail="Script analysis failed unexpectedly."
        ) from exc

    project.scene_json = result.document.model_dump(mode="json")
    project.warnings = result.warnings
    project.status = result.status
    project.voice_status = None
    project.timeline_json = None
    project.error_message = None
    project.updated_at = utc_now()
    db.commit()
    db.refresh(project)
    return ProjectResponse.model_validate(project)


@router.post("/{project_id}/voice", response_model=ProjectResponse)
def voice_project(
    project_id: uuid.UUID,
    request: Request,
    payload: VoiceProjectRequest | None = None,
    db: Session = Depends(_get_db),
) -> ProjectResponse:
    """Synthesize dialogue audio for an analyzed project using a threadpool worker."""
    settings = _get_settings(request)
    library = _get_library(request)
    provider = getattr(request.app.state, "tts_provider", None)

    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found.")

    now = utc_now()
    stale_cutoff = now - timedelta(seconds=settings.voicing_stale_timeout_sec)
    if project.voice_status == "voicing" and project.updated_at > stale_cutoff:
        raise HTTPException(
            status_code=409,
            detail="Project voicing is already in progress.",
        )

    allow_needs_review = payload.allow_needs_review if payload is not None else False
    if project.status == "needs_review" and not allow_needs_review:
        raise HTTPException(
            status_code=422,
            detail=(
                "Project status is 'needs_review'. Pass allow_needs_review=true "
                "to voice a project that still has validation warnings."
            ),
        )
    if project.status not in ("analyzed", "needs_review"):
        raise HTTPException(
            status_code=422,
            detail=f"Project must be analyzed before voicing (current status: {project.status}).",
        )
    if project.scene_json is None:
        raise HTTPException(
            status_code=422,
            detail="Project has no scene_json to voice.",
        )

    claim_stmt = (
        update(Project)
        .where(
            Project.id == project_id,
            or_(
                Project.voice_status.is_(None),
                Project.voice_status != "voicing",
                Project.updated_at <= stale_cutoff,
            ),
        )
        .values(
            voice_status="voicing",
            timeline_json=None,
            error_message=None,
            updated_at=now,
        )
    )
    claim_result = cast(CursorResult[Any], db.execute(claim_stmt))
    if claim_result.rowcount == 0:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Project voicing is already in progress.",
        )
    db.commit()
    db.refresh(project)

    secret_list = settings.tts_api_key_secrets() + settings.llm_api_key_secrets()

    try:
        voicing_result = voice_project_scenes(
            scene_json=project.scene_json,
            project_language=cast(ProjectLanguage, project.language),
            library=library,
            settings=settings,
            provider=provider,
            project_id=str(project.id),
        )
    except TTSConfigError as exc:
        safe_msg = redact_secret(str(exc), secret_list)
        project.voice_status = "voice_failed"
        project.timeline_json = None
        project.error_message = safe_msg
        project.updated_at = utc_now()
        db.commit()
        raise HTTPException(status_code=503, detail=safe_msg) from exc
    except VoicingPreconditionError as exc:
        safe_msg = redact_secret(str(exc), secret_list)
        project.voice_status = "voice_failed"
        project.timeline_json = None
        project.error_message = safe_msg
        project.updated_at = utc_now()
        db.commit()
        raise HTTPException(status_code=422, detail=safe_msg) from exc
    except VoicingLineError as exc:
        safe_msg = redact_secret(str(exc), secret_list)
        project.scene_json = exc.updated_scene_json
        project.voice_status = "voice_failed"
        project.timeline_json = None
        project.error_message = safe_msg
        project.updated_at = utc_now()
        db.commit()
        cause = exc.cause
        if isinstance(cause, TTSConfigError):
            raise HTTPException(status_code=503, detail=safe_msg) from exc
        if isinstance(cause, (TTSApiError, TTSAudioError)):
            raise HTTPException(status_code=502, detail=safe_msg) from exc
        if isinstance(cause, TTSError):
            raise HTTPException(status_code=422, detail=safe_msg) from exc
        raise HTTPException(status_code=500, detail=safe_msg) from exc
    except Exception as exc:
        project.voice_status = "voice_failed"
        project.timeline_json = None
        project.error_message = "Project voicing failed unexpectedly."
        project.updated_at = utc_now()
        db.commit()
        raise HTTPException(
            status_code=500, detail="Project voicing failed unexpectedly."
        ) from exc

    project.scene_json = voicing_result.document.model_dump(mode="json")
    project.voice_status = "voiced"
    project.timeline_json = None
    project.error_message = None
    project.updated_at = utc_now()
    db.commit()
    db.refresh(project)
    return ProjectResponse.model_validate(project)


@router.post("/{project_id}/timeline", response_model=TimelineResponse)
def build_project_timeline(
    project_id: uuid.UUID,
    request: Request,
    db: Session = Depends(_get_db),
) -> TimelineResponse:
    """Build frame-exact timeline.json from voiced scene_json, persist to DB, and snapshot."""
    settings = _get_settings(request)
    library = _get_library(request)

    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found.")

    if project.voice_status != "voiced":
        raise HTTPException(
            status_code=422,
            detail=(
                "Project must have voice_status='voiced' before building timeline "
                f"(current voice_status: {project.voice_status})."
            ),
        )
    if project.scene_json is None:
        raise HTTPException(status_code=422, detail="Project has no scene_json.")

    scene_doc, parse_errors = parse_scene_document(project.scene_json)
    if parse_errors or scene_doc is None:
        joined = "; ".join(parse_errors[:5]) or "Invalid scene_json."
        raise HTTPException(status_code=422, detail=f"Invalid scene_json: {joined}")

    try:
        timeline = build_timeline(
            scene_doc,
            library,
            settings,
            voice_status=project.voice_status,
        )
    except TimelineValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    write_timeline_atomic(timeline, project.id, settings.storage_dir)
    project.timeline_json = timeline.model_dump(mode="json")
    project.updated_at = utc_now()
    db.commit()

    return TimelineResponse(
        project_id=project.id,
        timeline=timeline,
        snapshot_path=timeline_snapshot_rel_key(project.id),
        is_stale=False,
        error=None,
    )


@router.get("/{project_id}/timeline", response_model=TimelineResponse)
def get_project_timeline(
    project_id: uuid.UUID,
    request: Request,
    db: Session = Depends(_get_db),
) -> TimelineResponse:
    """Return authoritative DB timeline_json with staleness and disk-snapshot hash checks."""
    settings = _get_settings(request)
    library = _get_library(request)

    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found.")
    if project.timeline_json is None:
        raise HTTPException(status_code=404, detail="Project has no timeline yet.")

    timeline = TimelineDocument.model_validate(project.timeline_json)
    is_stale = project.voice_status != "voiced" or project.scene_json is None
    if not is_stale and project.scene_json is not None:
        scene_doc, parse_errors = parse_scene_document(project.scene_json)
        if parse_errors or scene_doc is None:
            is_stale = True
        else:
            current_hash = compute_timeline_source_hash(scene_doc, library, settings)
            is_stale = current_hash != timeline.source_hash

    snapshot_rel = timeline_snapshot_rel_key(project.id)
    snapshot_error: str | None = None
    try:
        snapshot_file = timeline_snapshot_path(settings.storage_dir, project.id)
    except TimelineValidationError as exc:
        snapshot_error = str(exc)
    else:
        db_canonical_hash = canonical_json_sha256(timeline.model_dump(mode="json"))
        if not snapshot_file.is_file():
            snapshot_error = (
                f"Timeline snapshot on disk ({snapshot_rel}) is missing; "
                "rebuild with POST /projects/{id}/timeline."
            )
        else:
            try:
                disk_payload = json.loads(snapshot_file.read_text(encoding="utf-8"))
                disk_doc = TimelineDocument.model_validate(disk_payload)
                disk_canonical_hash = canonical_json_sha256(disk_doc.model_dump(mode="json"))
            except Exception:
                snapshot_error = (
                    f"Timeline snapshot on disk ({snapshot_rel}) is invalid or corrupt; "
                    "rebuild with POST /projects/{id}/timeline."
                )
            else:
                if (
                    disk_canonical_hash != db_canonical_hash
                    or disk_doc.source_hash != timeline.source_hash
                ):
                    snapshot_error = (
                        f"Timeline snapshot on disk ({snapshot_rel}) hash does not match "
                        "authoritative database timeline_json; rebuild with "
                        "POST /projects/{id}/timeline."
                    )

    return TimelineResponse(
        project_id=project.id,
        timeline=timeline,
        snapshot_path=snapshot_rel,
        is_stale=is_stale,
        error=snapshot_error,
    )
