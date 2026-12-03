import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any

from celery import Celery
from sqlalchemy import CursorResult, or_, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.config import REPO_ROOT, Settings
from app.db import get_session_factory
from app.models.project import Project, utc_now
from app.schemas.projects import GenerateProjectRequest, RenderProjectRequest
from app.services.asset_library import AssetLibrary
from app.services.llm import LLMProvider
from app.services.render_jobs import (
    ACTIVE_JOB_STAGES,
    ProcessHandle,
    RenderAlreadyRunningError,
    _default_popen,
    execute_generate_pipeline,
    execute_render_subprocess,
    find_orphaned_render_pids,
    is_storytoon_render_process,
    kill_process_tree,
)
from app.services.tts import TTSProvider


@dataclass
class _RuntimeOverrides:
    settings: Settings
    session_factory: sessionmaker[Session]
    renderer_dir: Path
    popen_fn: Callable[..., ProcessHandle]
    kill_fn: Callable[[int], None]
    library: AssetLibrary | None = None
    llm_provider: LLMProvider | None = None
    tts_provider: TTSProvider | None = None


def create_celery_app(
    settings: Settings,
    *,
    eager: bool = False,
    overrides: _RuntimeOverrides | None = None,
) -> Celery:
    """Create configured Celery app for distributed StoryToon render/generate tasks."""
    broker = "memory://" if eager else (settings.redis_url or "redis://localhost:6379/0")
    backend = "cache+memory://" if eager else (settings.redis_url or "redis://localhost:6379/0")
    celery_app = Celery("storytoon", broker=broker, backend=backend)
    celery_app.conf.update(
        task_serializer="json",
        accept_content=["json"],
        result_serializer="json",
        task_always_eager=eager,
        task_eager_propagates=eager,
    )

    def _resolve_runtime() -> _RuntimeOverrides:
        if overrides is not None:
            return overrides
        return _RuntimeOverrides(
            settings=settings,
            session_factory=get_session_factory(settings),
            renderer_dir=(REPO_ROOT / "renderer").resolve(),
            popen_fn=_default_popen,
            kill_fn=kill_process_tree,
        )

    @celery_app.task(name="storytoon.render_project")  # type: ignore[untyped-decorator]
    def render_project_task(
        project_id_str: str,
        timeline_path_str: str,
        options_dict: dict[str, Any],
    ) -> bool:
        rt = _resolve_runtime()
        options = RenderProjectRequest.model_validate(options_dict)
        return execute_render_subprocess(
            settings=rt.settings,
            session_factory=rt.session_factory,
            renderer_dir=rt.renderer_dir,
            project_id=uuid.UUID(project_id_str),
            timeline_path=Path(timeline_path_str),
            options=options,
            popen_fn=rt.popen_fn,
            kill_fn=rt.kill_fn,
            base_percent=0,
            percent_span=95,
        )

    @celery_app.task(name="storytoon.generate_project")  # type: ignore[untyped-decorator]
    def generate_project_task(
        project_id_str: str,
        options_dict: dict[str, Any],
    ) -> bool:
        rt = _resolve_runtime()
        options = GenerateProjectRequest.model_validate(options_dict)
        return execute_generate_pipeline(
            settings=rt.settings,
            session_factory=rt.session_factory,
            renderer_dir=rt.renderer_dir,
            project_id=uuid.UUID(project_id_str),
            options=options,
            base_library=rt.library,
            llm_provider=rt.llm_provider,
            tts_provider=rt.tts_provider,
            popen_fn=rt.popen_fn,
            kill_fn=rt.kill_fn,
        )

    return celery_app


class CeleryJobRunner:
    """Celery + Redis ProjectJobRunner implementation sharing the LocalThreadJobRunner interface."""

    def __init__(
        self,
        *,
        settings: Settings,
        session_factory: sessionmaker[Session],
        repo_root: Path = REPO_ROOT,
        eager: bool = False,
        popen_fn: Callable[..., ProcessHandle] | None = None,
        kill_fn: Callable[[int], None] = kill_process_tree,
        process_inspector: Callable[[int], bool] = is_storytoon_render_process,
        orphan_finder: Callable[[set[int] | None], list[int]] | None = None,
        library: AssetLibrary | None = None,
        llm_provider: LLMProvider | None = None,
        tts_provider: TTSProvider | None = None,
    ) -> None:
        self._settings = settings
        self._session_factory = session_factory
        self._repo_root = repo_root
        self._renderer_dir = (repo_root / "renderer").resolve()
        self._eager = eager
        self._kill_fn = kill_fn
        self._process_inspector = process_inspector
        self._has_custom_orphan_finder = orphan_finder is not None
        self._orphan_finder = orphan_finder or find_orphaned_render_pids
        self._overrides = _RuntimeOverrides(
            settings=settings,
            session_factory=session_factory,
            renderer_dir=self._renderer_dir,
            popen_fn=popen_fn or _default_popen,
            kill_fn=kill_fn,
            library=library,
            llm_provider=llm_provider,
            tts_provider=tts_provider,
        )
        self._celery = create_celery_app(settings, eager=eager, overrides=self._overrides)

    def _claim_project(self, project_id: uuid.UUID, *, values: dict[str, Any]) -> None:
        now = utc_now()
        stale_cutoff = now - timedelta(seconds=self._settings.render_stale_timeout_sec)
        with self._session_factory() as db:
            stmt = (
                update(Project)
                .where(
                    Project.id == project_id,
                    or_(
                        Project.updated_at <= stale_cutoff,
                        (
                            Project.status != "analyzing"
                        )
                        & or_(Project.voice_status.is_(None), Project.voice_status != "voicing")
                        & or_(
                            Project.render_status.is_(None),
                            Project.render_status.notin_(["queued", "rendering"]),
                        )
                        & or_(
                            Project.job_stage.is_(None),
                            Project.job_stage.notin_(list(ACTIVE_JOB_STAGES)),
                        ),
                    ),
                )
                .values(**values, updated_at=now)
            )
            res = db.execute(stmt)
            if not getattr(res, "rowcount", 0):
                db.rollback()
                raise RenderAlreadyRunningError("A project job or render is already in progress.")
            db.commit()

    def is_running(self, project_id: uuid.UUID) -> bool:
        with self._session_factory() as db:
            proj = db.get(Project, project_id)
            if proj is None:
                return False
            stale_cutoff = utc_now() - timedelta(seconds=self._settings.render_stale_timeout_sec)
            if proj.updated_at <= stale_cutoff:
                return False
            return (
                proj.render_status in ("queued", "rendering")
                or proj.job_stage in ACTIVE_JOB_STAGES
                or proj.status == "analyzing"
                or proj.voice_status == "voicing"
            )

    def start_render(
        self,
        *,
        project_id: uuid.UUID,
        timeline_path: Path,
        timeline_source_hash: str,
        scenes_total: int,
        options: RenderProjectRequest,
    ) -> None:
        task_id = uuid.uuid4().hex
        self._claim_project(
            project_id,
            values={
                "render_status": "queued",
                "render_quality": options.quality,
                "render_scenes_done": 0,
                "render_scenes_total": scenes_total,
                "render_output_key": None,
                "render_timeline_hash": timeline_source_hash,
                "render_error": None,
                "render_pid": None,
                "job_type": "render",
                "job_stage": "queued",
                "job_percent": 0,
                "job_error": None,
                "celery_task_id": task_id,
            },
        )
        task = self._celery.tasks["storytoon.render_project"]
        task.apply_async(
            args=[str(project_id), str(timeline_path), options.model_dump(mode="json")],
            task_id=task_id,
        )

    def start_generate(
        self,
        *,
        project_id: uuid.UUID,
        options: GenerateProjectRequest,
        library: AssetLibrary | None = None,
        llm_provider: LLMProvider | None = None,
        tts_provider: TTSProvider | None = None,
    ) -> None:
        if library is not None:
            self._overrides.library = library
        if llm_provider is not None:
            self._overrides.llm_provider = llm_provider
        if tts_provider is not None:
            self._overrides.tts_provider = tts_provider

        task_id = uuid.uuid4().hex
        self._claim_project(
            project_id,
            values={
                "job_type": "generate",
                "job_stage": "queued",
                "job_percent": 0,
                "job_error": None,
                "celery_task_id": task_id,
            },
        )
        task = self._celery.tasks["storytoon.generate_project"]
        task.apply_async(
            args=[str(project_id), options.model_dump(mode="json")],
            task_id=task_id,
        )

    def cancel_job(self, project_id: uuid.UUID) -> bool:
        with self._session_factory() as db:
            project = db.get(Project, project_id)
            if project is None:
                return False
            is_active = (
                project.render_status in ("queued", "rendering")
                or project.job_stage in ACTIVE_JOB_STAGES
                or project.status == "analyzing"
                or project.voice_status == "voicing"
            )
            if not is_active:
                return False
            if project.celery_task_id and not self._eager:
                self._celery.control.revoke(project.celery_task_id, terminate=True)
            if project.render_pid is not None and self._process_inspector(project.render_pid):
                self._kill_fn(project.render_pid)
            updates: dict[str, Any] = {
                "render_pid": None,
                "job_stage": "cancelled",
                "job_error": "Job cancelled by user.",
                "updated_at": utc_now(),
            }
            if project.render_status in ("queued", "rendering"):
                updates["render_status"] = "cancelled"
                updates["render_error"] = "Render cancelled by user."
            stmt: CursorResult[Any] = db.execute(  # type: ignore[assignment]
                update(Project).where(Project.id == project_id).values(**updates)
            )
            db.commit()
            return bool(stmt.rowcount)

    def cancel_render(self, project_id: uuid.UUID) -> bool:
        return self.cancel_job(project_id)

    def recover_stale_jobs(self) -> int:
        recovered = 0
        with self._session_factory() as db:
            stale_rows = list(
                db.scalars(
                    select(Project).where(
                        or_(
                            Project.render_status.in_(["queued", "rendering"]),
                            Project.job_stage.in_(list(ACTIVE_JOB_STAGES)),
                            Project.status == "analyzing",
                            Project.voice_status == "voicing",
                        )
                    )
                )
            )
            for project in stale_rows:
                if project.render_pid is not None and self._process_inspector(project.render_pid):
                    self._kill_fn(project.render_pid)
                if project.status == "analyzing":
                    project.status = "failed"
                    project.error_message = "Analysis interrupted by backend restart."
                if project.voice_status == "voicing":
                    project.voice_status = "voice_failed"
                    project.error_message = "Voicing interrupted by backend restart."
                if project.render_status in ("queued", "rendering"):
                    project.render_status = "failed"
                    project.render_error = "Render interrupted by backend restart."
                if project.job_stage in ACTIVE_JOB_STAGES:
                    project.job_stage = "failed"
                    project.job_error = "Job interrupted by backend restart."
                project.render_pid = None
                project.updated_at = utc_now()
                recovered += 1
            if recovered > 0:
                db.commit()
        if self._settings.app_env != "test" or self._has_custom_orphan_finder:
            for orphan_pid in self._orphan_finder(set()):
                self._kill_fn(orphan_pid)
        return recovered

    def recover_stale_renders(self) -> int:
        return self.recover_stale_jobs()

    def shutdown(self) -> None:
        return None
