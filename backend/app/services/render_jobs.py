import json
import logging
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import IO, Any, Protocol, cast

from sqlalchemy import CursorResult, or_, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.config import REPO_ROOT, Settings
from app.db import ping_database
from app.models.project import Project, utc_now
from app.schemas.projects import (
    GenerateProjectRequest,
    JobStage,
    ProjectLanguage,
    RenderProjectRequest,
    RenderStatus,
    build_output_download_url,
)
from app.services.analyzer import analyze_script
from app.services.asset_library import AssetLibrary
from app.services.http_retry import redact_secret
from app.services.llm import LLMProvider
from app.services.scene_validator import parse_scene_document
from app.services.timeline import (
    TimelineValidationError,
    build_timeline,
    is_project_timeline_stale,
    write_timeline_atomic,
)
from app.services.tts import TTSProvider
from app.services.voicer import VoicingLineError, voice_project_scenes

logger = logging.getLogger("storytoon.render_jobs")

_OUTPUT_FILENAME_LINE_RE = re.compile(r"\bout=storage/output/([^\s]+)")
_VALID_OUTPUT_REL_RE = re.compile(
    r"^output/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}_[0-9a-f]{16}\.mp4$"
)
_RENDER_CMD_MARKERS = ("render-project.ts", "render-worker.ts", "render-scene.ts")
ACTIVE_JOB_STAGES = (
    "queued",
    "analyzing",
    "voicing",
    "building_timeline",
    "rendering_scenes",
    "concatenating",
)


class RenderAlreadyRunningError(RuntimeError):
    """Raised when a render or pipeline job is already active for the given project."""


class ProcessHandle(Protocol):
    """Minimal process handle satisfied by subprocess.Popen[str] and test fakes."""

    @property
    def pid(self) -> int: ...

    @property
    def stdout(self) -> IO[str] | None: ...

    @property
    def stderr(self) -> IO[str] | None: ...

    def wait(self) -> int: ...


@dataclass
class _ActiveJob:
    project_id: uuid.UUID
    cancel_event: threading.Event
    thread: threading.Thread | None = None
    process: ProcessHandle | None = None


class ProjectJobRunner(Protocol):
    """Queue-agnostic interface for scheduling, monitoring, and cancelling project/render jobs."""

    def start_render(
        self,
        *,
        project_id: uuid.UUID,
        timeline_path: Path,
        timeline_source_hash: str,
        scenes_total: int,
        options: RenderProjectRequest,
    ) -> None:
        """Start an asynchronous render job for a project."""
        ...

    def start_generate(
        self,
        *,
        project_id: uuid.UUID,
        options: GenerateProjectRequest,
        library: AssetLibrary | None = None,
        llm_provider: LLMProvider | None = None,
        tts_provider: TTSProvider | None = None,
    ) -> None:
        """Start an asynchronous end-to-end generate pipeline (analyze->voice->timeline->render)."""
        ...

    def cancel_job(self, project_id: uuid.UUID) -> bool:
        """Cancel an active render or generate job and kill its process tree cleanly."""
        ...

    def cancel_render(self, project_id: uuid.UUID) -> bool:
        """Alias for cancel_job preserving Phase 8 callers."""
        ...

    def is_running(self, project_id: uuid.UUID) -> bool:
        """Return True if a local worker currently owns an active job for this project."""
        ...

    def recover_stale_jobs(self) -> int:
        """Mark interrupted DB jobs/renders failed and terminate orphaned render processes."""
        ...

    def recover_stale_renders(self) -> int:
        """Alias for recover_stale_jobs preserving Phase 8 callers."""
        ...

    def shutdown(self) -> None:
        """Terminate active local workers cleanly on backend shutdown."""
        ...


RenderJobRunner = ProjectJobRunner


def kill_process_tree(pid: int) -> None:
    """Terminate a process and all descendant child processes (Chrome/FFmpeg)."""
    if pid <= 0:
        return
    if sys.platform == "win32":
        taskkill_exe = shutil.which("taskkill") or "taskkill"
        subprocess.run(  # noqa: S603
            [taskkill_exe, "/PID", str(pid), "/T", "/F"],
            capture_output=True,
            check=False,
        )
        return
    try:
        os.killpg(pid, signal.SIGKILL)
    except OSError:
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass


def _inspect_process_cmdline_windows(pid: int) -> str | None:
    if pid <= 0:
        return None
    ps_exe = shutil.which("powershell")
    if ps_exe is None:
        return None
    ps_cmd = (
        f"Get-CimInstance Win32_Process -Filter 'ProcessId={pid}' "
        "| Select-Object -ExpandProperty CommandLine"
    )
    try:
        proc = subprocess.run(  # noqa: S603
            [ps_exe, "-NoProfile", "-Command", ps_cmd],
            capture_output=True,
            text=True,
            check=False,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    text = proc.stdout.strip()
    return text or None


def is_storytoon_render_process(pid: int) -> bool:
    """Return True if pid is currently running a StoryToon render CLI script."""
    if pid <= 0:
        return False
    if sys.platform == "win32":
        cmdline = _inspect_process_cmdline_windows(pid)
        if not cmdline:
            return False
        return any(marker in cmdline for marker in _RENDER_CMD_MARKERS)
    proc_cmdline = Path(f"/proc/{pid}/cmdline")
    try:
        raw = proc_cmdline.read_bytes().replace(b"\x00", b" ").decode("utf-8", errors="ignore")
    except OSError:
        return False
    return any(marker in raw for marker in _RENDER_CMD_MARKERS)


def find_orphaned_render_pids(active_pids: set[int] | None = None) -> list[int]:
    """Return PIDs of orphaned local StoryToon render CLI processes not in active_pids."""
    excluded = active_pids or set()
    excluded.add(os.getpid())
    found: list[int] = []

    if sys.platform == "win32":
        ps_exe = shutil.which("powershell")
        if ps_exe is None:
            return []
        ps_cmd = (
            "Get-CimInstance Win32_Process | Where-Object { "
            "$_.CommandLine -and ("
            "$_.CommandLine -like '*render-project.ts*' -or "
            "$_.CommandLine -like '*render-worker.ts*' -or "
            "$_.CommandLine -like '*render-scene.ts*'"
            ") } | Select-Object -ExpandProperty ProcessId"
        )
        try:
            proc = subprocess.run(  # noqa: S603
                [ps_exe, "-NoProfile", "-Command", ps_cmd],
                capture_output=True,
                text=True,
                check=False,
                timeout=15,
            )
        except (OSError, subprocess.SubprocessError):
            logger.warning("Orphaned render process scan timed out or failed; skipping.")
            return []
        if proc.returncode == 0:
            for line in proc.stdout.splitlines():
                line = line.strip()
                if line.isdigit():
                    pid = int(line)
                    if pid not in excluded:
                        found.append(pid)
        return found

    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        if pid in excluded:
            continue
        try:
            cmd = (entry / "cmdline").read_bytes().replace(b"\x00", b" ").decode("utf-8", "ignore")
        except OSError:
            continue
        if any(marker in cmd for marker in _RENDER_CMD_MARKERS):
            found.append(pid)
    return found


def build_render_cli_args(
    *,
    timeline_path: Path,
    project_id: uuid.UUID,
    options: RenderProjectRequest,
) -> list[str]:
    """Build strictly validated argv list for renderer/src/cli/render-project.ts."""
    args = [
        shutil.which("node") or "node",
        "--experimental-strip-types",
        "src/cli/render-project.ts",
        "--timeline",
        str(timeline_path),
        "--project-id",
        str(project_id),
        "--quality",
        options.quality,
        "--progress-jsonl",
    ]
    if options.subtitles:
        args.append("--subtitles")
    if options.watermark:
        args.append("--watermark")
    if options.no_music:
        args.append("--no-music")
    if options.no_sfx:
        args.append("--no-sfx")
    if options.allow_long:
        args.append("--allow-long")
    return args


def build_render_subprocess_env(settings: Settings) -> dict[str, str]:
    """Construct child environment carrying laptop-safety and cache limits."""
    env = dict(os.environ)
    env["RENDER_CONCURRENCY"] = str(settings.render_concurrency)
    env["MAX_RENDER_WORKERS"] = str(settings.max_render_workers)
    env["RENDER_COOLDOWN_SEC"] = str(settings.render_cooldown_sec)
    env["SCENE_CACHE_MAX_MB"] = str(settings.scene_cache_max_mb)
    env["MIN_FREE_DISK_MB"] = str(settings.min_free_disk_mb)
    env["OUTPUT_RETENTION_PER_PROJECT"] = str(settings.output_retention_per_project)
    return env


def parse_render_output_key(stdout_lines: list[str]) -> str | None:
    """Extract and validate relative output/<uuid>_<hash>.mp4 key from CLI summary line."""
    for line in reversed(stdout_lines):
        if line.startswith("PROJECT_RENDER_OK "):
            match = _OUTPUT_FILENAME_LINE_RE.search(line)
            if match:
                rel_key = f"output/{match.group(1)}"
                if _VALID_OUTPUT_REL_RE.match(rel_key):
                    return rel_key
    return None


def _default_popen(
    args: list[str],
    *,
    cwd: Path,
    env: dict[str, str],
) -> subprocess.Popen[str]:
    kwargs: dict[str, Any] = {
        "cwd": str(cwd),
        "env": env,
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
    }
    if sys.platform == "win32":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    else:
        kwargs["start_new_session"] = True
    return subprocess.Popen(args, **kwargs)  # noqa: S603


def _update_project_db(
    session_factory: sessionmaker[Session],
    project_id: uuid.UUID,
    **values: Any,
) -> None:
    with session_factory() as db:
        db.execute(
            update(Project)
            .where(Project.id == project_id)
            .values(**values, updated_at=utc_now())
        )
        db.commit()


def _all_redaction_secrets(settings: Settings) -> list[str]:
    secrets = settings.llm_api_key_secrets() + settings.tts_api_key_secrets()
    if settings.jwt_secret_key is not None:
        jwt_val = settings.jwt_secret_key.get_secret_value().strip()
        if jwt_val:
            secrets.append(jwt_val)
    return secrets


def execute_render_subprocess(
    *,
    settings: Settings,
    session_factory: sessionmaker[Session],
    renderer_dir: Path,
    project_id: uuid.UUID,
    timeline_path: Path,
    options: RenderProjectRequest,
    popen_fn: Callable[..., ProcessHandle] = _default_popen,
    kill_fn: Callable[[int], None] = kill_process_tree,
    cancel_event: threading.Event | None = None,
    on_process_started: Callable[[ProcessHandle], None] | None = None,
    base_percent: int = 0,
    percent_span: int = 95,
) -> bool:
    """Run renderer/src/cli/render-project.ts, stream progress to DB, and return True on success."""
    stdout_lines: list[str] = []
    stderr_tail = ""

    def _is_cancelled() -> bool:
        if cancel_event is not None and cancel_event.is_set():
            return True
        with session_factory() as db:
            row = db.get(Project, project_id)
            return row is not None and row.job_stage == "cancelled"

    if _is_cancelled():
        _update_project_db(
            session_factory,
            project_id,
            render_status="cancelled",
            render_error="Render cancelled by user.",
            render_pid=None,
            job_stage="cancelled",
            job_error="Render cancelled by user.",
        )
        return False

    cmd = build_render_cli_args(
        timeline_path=timeline_path,
        project_id=project_id,
        options=options,
    )
    env = build_render_subprocess_env(settings)
    proc = popen_fn(cmd, cwd=renderer_dir, env=env)
    if on_process_started is not None:
        on_process_started(proc)

    _update_project_db(
        session_factory,
        project_id,
        render_status="rendering",
        render_pid=proc.pid,
        job_stage="rendering_scenes",
        job_percent=base_percent,
    )

    if _is_cancelled():
        kill_fn(proc.pid)

    if proc.stdout is not None:
        for raw_line in proc.stdout:
            line = raw_line.strip()
            if not line:
                continue
            stdout_lines.append(line)
            if line.startswith("{"):
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(event, dict) and event.get("type") == "progress":
                    done = int(event.get("scenesDone", 0))
                    total = int(event.get("scenesTotal", 0))
                    phase = event.get("phase")
                    if phase == "concatenating":
                        stage: JobStage = "concatenating"
                        pct = 95
                    else:
                        stage = "rendering_scenes"
                        ratio = done / max(1, total)
                        pct = min(94, base_percent + int(percent_span * ratio))
                    _update_project_db(
                        session_factory,
                        project_id,
                        render_scenes_done=done,
                        render_scenes_total=total,
                        job_stage=stage,
                        job_percent=pct,
                    )

    if proc.stderr is not None:
        stderr_tail = proc.stderr.read().strip()

    returncode = proc.wait()

    if _is_cancelled():
        _update_project_db(
            session_factory,
            project_id,
            render_status="cancelled",
            render_error="Render cancelled by user.",
            render_pid=None,
            job_stage="cancelled",
            job_error="Render cancelled by user.",
        )
        return False

    if returncode != 0:
        raw_err = stderr_tail or (stdout_lines[-1] if stdout_lines else "Render failed.")
        safe_err = redact_secret(raw_err[-500:], _all_redaction_secrets(settings))
        _update_project_db(
            session_factory,
            project_id,
            render_status="failed",
            render_error=safe_err,
            render_pid=None,
            job_stage="failed",
            job_error=safe_err,
        )
        return False

    output_key = parse_render_output_key(stdout_lines)
    if output_key is None or build_output_download_url(output_key, project_id) is None:
        msg = "Render exited cleanly without a valid output file path."
        _update_project_db(
            session_factory,
            project_id,
            render_status="failed",
            render_error=msg,
            render_pid=None,
            job_stage="failed",
            job_error=msg,
        )
        return False

    with session_factory() as db:
        project = db.get(Project, project_id)
        total = project.render_scenes_total if project is not None else 0
        db.execute(
            update(Project)
            .where(Project.id == project_id)
            .values(
                render_status="done",
                render_scenes_done=total,
                render_output_key=output_key,
                render_error=None,
                render_pid=None,
                job_stage="done",
                job_percent=100,
                job_error=None,
                updated_at=utc_now(),
            )
        )
        db.commit()
    return True


def execute_generate_pipeline(
    *,
    settings: Settings,
    session_factory: sessionmaker[Session],
    renderer_dir: Path,
    project_id: uuid.UUID,
    options: GenerateProjectRequest,
    base_library: AssetLibrary | None = None,
    llm_provider: LLMProvider | None = None,
    tts_provider: TTSProvider | None = None,
    popen_fn: Callable[..., ProcessHandle] = _default_popen,
    kill_fn: Callable[[int], None] = kill_process_tree,
    cancel_event: threading.Event | None = None,
    on_process_started: Callable[[ProcessHandle], None] | None = None,
) -> bool:
    """Execute resumable analyze -> voice -> build_timeline -> render pipeline for project_id."""

    def _is_cancelled() -> bool:
        if cancel_event is not None and cancel_event.is_set():
            return True
        with session_factory() as db:
            row = db.get(Project, project_id)
            return row is not None and row.job_stage == "cancelled"

    def _fail_job(msg: str, **extra: Any) -> bool:
        safe = redact_secret(msg[-500:], _all_redaction_secrets(settings))
        _update_project_db(
            session_factory,
            project_id,
            job_stage="failed",
            job_error=safe,
            **extra,
        )
        return False

    with session_factory() as db:
        project = db.get(Project, project_id)
        if project is None:
            return False
        user_id = project.user_id
        project_script = project.script
        project_language = cast(ProjectLanguage, project.language)
        selected_characters = list(project.selected_characters)
        current_status = project.status
        current_voice_status = project.voice_status
        current_scene_json = project.scene_json
        current_timeline_json = project.timeline_json

    root_lib = base_library or AssetLibrary.load(settings.assets_dir)
    library = root_lib.for_user(user_id)

    # 1. Analyze stage (resumable if already analyzed or allowed needs_review).
    if _is_cancelled():
        _update_project_db(
            session_factory, project_id, job_stage="cancelled", job_error="Job cancelled by user."
        )
        return False

    needs_analyze = current_scene_json is None or current_status not in (
        ("analyzed", "needs_review") if options.allow_needs_review else ("analyzed",)
    )
    if needs_analyze:
        _update_project_db(
            session_factory,
            project_id,
            status="analyzing",
            job_stage="analyzing",
            job_percent=10,
            error_message=None,
        )
        try:
            analysis = analyze_script(
                script=project_script,
                selected_characters=selected_characters,
                language=project_language,
                library=library,
                settings=settings,
                provider=llm_provider,
            )
        except Exception as exc:
            safe_err = redact_secret(str(exc)[-500:], _all_redaction_secrets(settings))
            return _fail_job(
                str(exc) or "Script analysis failed.",
                status="failed",
                error_message=safe_err,
            )

        if analysis.status == "needs_review" and not options.allow_needs_review:
            scene_dump = analysis.document.model_dump(mode="json")
            _update_project_db(
                session_factory,
                project_id,
                scene_json=scene_dump,
                warnings=analysis.warnings,
                status="needs_review",
                voice_status=None,
                timeline_json=None,
            )
            return _fail_job(
                "Script analysis returned status 'needs_review'. "
                "Review warnings or pass allow_needs_review=true."
            )

        current_scene_json = analysis.document.model_dump(mode="json")
        current_voice_status = None
        current_timeline_json = None
        _update_project_db(
            session_factory,
            project_id,
            scene_json=current_scene_json,
            warnings=analysis.warnings,
            status=analysis.status,
            voice_status=None,
            timeline_json=None,
            error_message=None,
        )

    # 2. Voice stage (resumable: skips if voiced; Fake/TTS cache skips completed lines on retry).
    if _is_cancelled():
        _update_project_db(
            session_factory, project_id, job_stage="cancelled", job_error="Job cancelled by user."
        )
        return False

    if current_voice_status != "voiced":
        if current_scene_json is None:
            return _fail_job("Project has no scene_json to voice.")
        _update_project_db(
            session_factory,
            project_id,
            voice_status="voicing",
            timeline_json=None,
            job_stage="voicing",
            job_percent=25,
            error_message=None,
        )
        try:
            voiced = voice_project_scenes(
                scene_json=current_scene_json,
                project_language=project_language,
                library=library,
                settings=settings,
                provider=tts_provider,
                project_id=str(project_id),
            )
        except VoicingLineError as exc:
            safe = redact_secret(str(exc)[-500:], _all_redaction_secrets(settings))
            return _fail_job(
                safe,
                scene_json=exc.updated_scene_json,
                voice_status="voice_failed",
                timeline_json=None,
                error_message=safe,
            )
        except Exception as exc:
            safe = redact_secret(str(exc)[-500:], _all_redaction_secrets(settings))
            return _fail_job(
                safe,
                voice_status="voice_failed",
                timeline_json=None,
                error_message=safe,
            )

        current_scene_json = voiced.document.model_dump(mode="json")
        current_voice_status = "voiced"
        current_timeline_json = None
        _update_project_db(
            session_factory,
            project_id,
            scene_json=current_scene_json,
            voice_status="voiced",
            timeline_json=None,
            error_message=None,
        )

    # 3. Timeline stage (resumable if current timeline hash is already fresh).
    if _is_cancelled():
        _update_project_db(
            session_factory, project_id, job_stage="cancelled", job_error="Job cancelled by user."
        )
        return False

    _update_project_db(
        session_factory,
        project_id,
        job_stage="building_timeline",
        job_percent=40,
    )
    stale_tl, timeline_doc = is_project_timeline_stale(
        timeline_json=current_timeline_json,
        scene_json=current_scene_json,
        voice_status=current_voice_status,
        library=library,
        settings=settings,
    )
    if timeline_doc is None or stale_tl:
        scene_doc, parse_errors = parse_scene_document(current_scene_json)
        if parse_errors or scene_doc is None:
            return _fail_job("Invalid scene_json before timeline build.")
        try:
            timeline_doc = build_timeline(
                scene_doc,
                library,
                settings,
                voice_status="voiced",
            )
            snapshot_file = write_timeline_atomic(timeline_doc, project_id, settings.storage_dir)
        except TimelineValidationError as exc:
            return _fail_job(str(exc))
        _update_project_db(
            session_factory,
            project_id,
            timeline_json=timeline_doc.model_dump(mode="json"),
        )
    else:
        snapshot_file = write_timeline_atomic(timeline_doc, project_id, settings.storage_dir)

    if options.quality == "final" and not options.allow_long:
        pixel_ratio = (timeline_doc.width * timeline_doc.height) / (1920 * 1080)
        estimated_sec = 57.0 + timeline_doc.total_frames * 0.406 * pixel_ratio
        if estimated_sec > 3600.0:
            return _fail_job(
                f"Estimated final render duration ({estimated_sec / 60:.1f} min) exceeds "
                "60 minutes. Pass allow_long=true to override."
            )

    # 4. Render stage (per-scene cache + exact-sync concat).
    _update_project_db(
        session_factory,
        project_id,
        render_status="queued",
        render_quality=options.quality,
        render_scenes_done=0,
        render_scenes_total=len(timeline_doc.scenes),
        render_output_key=None,
        render_timeline_hash=timeline_doc.source_hash,
        render_error=None,
        render_pid=None,
    )
    return execute_render_subprocess(
        settings=settings,
        session_factory=session_factory,
        renderer_dir=renderer_dir,
        project_id=project_id,
        timeline_path=snapshot_file,
        options=options,
        popen_fn=popen_fn,
        kill_fn=kill_fn,
        cancel_event=cancel_event,
        on_process_started=on_process_started,
        base_percent=40,
        percent_span=50,
    )


class LocalThreadJobRunner:
    """Thread + child-process ProjectJobRunner implementation for single-node local execution."""

    def __init__(
        self,
        *,
        settings: Settings,
        session_factory: sessionmaker[Session],
        repo_root: Path = REPO_ROOT,
        popen_fn: Callable[..., ProcessHandle] | None = None,
        kill_fn: Callable[[int], None] = kill_process_tree,
        process_inspector: Callable[[int], bool] = is_storytoon_render_process,
        orphan_finder: Callable[[set[int] | None], list[int]] | None = None,
    ) -> None:
        self._settings = settings
        self._session_factory = session_factory
        self._repo_root = repo_root
        self._renderer_dir = (repo_root / "renderer").resolve()
        self._popen_fn = popen_fn or _default_popen
        self._kill_fn = kill_fn
        self._process_inspector = process_inspector
        self._has_custom_orphan_finder = orphan_finder is not None
        self._orphan_finder = orphan_finder or find_orphaned_render_pids
        self._lock = threading.Lock()
        self._active: dict[uuid.UUID, _ActiveJob] = {}

    def is_running(self, project_id: uuid.UUID) -> bool:
        with self._lock:
            return project_id in self._active

    def _claim_project(
        self,
        project_id: uuid.UUID,
        *,
        values: dict[str, Any],
    ) -> None:
        now = utc_now()
        stale_cutoff = now - timedelta(seconds=self._settings.render_stale_timeout_sec)
        with self._session_factory() as db:
            claim_stmt = (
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
            claim_res = db.execute(claim_stmt)
            if not getattr(claim_res, "rowcount", 0):
                db.rollback()
                raise RenderAlreadyRunningError("A project job or render is already in progress.")
            db.commit()

    def start_render(
        self,
        *,
        project_id: uuid.UUID,
        timeline_path: Path,
        timeline_source_hash: str,
        scenes_total: int,
        options: RenderProjectRequest,
    ) -> None:
        job = _ActiveJob(project_id=project_id, cancel_event=threading.Event())
        with self._lock:
            if project_id in self._active:
                raise RenderAlreadyRunningError("A render job is already running for this project.")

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
                    "celery_task_id": None,
                },
            )

            thread = threading.Thread(
                target=self._run_render_worker,
                args=(job, timeline_path, options),
                name=f"storytoon-render-{project_id}",
                daemon=True,
            )
            job.thread = thread
            self._active[project_id] = job
            thread.start()

    def start_generate(
        self,
        *,
        project_id: uuid.UUID,
        options: GenerateProjectRequest,
        library: AssetLibrary | None = None,
        llm_provider: LLMProvider | None = None,
        tts_provider: TTSProvider | None = None,
    ) -> None:
        job = _ActiveJob(project_id=project_id, cancel_event=threading.Event())
        with self._lock:
            if project_id in self._active:
                raise RenderAlreadyRunningError("A job is already running for this project.")

            self._claim_project(
                project_id,
                values={
                    "job_type": "generate",
                    "job_stage": "queued",
                    "job_percent": 0,
                    "job_error": None,
                    "celery_task_id": None,
                },
            )

            thread = threading.Thread(
                target=self._run_generate_worker,
                args=(job, options, library, llm_provider, tts_provider),
                name=f"storytoon-generate-{project_id}",
                daemon=True,
            )
            job.thread = thread
            self._active[project_id] = job
            thread.start()

    def _run_render_worker(
        self,
        job: _ActiveJob,
        timeline_path: Path,
        options: RenderProjectRequest,
    ) -> None:
        def _bind_proc(proc: ProcessHandle) -> None:
            with self._lock:
                job.process = proc

        try:
            execute_render_subprocess(
                settings=self._settings,
                session_factory=self._session_factory,
                renderer_dir=self._renderer_dir,
                project_id=job.project_id,
                timeline_path=timeline_path,
                options=options,
                popen_fn=self._popen_fn,
                kill_fn=self._kill_fn,
                cancel_event=job.cancel_event,
                on_process_started=_bind_proc,
                base_percent=0,
                percent_span=95,
            )
        except Exception as exc:
            self._handle_worker_crash(job, exc)
        finally:
            with self._lock:
                self._active.pop(job.project_id, None)

    def _run_generate_worker(
        self,
        job: _ActiveJob,
        options: GenerateProjectRequest,
        library: AssetLibrary | None,
        llm_provider: LLMProvider | None,
        tts_provider: TTSProvider | None,
    ) -> None:
        def _bind_proc(proc: ProcessHandle) -> None:
            with self._lock:
                job.process = proc

        try:
            execute_generate_pipeline(
                settings=self._settings,
                session_factory=self._session_factory,
                renderer_dir=self._renderer_dir,
                project_id=job.project_id,
                options=options,
                base_library=library,
                llm_provider=llm_provider,
                tts_provider=tts_provider,
                popen_fn=self._popen_fn,
                kill_fn=self._kill_fn,
                cancel_event=job.cancel_event,
                on_process_started=_bind_proc,
            )
        except Exception as exc:
            self._handle_worker_crash(job, exc)
        finally:
            with self._lock:
                self._active.pop(job.project_id, None)

    def _handle_worker_crash(self, job: _ActiveJob, exc: Exception) -> None:
        if job.cancel_event.is_set():
            _update_project_db(
                self._session_factory,
                job.project_id,
                render_status="cancelled",
                render_error="Render cancelled by user.",
                render_pid=None,
                job_stage="cancelled",
                job_error="Job cancelled by user.",
            )
            return
        logger.exception("Job crashed for project %s", job.project_id)
        safe_msg = redact_secret(
            str(exc)[-500:] or "Unexpected job runner failure.",
            _all_redaction_secrets(self._settings),
        )
        _update_project_db(
            self._session_factory,
            job.project_id,
            render_status="failed",
            render_error=safe_msg,
            render_pid=None,
            job_stage="failed",
            job_error=safe_msg,
        )

    def cancel_job(self, project_id: uuid.UUID) -> bool:
        with self._lock:
            job = self._active.get(project_id)

        if job is not None:
            job.cancel_event.set()
            proc = job.process
            if proc is not None and proc.pid:
                self._kill_fn(proc.pid)
            if job.thread is not None and job.thread.is_alive():
                job.thread.join(timeout=3.0)
            _update_project_db(
                self._session_factory,
                project_id,
                render_status="cancelled",
                render_error="Render cancelled by user.",
                render_pid=None,
                job_stage="cancelled",
                job_error="Job cancelled by user.",
            )
            return True

        with self._session_factory() as db:
            project = db.get(Project, project_id)
            if project is None:
                return False
            is_active_db = (
                project.render_status in ("queued", "rendering")
                or project.job_stage in ACTIVE_JOB_STAGES
                or project.status == "analyzing"
                or project.voice_status == "voicing"
            )
            if not is_active_db:
                return False
            pid = project.render_pid
            if pid is not None and self._process_inspector(pid):
                self._kill_fn(pid)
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
        with self._lock:
            active_pids = {
                job.process.pid
                for job in self._active.values()
                if job.process is not None and job.process.pid
            }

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
                with self._lock:
                    if project.id in self._active:
                        continue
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
            for orphan_pid in self._orphan_finder(active_pids):
                self._kill_fn(orphan_pid)

        return recovered

    def recover_stale_renders(self) -> int:
        return self.recover_stale_jobs()

    def shutdown(self) -> None:
        with self._lock:
            jobs = list(self._active.values())
        for job in jobs:
            job.cancel_event.set()
            if job.process is not None and job.process.pid:
                self._kill_fn(job.process.pid)
        for job in jobs:
            if job.thread is not None and job.thread.is_alive():
                job.thread.join(timeout=3.0)


def create_job_runner(
    *,
    settings: Settings,
    session_factory: sessionmaker[Session],
    repo_root: Path = REPO_ROOT,
) -> ProjectJobRunner:
    """Instantiate LocalThreadJobRunner or CeleryJobRunner according to settings.job_runner."""
    if settings.job_runner == "celery":
        from app.workers.celery_app import CeleryJobRunner

        return CeleryJobRunner(
            settings=settings,
            session_factory=session_factory,
            repo_root=repo_root,
        )
    return LocalThreadJobRunner(
        settings=settings,
        session_factory=session_factory,
        repo_root=repo_root,
    )


def safe_recover_stale_renders(runner: ProjectJobRunner, settings: Settings | None = None) -> int:
    """Run startup stale-job recovery without crashing or stalling if DB is offline."""
    try:
        if (
            settings is not None
            and not settings.database_url.strip().startswith("sqlite")
            and not ping_database(settings.database_url, settings.storage_dir, timeout_sec=1.0)
        ):
            logger.warning("Skipping startup stale-job DB recovery: database unreachable.")
            return 0
        return runner.recover_stale_jobs()
    except (SQLAlchemyError, OSError, ValueError, subprocess.SubprocessError) as exc:
        logger.warning("Skipping startup stale-job DB recovery: %s", exc)
        return 0


def cast_render_status(value: str | None) -> RenderStatus | None:
    """Narrow persisted render_status string into RenderStatus Literal safely."""
    if value in ("queued", "rendering", "done", "failed", "cancelled"):
        return value  # type: ignore[return-value]
    return None


def cast_job_stage(value: str | None) -> JobStage | None:
    """Narrow persisted job_stage string into JobStage Literal safely."""
    if value in (
        "queued",
        "analyzing",
        "voicing",
        "building_timeline",
        "rendering_scenes",
        "concatenating",
        "done",
        "failed",
        "cancelled",
    ):
        return value  # type: ignore[return-value]
    return None
