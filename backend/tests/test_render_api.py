import io
import json
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy.orm.attributes import flag_modified

from alembic import command
from app.config import REPO_ROOT, Settings
from app.db import get_session_factory
from app.main import create_app
from app.models.project import Project
from app.services.llm import LLMResponse
from app.services.render_jobs import LocalThreadJobRunner
from app.services.tts import FakeTTSProvider


def _make_settings(
    tmp_path: Path,
    *,
    fps: int = 30,
    app_env: str = "test",
    enable_dev_public_media: bool = False,
) -> Settings:
    storage_dir = tmp_path / "storage"
    for sub in ("audio", "timelines", "scenes", "output"):
        (storage_dir / sub).mkdir(parents=True, exist_ok=True)
    db_path = storage_dir / "render_api_test.db"
    return Settings(
        app_env=app_env,
        enable_dev_public_media=enable_dev_public_media,
        database_url=f"sqlite:///{db_path.as_posix()}",
        assets_dir=REPO_ROOT / "assets",
        storage_dir=storage_dir,
        video_fps=fps,
        tts_provider="fake",
        _env_file=None,
    )


def _register_owner(client: TestClient) -> None:
    resp = client.post(
        "/auth/register",
        json={"email": "render@example.com", "password": "strong-password-123"},
    )
    assert resp.status_code == 201


def _init_db(settings: Settings) -> None:
    backend_dir = Path(__file__).resolve().parents[1]
    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    cfg.set_main_option("sqlalchemy.url", settings.database_url)
    cfg.set_main_option("storytoon.storage_dir", str(settings.storage_dir))
    command.upgrade(cfg, "head")


class _StubLLMProvider:
    provider_name = "fake_llm"

    def generate(
        self, system: str, user: str, max_tokens: int, timeout_sec: float
    ) -> LLMResponse:
        _ = (system, user, max_tokens, timeout_sec)
        payload = {
            "title": "Render Test",
            "scenes": [
                {
                    "id": 1,
                    "background": "village_road_day",
                    "time_of_day": "day",
                    "camera": "static",
                    "music": "light_village",
                    "sfx": [],
                    "characters": [
                        {
                            "id": "ramu",
                            "position": "left",
                            "pose": "standing",
                            "expression": "happy",
                        }
                    ],
                    "dialogue": [
                        {
                            "speaker": "ramu",
                            "emotion": "happy",
                            "action": None,
                            "text": "नमस्ते दोस्त।",
                        }
                    ],
                },
                {
                    "id": 2,
                    "background": "shop_interior",
                    "time_of_day": "indoor",
                    "camera": "static",
                    "music": "light_village",
                    "sfx": [],
                    "characters": [
                        {
                            "id": "sita",
                            "position": "right",
                            "pose": "standing",
                            "expression": "neutral",
                        }
                    ],
                    "dialogue": [
                        {
                            "speaker": "sita",
                            "emotion": "neutral",
                            "action": None,
                            "text": "सुप्रभात!",
                        }
                    ],
                },
            ],
        }
        return LLMResponse(
            text=json.dumps(payload, ensure_ascii=False),
            input_tokens=10,
            output_tokens=20,
        )


class _FakeProcess:
    def __init__(
        self,
        *,
        pid: int,
        lines: list[str],
        returncode: int = 0,
        stderr_text: str = "",
        block_event: threading.Event | None = None,
    ) -> None:
        self.pid = pid
        self._lines = lines
        self._returncode = returncode
        self._block_event = block_event
        self.stdout = self._iter_lines()
        self.stderr = io.StringIO(stderr_text)
        self._done = threading.Event()

    def _iter_lines(self) -> Any:
        for line in self._lines:
            yield line + "\n"
        if self._block_event is not None:
            self._block_event.wait(timeout=5.0)

    def wait(self) -> int:
        self._done.set()
        return self._returncode


def _prepare_voiced_timeline_project(
    client: TestClient,
) -> tuple[str, str]:
    create_resp = client.post(
        "/projects",
        json={
            "title": "Render Test",
            "script": "Ramu greets Sita cleanly.",
            "selected_characters": ["ramu", "sita"],
            "language": "hi",
        },
    )
    assert create_resp.status_code == 201
    project_id = create_resp.json()["id"]

    assert client.post(f"/projects/{project_id}/analyze").status_code == 200
    assert client.post(f"/projects/{project_id}/voice").status_code == 200
    tl_resp = client.post(f"/projects/{project_id}/timeline")
    assert tl_resp.status_code == 200
    source_hash = tl_resp.json()["timeline"]["source_hash"]
    return project_id, source_hash


def test_render_api_lifecycle_409_422_and_stale_invariant(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    _init_db(settings)

    gate = threading.Event()
    killed_pids: list[int] = []

    def fake_popen(args: list[str], **kwargs: Any) -> _FakeProcess:
        _ = kwargs
        proj_idx = args.index("--project-id") + 1
        proj_id = args[proj_idx]
        opts_hash = "0123456789abcdef"
        out_file = settings.storage_dir / "output" / f"{proj_id}_{opts_hash}.mp4"
        out_file.write_bytes(b"FAKE_FINAL_MP4")
        lines = [
            json.dumps({"type": "progress", "scenesDone": 1, "scenesTotal": 2}),
            json.dumps({"type": "progress", "scenesDone": 2, "scenesTotal": 2}),
            f"PROJECT_RENDER_OK project={proj_id} quality=draft out=storage/output/{out_file.name}",
        ]
        return _FakeProcess(pid=424242, lines=lines, returncode=0, block_event=gate)

    app = create_app(settings)
    app.state.llm_provider = _StubLLMProvider()
    app.state.tts_provider = FakeTTSProvider(storage_dir=settings.storage_dir)
    runner = LocalThreadJobRunner(
        settings=settings,
        session_factory=get_session_factory(settings),
        popen_fn=fake_popen,
        kill_fn=lambda pid: killed_pids.append(pid),
        process_inspector=lambda _pid: False,
        orphan_finder=lambda _active: [],
    )
    app.state.render_job_runner = runner

    with TestClient(app, headers={"X-Requested-With": "StoryToon"}) as client:
        _register_owner(client)
        # 422 before analysis/voice/timeline.
        bad_proj = client.post(
            "/projects",
            json={
                "title": "Unready",
                "script": "Just a line.",
                "selected_characters": ["ramu"],
                "language": "hi",
            },
        ).json()["id"]
        r_unvoiced = client.post(f"/projects/{bad_proj}/render", json={})
        assert r_unvoiced.status_code == 422

        project_id, source_hash = _prepare_voiced_timeline_project(client)

        # Start render -> 202 queued/rendering, second call while running -> 409.
        r_start = client.post(f"/projects/{project_id}/render", json={"quality": "draft"})
        assert r_start.status_code == 202
        r_dup = client.post(f"/projects/{project_id}/render", json={"quality": "draft"})
        assert r_dup.status_code == 409

        # Mutating while render active returns 409.
        assert client.post(f"/projects/{project_id}/timeline").status_code == 409

        # Release fake process so render reaches done.
        gate.set()
        body: dict[str, Any] = {}
        for _ in range(40):
            status_resp = client.get(f"/projects/{project_id}/render")
            assert status_resp.status_code == 200
            body = status_resp.json()
            if body["state"] == "done":
                break
            time.sleep(0.05)
        else:
            raise AssertionError("Render did not reach 'done' state in time.")

        assert body["scenes_done"] == 2
        assert body["scenes_total"] == 2
        assert body["is_stale"] is False
        assert body["download_url"] == f"/projects/{project_id}/render/download"

        # Download served cleanly from /projects/{id}/render/download.
        dl = client.get(body["download_url"])
        assert dl.status_code == 200
        assert dl.content == b"FAKE_FINAL_MP4"

        # Stale-render invariant: any timeline change makes the "done" render stale.
        session_factory = get_session_factory(settings)
        with session_factory() as db:
            proj_row = db.get(Project, uuid.UUID(project_id))
            assert proj_row is not None
            assert proj_row.render_timeline_hash == source_hash
            assert proj_row.scene_json is not None
            proj_row.scene_json["scenes"][0]["dialogue"][0]["text"] = "Modified line!"
            flag_modified(proj_row, "scene_json")
            db.commit()

        stale_status = client.get(f"/projects/{project_id}/render").json()
        assert stale_status["state"] == "done"
        assert stale_status["is_stale"] is True
        assert stale_status["download_url"] is None

        # Attempting to render with stale timeline -> 422.
        assert client.post(f"/projects/{project_id}/render", json={}).status_code == 422


def test_render_cancel_and_startup_orphan_recovery(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    _init_db(settings)

    block_forever = threading.Event()
    killed_pids: list[int] = []

    def blocking_popen(args: list[str], **kwargs: Any) -> _FakeProcess:
        _ = kwargs
        proj_idx = args.index("--project-id") + 1
        proj_id = args[proj_idx]
        scene_dir = settings.storage_dir / "scenes" / proj_id
        scene_dir.mkdir(parents=True, exist_ok=True)
        (scene_dir / f"{'a' * 64}.mp4").write_bytes(b"CACHED_SCENE_1")
        return _FakeProcess(
            pid=98765,
            lines=[json.dumps({"type": "progress", "scenesDone": 1, "scenesTotal": 2})],
            returncode=-1,
            block_event=block_forever,
        )

    def record_kill(pid: int) -> None:
        killed_pids.append(pid)
        if pid == 98765:
            block_forever.set()

    app = create_app(settings)
    app.state.llm_provider = _StubLLMProvider()
    app.state.tts_provider = FakeTTSProvider(storage_dir=settings.storage_dir)
    runner = LocalThreadJobRunner(
        settings=settings,
        session_factory=get_session_factory(settings),
        popen_fn=blocking_popen,
        kill_fn=record_kill,
        process_inspector=lambda pid: pid == 55555,
        orphan_finder=lambda _active: [77777],
    )
    app.state.render_job_runner = runner

    with TestClient(app, headers={"X-Requested-With": "StoryToon"}) as client:
        _register_owner(client)
        # Recover ran on startup and swept orphan 77777.
        assert 77777 in killed_pids

        project_id, _ = _prepare_voiced_timeline_project(client)
        assert client.post(f"/projects/{project_id}/render", json={}).status_code == 202

        for _ in range(40):
            if runner.is_running(uuid.UUID(project_id)):
                st = client.get(f"/projects/{project_id}/render").json()
                if st["state"] == "rendering":
                    break
            time.sleep(0.05)

        cancel_resp = client.post(f"/projects/{project_id}/render/cancel")
        assert cancel_resp.status_code == 200
        assert cancel_resp.json()["state"] == "cancelled"
        assert 98765 in killed_pids
        # Finished scene clip remains cached after cancel.
        assert (settings.storage_dir / "scenes" / project_id / f"{'a' * 64}.mp4").is_file()

        # Simulate stale left-in-rendering project with PID 55555 before backend restart.
        with get_session_factory(settings)() as db:
            proj = db.get(Project, uuid.UUID(project_id))
            assert proj is not None
            proj.render_status = "rendering"
            proj.render_pid = 55555
            proj.render_error = None
            db.commit()

        recovered = runner.recover_stale_renders()
        assert recovered == 1
        assert 55555 in killed_pids
        after = client.get(f"/projects/{project_id}/render").json()
        assert after["state"] == "failed"
        assert "restart" in (after["error"] or "").lower()


def test_output_media_endpoint_safety_guards(tmp_path: Path) -> None:
    disabled_settings = _make_settings(tmp_path / "disabled")
    _init_db(disabled_settings)
    disabled_app = create_app(disabled_settings)
    with TestClient(disabled_app) as disabled_client:
        assert (
            disabled_client.get(f"/media/storage/output/{uuid.uuid4()}_{'f' * 16}.mp4").status_code
            == 404
        )

    settings = _make_settings(tmp_path, app_env="development", enable_dev_public_media=True)
    _init_db(settings)

    valid_name = f"{uuid.uuid4()}_{'f' * 16}.mp4"
    valid_path = settings.storage_dir / "output" / valid_name
    valid_path.write_bytes(b"MP4_BYTES")

    app = create_app(settings)
    with TestClient(app) as client:
        assert client.get(f"/media/storage/output/{valid_name}").status_code == 200
        assert client.get(f"/media/storage/output/{uuid.uuid4()}_{'a' * 16}.mp4").status_code == 404
        assert client.get("/media/storage/output/not_matching.mp4").status_code == 400
        assert client.get("/media/storage/output/../audio/abc.wav").status_code in (400, 404)
        assert client.get(f"/media/storage/output/%2e%2e/{valid_name}").status_code == 400

        symlink_name = f"{uuid.uuid4()}_{'e' * 16}.mp4"
        symlink_path = settings.storage_dir / "output" / symlink_name
        try:
            os.symlink(valid_path, symlink_path)
        except OSError:
            pass
        else:
            assert client.get(f"/media/storage/output/{symlink_name}").status_code == 400


def test_render_failure_names_scene_and_resumes_cleanly(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    _init_db(settings)

    should_fail = {"flag": True}

    def flaky_popen(args: list[str], **kwargs: Any) -> _FakeProcess:
        _ = kwargs
        proj_idx = args.index("--project-id") + 1
        proj_id = args[proj_idx]
        scene_dir = settings.storage_dir / "scenes" / proj_id
        scene_dir.mkdir(parents=True, exist_ok=True)
        cached_scene_1 = scene_dir / f"{'1' * 64}.mp4"
        cached_scene_1.write_bytes(b"CACHED_SCENE_1")

        if should_fail["flag"]:
            return _FakeProcess(
                pid=61616,
                lines=[json.dumps({"type": "progress", "scenesDone": 1, "scenesTotal": 2})],
                returncode=1,
                stderr_text="PROJECT_RENDER_ERROR: Scene 2 failed after retry: broken audio asset",
            )

        out_file = settings.storage_dir / "output" / f"{proj_id}_fedcba9876543210.mp4"
        out_file.write_bytes(b"RESUMED_FINAL_MP4")
        return _FakeProcess(
            pid=61617,
            lines=[
                json.dumps({"type": "progress", "scenesDone": 1, "scenesTotal": 2}),
                json.dumps({"type": "progress", "scenesDone": 2, "scenesTotal": 2}),
                f"PROJECT_RENDER_OK project={proj_id} quality=draft "
                f"out=storage/output/{out_file.name}",
            ],
            returncode=0,
        )

    app = create_app(settings)
    app.state.llm_provider = _StubLLMProvider()
    app.state.tts_provider = FakeTTSProvider(storage_dir=settings.storage_dir)
    app.state.render_job_runner = LocalThreadJobRunner(
        settings=settings,
        session_factory=get_session_factory(settings),
        popen_fn=flaky_popen,
        kill_fn=lambda _pid: None,
        process_inspector=lambda _pid: False,
        orphan_finder=lambda _active: [],
    )

    with TestClient(app, headers={"X-Requested-With": "StoryToon"}) as client:
        _register_owner(client)
        project_id, _ = _prepare_voiced_timeline_project(client)

        assert client.post(f"/projects/{project_id}/render", json={}).status_code == 202
        failed_body: dict[str, Any] = {}
        for _ in range(40):
            failed_body = client.get(f"/projects/{project_id}/render").json()
            if failed_body["state"] == "failed":
                break
            time.sleep(0.05)
        else:
            raise AssertionError("Expected failed render state.")

        assert "Scene 2" in (failed_body["error"] or "")
        assert failed_body["download_url"] is None
        assert (settings.storage_dir / "scenes" / project_id / f"{'1' * 64}.mp4").is_file()

        should_fail["flag"] = False
        assert client.post(f"/projects/{project_id}/render", json={}).status_code == 202
        done_body: dict[str, Any] = {}
        for _ in range(40):
            done_body = client.get(f"/projects/{project_id}/render").json()
            if done_body["state"] == "done":
                break
            time.sleep(0.05)
        else:
            raise AssertionError("Expected resumed render to reach done.")

        assert done_body["scenes_done"] == 2
        expected_url = f"/projects/{project_id}/render/download"
        assert done_body["download_url"] == expected_url
