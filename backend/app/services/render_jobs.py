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
from typing import IO, Any, Protocol

from sqlalchemy import CursorResult, or_, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.config import REPO_ROOT, Settings
from app.db import ping_database
from app.models.project import Project, utc_now
from app.schemas.projects import RenderProjectRequest, RenderStatus, build_output_download_url
from app.services.http_retry import redact_secret

logger = logging.getLogger("storytoon.render_jobs")

_OUTPUT_FILENAME_LINE_RE = re.compile(r"\bout=storage/output/([^\s]+)")
_VALID_OUTPUT_REL_RE = re.compile(
    r"^output/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}_[0-9a-f]{16}\.mp4$"
)
_RENDER_CMD_MARKERS = ("render-project.ts", "render-worker.ts", "render-scene.ts")


class RenderAlreadyRunningError(RuntimeError):
    """Raised when a render job is already active for the given project."""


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
class _ActiveRenderJob:
    project_id: uuid.UUID
    cancel_event: threading.Event
    thread: threading.Thread | None = None
    process: ProcessHandle | None = None


class RenderJobRunner(Protocol):
    """Queue-agnostic interface for scheduling, monitoring, and cancelling video renders."""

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

    def cancel_render(self, project_id: uuid.UUID) -> bool:
        """Cancel an active render job and kill its process tree cleanly."""
        ...

    def is_running(self, project_id: uuid.UUID) -> bool:
        """Return True if a local worker currently owns a render for this project."""
        ...

    def recover_stale_renders(self) -> int:
        """Mark interrupted DB renders failed and terminate orphaned render processes."""
        ...

    def shutdown(self) -> None:
        """Terminate active render workers cleanly on backend shutdown."""
        ...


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


class LocalThreadJobRunner:
    """Thread + child-process RenderJobRunner implementation for single-node local execution."""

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
        self._popen_fn = popen_fn or self._default_popen
        self._kill_fn = kill_fn
        self._process_inspector = process_inspector
        self._has_custom_orphan_finder = orphan_finder is not None
        self._orphan_finder = orphan_finder or find_orphaned_render_pids
        self._lock = threading.Lock()
        self._active: dict[uuid.UUID, _ActiveRenderJob] = {}

    @staticmethod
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

    def is_running(self, project_id: uuid.UUID) -> bool:
        with self._lock:
            return project_id in self._active

    def start_render(
        self,
        *,
        project_id: uuid.UUID,
        timeline_path: Path,
        timeline_source_hash: str,
        scenes_total: int,
        options: RenderProjectRequest,
    ) -> None:
        job = _ActiveRenderJob(project_id=project_id, cancel_event=threading.Event())
        with self._lock:
            if project_id in self._active:
                raise RenderAlreadyRunningError("A render job is already running for this project.")

            now = utc_now()
            stale_cutoff = now - timedelta(seconds=self._settings.render_stale_timeout_sec)
            with self._session_factory() as db:
                claim_stmt = (
                    update(Project)
                    .where(
                        Project.id == project_id,
                        or_(
                            Project.render_status.is_(None),
                            Project.render_status.notin_(["queued", "rendering"]),
                            Project.updated_at <= stale_cutoff,
                        ),
                    )
                    .values(
                        render_status="queued",
                        render_quality=options.quality,
                        render_scenes_done=0,
                        render_scenes_total=scenes_total,
                        render_output_key=None,
                        render_timeline_hash=timeline_source_hash,
                        render_error=None,
                        render_pid=None,
                        updated_at=now,
                    )
                )
                claim_res = db.execute(claim_stmt)
                rowcount = getattr(claim_res, "rowcount", 0)
                if not rowcount:
                    db.rollback()
                    raise RenderAlreadyRunningError(
                        "Project render is already queued or in progress."
                    )
                db.commit()

            thread = threading.Thread(
                target=self._run_worker,
                args=(job, timeline_path, options),
                name=f"storytoon-render-{project_id}",
                daemon=True,
            )
            job.thread = thread
            self._active[project_id] = job
            thread.start()

    def _update_db_state(
        self,
        project_id: uuid.UUID,
        **values: Any,
    ) -> None:
        with self._session_factory() as db:
            db.execute(
                update(Project)
                .where(Project.id == project_id)
                .values(**values, updated_at=utc_now())
            )
            db.commit()

    def _run_worker(
        self,
        job: _ActiveRenderJob,
        timeline_path: Path,
        options: RenderProjectRequest,
    ) -> None:
        project_id = job.project_id
        stdout_lines: list[str] = []
        stderr_tail = ""
        try:
            if job.cancel_event.is_set():
                self._update_db_state(
                    project_id,
                    render_status="cancelled",
                    render_error="Render cancelled by user.",
                    render_pid=None,
                )
                return

            cmd = build_render_cli_args(
                timeline_path=timeline_path,
                project_id=project_id,
                options=options,
            )
            env = build_render_subprocess_env(self._settings)
            proc = self._popen_fn(cmd, cwd=self._renderer_dir, env=env)
            with self._lock:
                job.process = proc

            self._update_db_state(
                project_id,
                render_status="rendering",
                render_pid=proc.pid,
            )

            if job.cancel_event.is_set():
                self._kill_fn(proc.pid)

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
                            self._update_db_state(
                                project_id,
                                render_scenes_done=done,
                                render_scenes_total=total,
                            )

            if proc.stderr is not None:
                stderr_tail = proc.stderr.read().strip()

            returncode = proc.wait()

            if job.cancel_event.is_set():
                self._update_db_state(
                    project_id,
                    render_status="cancelled",
                    render_error="Render cancelled by user.",
                    render_pid=None,
                )
                return

            if returncode != 0:
                raw_err = stderr_tail or (stdout_lines[-1] if stdout_lines else "Render failed.")
                safe_err = redact_secret(
                    raw_err[-500:],
                    self._settings.llm_api_key_secrets() + self._settings.tts_api_key_secrets(),
                )
                self._update_db_state(
                    project_id,
                    render_status="failed",
                    render_error=safe_err,
                    render_pid=None,
                )
                return

            output_key = parse_render_output_key(stdout_lines)
            if output_key is None or build_output_download_url(output_key) is None:
                self._update_db_state(
                    project_id,
                    render_status="failed",
                    render_error="Render exited cleanly without a valid output file path.",
                    render_pid=None,
                )
                return

            with self._session_factory() as db:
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
                        updated_at=utc_now(),
                    )
                )
                db.commit()
        except Exception as exc:
            if job.cancel_event.is_set():
                self._update_db_state(
                    project_id,
                    render_status="cancelled",
                    render_error="Render cancelled by user.",
                    render_pid=None,
                )
            else:
                logger.exception("Render job crashed for project %s", project_id)
                safe_msg = str(exc)[-500:] or "Unexpected render runner failure."
                self._update_db_state(
                    project_id,
                    render_status="failed",
                    render_error=safe_msg,
                    render_pid=None,
                )
        finally:
            with self._lock:
                self._active.pop(project_id, None)

    def cancel_render(self, project_id: uuid.UUID) -> bool:
        with self._lock:
            job = self._active.get(project_id)

        if job is not None:
            job.cancel_event.set()
            proc = job.process
            if proc is not None and proc.pid:
                self._kill_fn(proc.pid)
            if job.thread is not None and job.thread.is_alive():
                job.thread.join(timeout=3.0)
            self._update_db_state(
                project_id,
                render_status="cancelled",
                render_error="Render cancelled by user.",
                render_pid=None,
            )
            return True

        with self._session_factory() as db:
            project = db.get(Project, project_id)
            if project is None or project.render_status not in ("queued", "rendering"):
                return False
            pid = project.render_pid
            if pid is not None and self._process_inspector(pid):
                self._kill_fn(pid)
            stmt: CursorResult[Any] = db.execute(  # type: ignore[assignment]
                update(Project)
                .where(Project.id == project_id)
                .values(
                    render_status="cancelled",
                    render_error="Render cancelled by user.",
                    render_pid=None,
                    updated_at=utc_now(),
                )
            )
            db.commit()
            return bool(stmt.rowcount)

    def recover_stale_renders(self) -> int:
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
                    select(Project).where(Project.render_status.in_(["queued", "rendering"]))
                )
            )
            for project in stale_rows:
                with self._lock:
                    if project.id in self._active:
                        continue
                if project.render_pid is not None and self._process_inspector(project.render_pid):
                    self._kill_fn(project.render_pid)
                project.render_status = "failed"
                project.render_error = "Render interrupted by backend restart."
                project.render_pid = None
                project.updated_at = utc_now()
                recovered += 1
            if recovered > 0:
                db.commit()

        if self._settings.app_env != "test" or self._has_custom_orphan_finder:
            for orphan_pid in self._orphan_finder(active_pids):
                self._kill_fn(orphan_pid)

        return recovered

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


def safe_recover_stale_renders(runner: RenderJobRunner, settings: Settings | None = None) -> int:
    """Run startup stale-render recovery without crashing or stalling if DB is offline."""
    try:
        if (
            settings is not None
            and not settings.database_url.strip().startswith("sqlite")
            and not ping_database(settings.database_url, settings.storage_dir, timeout_sec=1.0)
        ):
            logger.warning("Skipping startup stale-render DB recovery: database unreachable.")
            return 0
        return runner.recover_stale_renders()
    except (SQLAlchemyError, OSError, ValueError, subprocess.SubprocessError) as exc:
        logger.warning("Skipping startup stale-render DB recovery: %s", exc)
        return 0


def cast_render_status(value: str | None) -> RenderStatus | None:
    """Narrow persisted render_status string into RenderStatus Literal safely."""
    if value in ("queued", "rendering", "done", "failed", "cancelled"):
        return value  # type: ignore[return-value]
    return None
