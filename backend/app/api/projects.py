import json
import shutil
import uuid
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any, cast

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse
from sqlalchemy import CursorResult, func, or_, select, update
from sqlalchemy.orm import Session

from app.api.assets import (
    AUDIO_FILENAME_PATTERN,
    OUTPUT_FILENAME_PATTERN,
    resolve_strict_storage_file,
)
from app.config import Settings
from app.db import get_db_session
from app.models.project import Project, utc_now
from app.models.user import User
from app.schemas.projects import (
    GenerateProjectRequest,
    JobStage,
    ProjectCreate,
    ProjectLanguage,
    ProjectListResponse,
    ProjectResponse,
    ProjectScenesUpdate,
    ProjectStatus,
    ProjectStatusResponse,
    ProjectUpdate,
    RenderProjectRequest,
    RenderQuality,
    RenderStatusResponse,
    TimelineResponse,
    VoiceProjectRequest,
    VoiceStatus,
    build_output_download_url,
)
from app.schemas.scene import SceneDocument
from app.schemas.timeline import TimelineDocument
from app.services.analyzer import (
    AnalyzerApiError,
    AnalyzerConfigError,
    AnalyzerOutputError,
    analyze_script,
    redact_secret,
)
from app.services.asset_library import AssetLibrary
from app.services.auth import get_current_user
from app.services.render_jobs import (
    ACTIVE_JOB_STAGES,
    ProjectJobRunner,
    RenderAlreadyRunningError,
    cast_job_stage,
    cast_render_status,
)
from app.services.scene_validator import parse_scene_document, validate_against_library
from app.services.timeline import (
    TimelineValidationError,
    build_timeline,
    canonical_json_sha256,
    is_project_timeline_stale,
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


def _get_library(request: Request, user: User) -> AssetLibrary:
    base = cast(AssetLibrary, request.app.state.asset_library)
    for_user = getattr(base, "for_user", None)
    if callable(for_user):
        return cast(AssetLibrary, for_user(user.id))
    return base


def _get_db(request: Request) -> Iterator[Session]:
    yield from get_db_session(_get_settings(request))


def _get_render_runner(request: Request) -> ProjectJobRunner:
    return cast(ProjectJobRunner, request.app.state.render_job_runner)


def _get_owned_project(db: Session, project_id: uuid.UUID, user: User) -> Project:
    """Return owned project or raise 404 (never 403 to avoid leaking existence)."""
    project = db.scalar(
        select(Project).where(Project.id == project_id, Project.user_id == user.id)
    )
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found.")
    return project


def _is_job_active(
    project: Project,
    settings: Settings,
    runner: ProjectJobRunner | None = None,
) -> bool:
    if runner is not None and runner.is_running(project.id):
        return True
    stale_cutoff = utc_now() - timedelta(seconds=settings.render_stale_timeout_sec)
    if project.updated_at <= stale_cutoff:
        return False
    return (
        project.render_status in ("queued", "rendering")
        or project.job_stage in ACTIVE_JOB_STAGES
        or project.status == "analyzing"
        or project.voice_status == "voicing"
    )


def _compute_timeline_staleness(
    project: Project,
    library: AssetLibrary,
    settings: Settings,
) -> tuple[bool, TimelineDocument | None]:
    return is_project_timeline_stale(
        timeline_json=project.timeline_json,
        scene_json=project.scene_json,
        voice_status=project.voice_status,
        library=library,
        settings=settings,
    )


def _compute_render_staleness(
    project: Project,
    timeline_is_stale: bool,
    timeline: TimelineDocument | None,
    settings: Settings,
) -> bool:
    if project.render_status != "done":
        return False
    if project.voice_status != "voiced" or timeline is None or timeline_is_stale:
        return True
    if timeline.source_hash != project.render_timeline_hash:
        return True
    download_url = build_output_download_url(project.render_output_key, project.id)
    if download_url is None or project.render_output_key is None:
        return True
    filename = project.render_output_key.split("/", 1)[1]
    output_file = (settings.storage_dir / "output" / filename).resolve()
    return not output_file.is_file()


def _build_render_status_response(
    project: Project,
    library: AssetLibrary,
    settings: Settings,
) -> RenderStatusResponse:
    timeline_stale, timeline = _compute_timeline_staleness(project, library, settings)
    is_stale = _compute_render_staleness(project, timeline_stale, timeline, settings)
    download_url = (
        None if is_stale else build_output_download_url(project.render_output_key, project.id)
    )
    quality = cast(
        RenderQuality | None,
        project.render_quality if project.render_quality in ("draft", "final") else None,
    )
    return RenderStatusResponse(
        project_id=project.id,
        state=cast_render_status(project.render_status),
        quality=quality,
        scenes_done=project.render_scenes_done,
        scenes_total=project.render_scenes_total,
        error=project.render_error,
        download_key=project.render_output_key,
        download_url=download_url,
        is_stale=is_stale,
    )


def _build_project_status_response(
    project: Project,
    library: AssetLibrary,
    settings: Settings,
) -> ProjectStatusResponse:
    timeline_stale, timeline = _compute_timeline_staleness(project, library, settings)
    is_stale = _compute_render_staleness(project, timeline_stale, timeline, settings)
    download_url = (
        None if is_stale else build_output_download_url(project.render_output_key, project.id)
    )
    stage: JobStage | None = cast_job_stage(project.job_stage)
    error = project.job_error or project.render_error or project.error_message
    return ProjectStatusResponse(
        project_id=project.id,
        job_type=project.job_type,
        stage=stage,
        percent=project.job_percent,
        scenes_done=project.render_scenes_done,
        scenes_total=project.render_scenes_total,
        analysis_status=cast(ProjectStatus, project.status),
        voice_status=cast(VoiceStatus | None, project.voice_status),
        render_status=cast_render_status(project.render_status),
        error=error,
        download_url=download_url,
        is_stale=is_stale,
    )


def _strip_audio_and_timeline_fields(document: SceneDocument) -> dict[str, Any]:
    """Return raw SceneDocument dict stripped of any TTS/timeline timing fields."""
    stripped = document.model_copy(deep=True)
    for scene in stripped.scenes:
        scene.duration_sec = None
        scene.start_frame = None
        scene.end_frame = None
        for line in scene.dialogue:
            line.audio_path = None
            line.duration_sec = None
            line.start_sec = None
            line.start_frame = None
            line.end_frame = None
    return stripped.model_dump(mode="json")


def _invalidate_downstream_after_scene_edit(project: Project) -> None:
    project.voice_status = None
    project.timeline_json = None
    project.render_status = None
    project.render_quality = None
    project.render_scenes_done = 0
    project.render_scenes_total = 0
    project.render_output_key = None
    project.render_timeline_hash = None
    project.render_error = None
    project.render_pid = None
    project.job_type = None
    project.job_stage = None
    project.job_percent = 0
    project.job_error = None
    project.celery_task_id = None


def _delete_project_files(project_id: uuid.UUID, storage_dir: Path) -> None:
    """Remove project-owned timelines, cached scene dirs, and rendered output files."""
    try:
        tl_path = timeline_snapshot_path(storage_dir, project_id)
        tl_path.unlink(missing_ok=True)
    except TimelineValidationError:
        pass

    scenes_dir = (storage_dir / "scenes" / str(project_id)).resolve()
    scenes_root = (storage_dir / "scenes").resolve()
    if scenes_dir.parent == scenes_root and scenes_dir.is_dir() and not scenes_dir.is_symlink():
        shutil.rmtree(scenes_dir, ignore_errors=True)

    output_root = (storage_dir / "output").resolve()
    if output_root.is_dir():
        prefix = f"{project_id}_"
        for entry in output_root.iterdir():
            if (
                entry.is_file()
                and not entry.is_symlink()
                and entry.name.startswith(prefix)
                and entry.name.lower().endswith(".mp4")
            ):
                entry.unlink(missing_ok=True)


def _project_owns_audio_key(project: Project, audio_key: str) -> bool:
    for payload in (project.scene_json, project.timeline_json):
        if not isinstance(payload, dict):
            continue
        scenes = payload.get("scenes")
        if not isinstance(scenes, list):
            continue
        for scene in scenes:
            if not isinstance(scene, dict):
                continue
            for item_key in ("dialogue", "lines"):
                lines = scene.get(item_key)
                if not isinstance(lines, list):
                    continue
                for line in lines:
                    if isinstance(line, dict) and line.get("audio_path") == audio_key:
                        return True
    return False


@router.post("", response_model=ProjectResponse, status_code=201)
def create_project(
    payload: ProjectCreate,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(_get_db),
) -> ProjectResponse:
    """Create a new user-owned project after validating script size and selected characters."""
    settings = _get_settings(request)
    library = _get_library(request, current_user)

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
        user_id=current_user.id,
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


@router.get("", response_model=ProjectListResponse)
def list_projects(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(_get_db),
) -> ProjectListResponse:
    """Return a paginated list of projects owned by the authenticated user."""
    total = int(
        db.scalar(
            select(func.count()).select_from(Project).where(Project.user_id == current_user.id)
        )
        or 0
    )
    rows = list(
        db.scalars(
            select(Project)
            .where(Project.user_id == current_user.id)
            .order_by(Project.created_at.desc(), Project.id.desc())
            .offset(offset)
            .limit(limit)
        )
    )
    return ProjectListResponse(
        items=[ProjectResponse.model_validate(row) for row in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/{project_id}", response_model=ProjectResponse)
def get_project(
    project_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(_get_db),
) -> ProjectResponse:
    """Return a single owned project by ID."""
    project = _get_owned_project(db, project_id, current_user)
    return ProjectResponse.model_validate(project)


@router.patch("/{project_id}", response_model=ProjectResponse)
def update_project(
    project_id: uuid.UUID,
    payload: ProjectUpdate,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(_get_db),
) -> ProjectResponse:
    """Update title, script, language, or selected_characters on an owned project."""
    settings = _get_settings(request)
    library = _get_library(request, current_user)
    runner = _get_render_runner(request)

    project = _get_owned_project(db, project_id, current_user)
    if _is_job_active(project, settings, runner):
        raise HTTPException(
            status_code=409,
            detail="Cannot edit project while an analysis, voicing, or render job is in progress.",
        )

    if payload.script is not None:
        word_count = len(payload.script.split())
        if word_count > settings.max_script_words:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"Script has {word_count} words, exceeding MAX_SCRIPT_WORDS "
                    f"({settings.max_script_words})."
                ),
            )

    if payload.selected_characters is not None:
        unknown_chars = [
            char_id
            for char_id in payload.selected_characters
            if not library.has_character(char_id)
        ]
        if unknown_chars:
            raise HTTPException(
                status_code=422,
                detail=f"Unknown character id(s): {', '.join(unknown_chars)}.",
            )

    content_changed = False
    if payload.title is not None:
        project.title = payload.title
    if payload.script is not None and payload.script != project.script:
        project.script = payload.script
        content_changed = True
    if (
        payload.selected_characters is not None
        and payload.selected_characters != project.selected_characters
    ):
        project.selected_characters = payload.selected_characters
        content_changed = True
    if payload.language is not None and payload.language != project.language:
        project.language = payload.language
        content_changed = True

    if content_changed:
        project.status = "draft"
        project.scene_json = None
        project.warnings = []
        project.error_message = None
        _invalidate_downstream_after_scene_edit(project)

    project.updated_at = utc_now()
    db.commit()
    db.refresh(project)
    return ProjectResponse.model_validate(project)


@router.delete("/{project_id}", status_code=204)
def delete_project(
    project_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(_get_db),
) -> Response:
    """Delete an owned project and cascade-remove its owned files from storage."""
    settings = _get_settings(request)
    runner = _get_render_runner(request)

    project = _get_owned_project(db, project_id, current_user)
    if _is_job_active(project, settings, runner):
        raise HTTPException(
            status_code=409,
            detail="Cannot delete project while a job is in progress; cancel it first.",
        )

    db.delete(project)
    db.commit()
    _delete_project_files(project_id, settings.storage_dir)
    return Response(status_code=204)


@router.put("/{project_id}/scenes", response_model=ProjectResponse)
def update_project_scenes(
    project_id: uuid.UUID,
    payload: ProjectScenesUpdate,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(_get_db),
) -> ProjectResponse:
    """Validate and save user scene edits, invalidating voice, timeline, and render state."""
    settings = _get_settings(request)
    library = _get_library(request, current_user)
    runner = _get_render_runner(request)

    project = _get_owned_project(db, project_id, current_user)
    if _is_job_active(project, settings, runner):
        raise HTTPException(
            status_code=409,
            detail="Cannot edit scenes while an analysis, voicing, or render job is in progress.",
        )

    existing_title = (
        project.scene_json.get("title")
        if isinstance(project.scene_json, dict) and isinstance(project.scene_json.get("title"), str)
        else project.title
    )
    candidate_doc = {
        "title": payload.title if payload.title is not None else existing_title,
        "scenes": payload.scenes,
    }
    doc, parse_errors = parse_scene_document(candidate_doc)
    if parse_errors or doc is None:
        raise HTTPException(
            status_code=422,
            detail="; ".join(parse_errors[:5]) or "Invalid scene document.",
        )

    lib_errors = validate_against_library(doc, library)
    if lib_errors:
        raise HTTPException(
            status_code=422,
            detail="; ".join(lib_errors[:5]),
        )

    project.scene_json = _strip_audio_and_timeline_fields(doc)
    project.status = "analyzed"
    project.warnings = []
    project.error_message = None
    _invalidate_downstream_after_scene_edit(project)
    project.updated_at = utc_now()
    db.commit()
    db.refresh(project)
    return ProjectResponse.model_validate(project)


@router.post("/{project_id}/analyze", response_model=ProjectResponse)
def analyze_project(
    project_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(_get_db),
) -> ProjectResponse:
    """Analyze an owned project's script into Scene JSON using a threadpool worker."""
    settings = _get_settings(request)
    library = _get_library(request, current_user)
    runner = _get_render_runner(request)
    provider = getattr(request.app.state, "llm_provider", None)

    project = _get_owned_project(db, project_id, current_user)

    now = utc_now()
    if _is_job_active(project, settings, runner) and project.status != "analyzing":
        raise HTTPException(
            status_code=409,
            detail="Cannot re-analyze project while a voicing or render job is in progress.",
        )

    stale_cutoff = now - timedelta(seconds=settings.analyzing_stale_timeout_sec)
    claim_stmt = (
        update(Project)
        .where(
            Project.id == project_id,
            Project.user_id == current_user.id,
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
    project.error_message = None
    _invalidate_downstream_after_scene_edit(project)
    project.updated_at = utc_now()
    db.commit()
    db.refresh(project)
    return ProjectResponse.model_validate(project)


@router.post("/{project_id}/voice", response_model=ProjectResponse)
def voice_project(
    project_id: uuid.UUID,
    request: Request,
    payload: VoiceProjectRequest | None = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(_get_db),
) -> ProjectResponse:
    """Synthesize dialogue audio for an owned analyzed project using a threadpool worker."""
    settings = _get_settings(request)
    library = _get_library(request, current_user)
    runner = _get_render_runner(request)
    provider = getattr(request.app.state, "tts_provider", None)

    project = _get_owned_project(db, project_id, current_user)

    now = utc_now()
    if _is_job_active(project, settings, runner) and project.voice_status != "voicing":
        raise HTTPException(
            status_code=409,
            detail="Cannot re-voice project while another job or video render is in progress.",
        )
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
            Project.user_id == current_user.id,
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
    current_user: User = Depends(get_current_user),
    db: Session = Depends(_get_db),
) -> TimelineResponse:
    """Build frame-exact timeline.json from voiced scene_json, persist to DB, and snapshot."""
    settings = _get_settings(request)
    library = _get_library(request, current_user)
    runner = _get_render_runner(request)

    project = _get_owned_project(db, project_id, current_user)
    if _is_job_active(project, settings, runner):
        raise HTTPException(
            status_code=409,
            detail="Cannot rebuild timeline while a job or video render is in progress.",
        )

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
    current_user: User = Depends(get_current_user),
    db: Session = Depends(_get_db),
) -> TimelineResponse:
    """Return authoritative DB timeline_json with staleness and disk-snapshot hash checks."""
    settings = _get_settings(request)
    library = _get_library(request, current_user)

    project = _get_owned_project(db, project_id, current_user)
    if project.timeline_json is None:
        raise HTTPException(status_code=404, detail="Project has no timeline yet.")

    is_stale, timeline = _compute_timeline_staleness(project, library, settings)
    if timeline is None:
        raise HTTPException(status_code=404, detail="Project has no timeline yet.")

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


@router.post("/{project_id}/render", response_model=RenderStatusResponse, status_code=202)
def render_project(
    project_id: uuid.UUID,
    request: Request,
    payload: RenderProjectRequest | None = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(_get_db),
) -> RenderStatusResponse:
    """Queue and run a video render asynchronously via the configured ProjectJobRunner."""
    settings = _get_settings(request)
    library = _get_library(request, current_user)
    runner = _get_render_runner(request)
    options = payload or RenderProjectRequest()

    project = _get_owned_project(db, project_id, current_user)

    if _is_job_active(project, settings, runner):
        raise HTTPException(
            status_code=409,
            detail="Project job or render is already in progress.",
        )

    if project.voice_status != "voiced":
        raise HTTPException(
            status_code=422,
            detail=(
                "Project must have voice_status='voiced' before rendering "
                f"(current voice_status: {project.voice_status})."
            ),
        )
    if project.timeline_json is None:
        raise HTTPException(
            status_code=422,
            detail="Project has no timeline. Build it first with POST /projects/{id}/timeline.",
        )

    timeline_stale, timeline = _compute_timeline_staleness(project, library, settings)
    if timeline is None or timeline_stale:
        raise HTTPException(
            status_code=422,
            detail=(
                "Project timeline is missing or stale. Rebuild it with "
                "POST /projects/{id}/timeline before rendering."
            ),
        )

    if options.quality == "final" and not options.allow_long:
        pixel_ratio = (timeline.width * timeline.height) / (1920 * 1080)
        estimated_sec = 57.0 + timeline.total_frames * 0.406 * pixel_ratio
        if estimated_sec > 3600.0:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"Estimated final render duration ({estimated_sec / 60:.1f} min) exceeds "
                    "60 minutes. Pass allow_long=true to override."
                ),
            )

    try:
        snapshot_file = write_timeline_atomic(timeline, project.id, settings.storage_dir)
    except TimelineValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    try:
        runner.start_render(
            project_id=project.id,
            timeline_path=snapshot_file,
            timeline_source_hash=timeline.source_hash,
            scenes_total=len(timeline.scenes),
            options=options,
        )
    except RenderAlreadyRunningError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    db.expire_all()
    refreshed = _get_owned_project(db, project_id, current_user)
    return _build_render_status_response(refreshed, library, settings)


@router.post("/{project_id}/render/cancel", response_model=RenderStatusResponse)
def cancel_project_render(
    project_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(_get_db),
) -> RenderStatusResponse:
    """Cancel an active project render, kill its process tree, and keep finished clips."""
    settings = _get_settings(request)
    library = _get_library(request, current_user)
    runner = _get_render_runner(request)

    project = _get_owned_project(db, project_id, current_user)
    cancelled = runner.cancel_job(project.id)
    if not cancelled:
        raise HTTPException(
            status_code=409,
            detail="No active render job to cancel for this project.",
        )

    db.expire_all()
    refreshed = _get_owned_project(db, project_id, current_user)
    return _build_render_status_response(refreshed, library, settings)


@router.get("/{project_id}/render", response_model=RenderStatusResponse)
def get_project_render(
    project_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(_get_db),
) -> RenderStatusResponse:
    """Return current render state, progress, error message, download key, and staleness."""
    settings = _get_settings(request)
    library = _get_library(request, current_user)

    project = _get_owned_project(db, project_id, current_user)
    return _build_render_status_response(project, library, settings)


@router.post("/{project_id}/generate", response_model=ProjectStatusResponse, status_code=202)
def generate_project(
    project_id: uuid.UUID,
    request: Request,
    payload: GenerateProjectRequest | None = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(_get_db),
) -> ProjectStatusResponse:
    """Run the full resumable pipeline (analyze -> voice -> timeline -> render) asynchronously."""
    settings = _get_settings(request)
    library = _get_library(request, current_user)
    runner = _get_render_runner(request)
    options = payload or GenerateProjectRequest()

    project = _get_owned_project(db, project_id, current_user)
    if _is_job_active(project, settings, runner):
        raise HTTPException(
            status_code=409,
            detail="A project job or render is already in progress.",
        )

    base_library = cast(AssetLibrary, request.app.state.asset_library)
    llm_provider = getattr(request.app.state, "llm_provider", None)
    tts_provider = getattr(request.app.state, "tts_provider", None)

    try:
        runner.start_generate(
            project_id=project.id,
            options=options,
            library=base_library,
            llm_provider=llm_provider,
            tts_provider=tts_provider,
        )
    except RenderAlreadyRunningError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    db.expire_all()
    refreshed = _get_owned_project(db, project_id, current_user)
    return _build_project_status_response(refreshed, library, settings)


@router.post("/{project_id}/cancel", response_model=ProjectStatusResponse)
def cancel_project_job(
    project_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(_get_db),
) -> ProjectStatusResponse:
    """Cancel an active generate or render job for an owned project."""
    settings = _get_settings(request)
    library = _get_library(request, current_user)
    runner = _get_render_runner(request)

    project = _get_owned_project(db, project_id, current_user)
    if not runner.cancel_job(project.id):
        raise HTTPException(
            status_code=409,
            detail="No active job to cancel for this project.",
        )

    db.expire_all()
    refreshed = _get_owned_project(db, project_id, current_user)
    return _build_project_status_response(refreshed, library, settings)


@router.get("/{project_id}/status", response_model=ProjectStatusResponse)
def get_project_status(
    project_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(_get_db),
) -> ProjectStatusResponse:
    """Return unified stage, percent, scenes_done, errors, and download URL for an owned project."""
    settings = _get_settings(request)
    library = _get_library(request, current_user)
    project = _get_owned_project(db, project_id, current_user)
    return _build_project_status_response(project, library, settings)


@router.get("/{project_id}/media/audio/{filename:path}")
def get_project_audio_media(
    project_id: uuid.UUID,
    filename: str,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(_get_db),
) -> FileResponse:
    """Serve project-owned voiced WAV files after strict ownership and project-reference checks."""
    settings = _get_settings(request)
    project = _get_owned_project(db, project_id, current_user)

    resolved = resolve_strict_storage_file(
        request=request,
        settings=settings,
        subdir="audio",
        filename=filename,
        pattern=AUDIO_FILENAME_PATTERN,
        invalid_detail="Invalid audio filename.",
        missing_detail="Audio file not found.",
    )
    if not _project_owns_audio_key(project, f"audio/{filename}"):
        raise HTTPException(status_code=404, detail="Audio file not found.")
    return FileResponse(path=resolved, media_type="audio/wav")


def _serve_project_download(
    *,
    project_id: uuid.UUID,
    request: Request,
    current_user: User,
    db: Session,
) -> FileResponse:
    settings = _get_settings(request)
    library = _get_library(request, current_user)
    project = _get_owned_project(db, project_id, current_user)

    timeline_stale, timeline = _compute_timeline_staleness(project, library, settings)
    is_stale = _compute_render_staleness(project, timeline_stale, timeline, settings)
    if (
        project.render_status != "done"
        or is_stale
        or not project.render_output_key
        or build_output_download_url(project.render_output_key, project.id) is None
    ):
        raise HTTPException(status_code=404, detail="Rendered video not available.")

    filename = project.render_output_key.split("/", 1)[1]
    resolved = resolve_strict_storage_file(
        request=request,
        settings=settings,
        subdir="output",
        filename=filename,
        pattern=OUTPUT_FILENAME_PATTERN,
        invalid_detail="Invalid output video filename.",
        missing_detail="Rendered video not found.",
    )
    return FileResponse(path=resolved, media_type="video/mp4", filename=filename)


@router.get("/{project_id}/render/download")
def download_project_render(
    project_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(_get_db),
) -> FileResponse:
    """Download the latest non-stale rendered MP4 for an owned project."""
    return _serve_project_download(
        project_id=project_id,
        request=request,
        current_user=current_user,
        db=db,
    )


@router.get("/{project_id}/download")
def download_project_video_alias(
    project_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(_get_db),
) -> FileResponse:
    """Download alias for /projects/{id}/render/download."""
    return _serve_project_download(
        project_id=project_id,
        request=request,
        current_user=current_user,
        db=db,
    )
