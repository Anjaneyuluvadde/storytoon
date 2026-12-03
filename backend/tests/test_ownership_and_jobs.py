import io
import json
import threading
import time
import uuid
from pathlib import Path
from typing import Any

import pytest
from alembic.config import Config
from fastapi.testclient import TestClient

from alembic import command
from app.config import REPO_ROOT, Settings
from app.db import get_session_factory
from app.main import create_app
from app.models.project import Project
from app.services.llm import LLMResponse
from app.services.render_jobs import LocalThreadJobRunner
from app.services.tts import FakeTTSProvider, TTSApiError, TTSLanguage, TTSResult
from app.workers.celery_app import CeleryJobRunner


def _make_settings(tmp_path: Path, *, name: str = "own_jobs.db") -> Settings:
    storage_dir = tmp_path / "storage"
    for sub in ("audio", "timelines", "scenes", "output"):
        (storage_dir / sub).mkdir(parents=True, exist_ok=True)
    db_path = storage_dir / name
    return Settings(
        app_env="test",
        database_url=f"sqlite:///{db_path.as_posix()}",
        assets_dir=REPO_ROOT / "assets",
        storage_dir=storage_dir,
        tts_provider="fake",
        _env_file=None,
    )


def _init_db(settings: Settings) -> None:
    backend_dir = Path(__file__).resolve().parents[1]
    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    cfg.set_main_option("sqlalchemy.url", settings.database_url)
    cfg.set_main_option("storytoon.storage_dir", str(settings.storage_dir))
    command.upgrade(cfg, "head")


class _StubLLM:
    provider_name = "fake_llm"

    def __init__(self) -> None:
        self.calls = 0

    def generate(
        self, system: str, user: str, max_tokens: int, timeout_sec: float
    ) -> LLMResponse:
        _ = (system, user, max_tokens, timeout_sec)
        self.calls += 1
        payload = {
            "title": "Pipeline Test",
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
                        },
                        {
                            "id": "sita",
                            "position": "right",
                            "pose": "standing",
                            "expression": "neutral",
                        },
                    ],
                    "dialogue": [
                        {
                            "speaker": "ramu",
                            "text": "नमस्ते सीता!",
                            "emotion": "happy",
                            "action": None,
                        },
                        {
                            "speaker": "sita",
                            "text": "नमस्ते रामू!",
                            "emotion": "neutral",
                            "action": None,
                        },
                    ],
                }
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
        block_event: threading.Event | None = None,
    ) -> None:
        self.pid = pid
        self._lines = lines
        self._returncode = returncode
        self._block_event = block_event
        self.stdout = self._iter_lines()
        self.stderr = io.StringIO("")

    def _iter_lines(self) -> Any:
        for line in self._lines:
            yield line + "\n"
        if self._block_event is not None:
            self._block_event.wait(timeout=5.0)

    def wait(self) -> int:
        return self._returncode


def _collect_openapi_project_item_routes() -> list[tuple[str, str]]:
    """Inspect all /projects/{project_id}... routes from the dev OpenAPI schema."""
    app = create_app(
        Settings(
            app_env="development",
            database_url="sqlite:///./storage/openapi_probe.db",
            _env_file=None,
        )
    )
    schema = app.openapi()
    routes: list[tuple[str, str]] = []
    for path, path_item in schema["paths"].items():
        if not path.startswith("/projects/{project_id}"):
            continue
        for method in ("get", "post", "put", "patch", "delete"):
            if method in path_item:
                routes.append((method.upper(), path))
    return sorted(routes)


_OWNERSHIP_SPECS: dict[tuple[str, str], dict[str, Any] | None] = {
    ("GET", "/projects/{project_id}"): None,
    ("PATCH", "/projects/{project_id}"): {"title": "Hijacked"},
    ("DELETE", "/projects/{project_id}"): None,
    ("PUT", "/projects/{project_id}/scenes"): {"scenes": [{"id": 1}]},
    ("POST", "/projects/{project_id}/analyze"): None,
    ("POST", "/projects/{project_id}/voice"): {},
    ("POST", "/projects/{project_id}/timeline"): None,
    ("GET", "/projects/{project_id}/timeline"): None,
    ("POST", "/projects/{project_id}/render"): {},
    ("POST", "/projects/{project_id}/render/cancel"): None,
    ("GET", "/projects/{project_id}/render"): None,
    ("POST", "/projects/{project_id}/generate"): {},
    ("POST", "/projects/{project_id}/cancel"): None,
    ("GET", "/projects/{project_id}/status"): None,
    ("GET", "/projects/{project_id}/media/audio/{filename}"): None,
    ("GET", "/projects/{project_id}/render/download"): None,
    ("GET", "/projects/{project_id}/download"): None,
}


def test_openapi_every_project_route_is_covered_by_ownership_matrix() -> None:
    """Fail if any /projects/{project_id}... route is added without an ownership test."""
    discovered = set(_collect_openapi_project_item_routes())
    assert discovered == set(_OWNERSHIP_SPECS.keys())


@pytest.mark.parametrize(("method", "route_template"), _collect_openapi_project_item_routes())
def test_every_project_route_enforces_auth_and_returns_404_for_other_user(
    tmp_path: Path, method: str, route_template: str
) -> None:
    """Every project/media/job/render route returns 401 unauth and 404 to non-owners."""
    settings = _make_settings(tmp_path)
    _init_db(settings)
    app = create_app(settings)

    with (
        TestClient(app, headers={"X-Requested-With": "StoryToon"}) as owner_client,
        TestClient(app, headers={"X-Requested-With": "StoryToon"}) as other_client,
        TestClient(app, headers={"X-Requested-With": "StoryToon"}) as anon_client,
    ):
        assert (
            owner_client.post(
                "/auth/register",
                json={"email": "owner_a@example.com", "password": "strong-password-123"},
            ).status_code
            == 201
        )
        assert (
            other_client.post(
                "/auth/register",
                json={"email": "user_b@example.com", "password": "strong-password-123"},
            ).status_code
            == 201
        )

        proj_resp = owner_client.post(
            "/projects",
            json={
                "title": "Owner A Project",
                "script": "Ramu walks down the road.",
                "selected_characters": ["ramu"],
            },
        )
        assert proj_resp.status_code == 201
        pid = proj_resp.json()["id"]

        dummy_audio = ("a" * 64) + ".wav"
        (settings.storage_dir / "audio" / dummy_audio).write_bytes(b"RIFF_DUMMY")

        url = route_template.replace("{project_id}", pid).replace("{filename}", dummy_audio)
        body = _OWNERSHIP_SPECS[(method, route_template)]

        # 1. Unauthenticated -> 401
        anon_resp = anon_client.request(method, url, json=body)
        assert anon_resp.status_code == 401, (
            f"Expected 401 unauth for {method} {route_template}, got {anon_resp.status_code}"
        )

        # 2. Other authenticated user -> strictly 404 (never 403 or 200)
        other_resp = other_client.request(method, url, json=body)
        assert other_resp.status_code == 404, (
            f"Expected 404 non-owner for {method} {route_template}, got {other_resp.status_code}"
        )


def test_project_list_pagination_patch_scenes_put_delete_cascade_and_media_auth(
    tmp_path: Path,
) -> None:
    settings = _make_settings(tmp_path)
    _init_db(settings)
    app = create_app(settings)
    app.state.llm_provider = _StubLLM()
    app.state.tts_provider = FakeTTSProvider(storage_dir=settings.storage_dir)

    with (
        TestClient(app, headers={"X-Requested-With": "StoryToon"}) as client_a,
        TestClient(app, headers={"X-Requested-With": "StoryToon"}) as client_b,
    ):
        assert (
            client_a.post(
                "/auth/register",
                json={"email": "a@example.com", "password": "strong-password-123"},
            ).status_code
            == 201
        )
        assert (
            client_b.post(
                "/auth/register",
                json={"email": "b@example.com", "password": "strong-password-123"},
            ).status_code
            == 201
        )

        # Create 3 projects for A, 1 for B.
        pids_a: list[str] = []
        for idx in range(3):
            r = client_a.post(
                "/projects",
                json={
                    "title": f"Proj {idx}",
                    "script": "Ramu and Sita walk.",
                    "selected_characters": ["ramu", "sita"],
                    "language": "hi",
                },
            )
            assert r.status_code == 201
            pids_a.append(r.json()["id"])

        pid_b = client_b.post(
            "/projects",
            json={
                "title": "B Proj",
                "script": "Ramu walks.",
                "selected_characters": ["ramu"],
            },
        ).json()["id"]

        # List pagination isolates per user.
        page = client_a.get("/projects?limit=2&offset=1")
        assert page.status_code == 200
        pdata = page.json()
        assert pdata["total"] == 3
        assert pdata["limit"] == 2
        assert pdata["offset"] == 1
        assert len(pdata["items"]) == 2
        assert client_b.get("/projects").json()["total"] == 1

        pid = pids_a[0]
        assert client_a.post(f"/projects/{pid}/analyze").status_code == 200
        voiced = client_a.post(f"/projects/{pid}/voice").json()
        assert voiced["voice_status"] == "voiced"
        assert client_a.post(f"/projects/{pid}/timeline").status_code == 200

        # Project-scoped audio works for owning project, 404 for another project (even same owner!).
        audio_url = next(iter(voiced["audio_urls"].values()))
        audio_filename = audio_url.rsplit("/", 1)[1]
        assert client_a.get(audio_url).status_code == 200
        other_proj_audio = f"/projects/{pids_a[1]}/media/audio/{audio_filename}"
        assert client_a.get(other_proj_audio).status_code == 404
        assert client_b.get(audio_url).status_code == 404

        # PUT /projects/{id}/scenes validates against library and invalidates voice/timeline/render.
        bad_scenes = client_a.put(
            f"/projects/{pid}/scenes",
            json={
                "scenes": [
                    {
                        "id": 1,
                        "background": "unknown_bg",
                        "time_of_day": "day",
                        "camera": "static",
                        "music": None,
                        "sfx": [],
                        "characters": [],
                        "dialogue": [{"speaker": "narrator", "text": "Hi", "emotion": "neutral"}],
                    }
                ]
            },
        )
        assert bad_scenes.status_code == 422

        valid_scene = {
            "id": 1,
            "background": "shop_interior",
            "time_of_day": "indoor",
            "camera": "static",
            "music": "light_village",
            "sfx": [],
            "characters": [
                {"id": "ramu", "position": "left", "pose": "standing", "expression": "happy"}
            ],
            "dialogue": [
                {
                    "speaker": "ramu",
                    "text": "Edited scene line!",
                    "emotion": "happy",
                    "audio_path": "audio/" + ("f" * 64) + ".wav",
                    "duration_sec": 3.0,
                }
            ],
        }
        edited = client_a.put(f"/projects/{pid}/scenes", json={"scenes": [valid_scene]})
        assert edited.status_code == 200
        edata = edited.json()
        assert edata["status"] == "analyzed"
        assert edata["voice_status"] is None
        assert edata["timeline_json"] is None
        assert edata["audio_urls"] == {}
        assert edata["scene_json"]["scenes"][0]["dialogue"][0]["audio_path"] is None

        # PATCH script resets analyzed/scene state.
        patched = client_a.patch(
            f"/projects/{pid}",
            json={"script": "Completely new script text."},
        )
        assert patched.status_code == 200
        assert patched.json()["status"] == "draft"
        assert patched.json()["scene_json"] is None

        # DELETE cascades owned timelines/scenes/output files without touching other projects.
        tl_file = settings.storage_dir / "timelines" / f"{pid}.json"
        scene_dir = settings.storage_dir / "scenes" / pid
        scene_dir.mkdir(parents=True, exist_ok=True)
        (scene_dir / "clip1.mp4").write_bytes(b"CLIP")
        out_file = settings.storage_dir / "output" / f"{pid}_{'1' * 16}.mp4"
        out_file.write_bytes(b"OUT")
        other_out = settings.storage_dir / "output" / f"{pid_b}_{'1' * 16}.mp4"
        other_out.write_bytes(b"OTHER_OUT")

        assert client_a.delete(f"/projects/{pid}").status_code == 204
        assert client_a.get(f"/projects/{pid}").status_code == 404
        assert not tl_file.exists()
        assert not scene_dir.exists()
        assert not out_file.exists()
        assert other_out.exists()


def test_generate_pipeline_resume_cancel_and_startup_recovery(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    _init_db(settings)

    class _FailLine2TTS:
        provider_name = "fake"
        model_name = "fail2"
        output_format = "wav_44100_mono_pcm"

        def __init__(self, storage_dir: Path) -> None:
            self._inner = FakeTTSProvider(storage_dir=storage_dir)
            self.fail_on_call: int | None = 2
            self.calls = 0

        def synthesize(self, text: str, voice: str, language: TTSLanguage) -> TTSResult:
            self.calls += 1
            if self.fail_on_call is not None and self.calls == self.fail_on_call:
                raise TTSApiError("simulated line 2 TTS failure")
            return self._inner.synthesize(text, voice, language)

    llm = _StubLLM()
    tts = _FailLine2TTS(settings.storage_dir)

    def fake_popen(args: list[str], **kwargs: Any) -> _FakeProcess:
        _ = kwargs
        proj_id = args[args.index("--project-id") + 1]
        out_file = settings.storage_dir / "output" / f"{proj_id}_{'a' * 16}.mp4"
        out_file.write_bytes(b"GENERATED_MP4")
        lines = [
            json.dumps(
                {"type": "progress", "phase": "rendering", "scenesDone": 1, "scenesTotal": 1}
            ),
            json.dumps(
                {"type": "progress", "phase": "concatenating", "scenesDone": 1, "scenesTotal": 1}
            ),
            f"PROJECT_RENDER_OK project={proj_id} quality=draft out=storage/output/{out_file.name}",
        ]
        return _FakeProcess(pid=71717, lines=lines, returncode=0)

    app = create_app(settings)
    app.state.llm_provider = llm
    app.state.tts_provider = tts
    runner = LocalThreadJobRunner(
        settings=settings,
        session_factory=get_session_factory(settings),
        popen_fn=fake_popen,
        kill_fn=lambda _pid: None,
        process_inspector=lambda _pid: False,
        orphan_finder=lambda _active: [],
    )
    app.state.render_job_runner = runner

    with TestClient(app, headers={"X-Requested-With": "StoryToon"}) as client:
        assert (
            client.post(
                "/auth/register",
                json={"email": "gen@example.com", "password": "strong-password-123"},
            ).status_code
            == 201
        )
        pid = client.post(
            "/projects",
            json={
                "title": "Pipeline Resume",
                "script": "Ramu and Sita greet.",
                "selected_characters": ["ramu", "sita"],
                "language": "hi",
            },
        ).json()["id"]

        # 1. Generate fails at voicing line 2.
        start1 = client.post(f"/projects/{pid}/generate", json={"quality": "draft"})
        assert start1.status_code == 202
        st1: dict[str, Any] = {}
        for _ in range(50):
            st1 = client.get(f"/projects/{pid}/status").json()
            if st1["stage"] == "failed":
                break
            time.sleep(0.05)
        else:
            raise AssertionError("Expected generate job to hit failed stage")
        assert st1["analysis_status"] == "analyzed"
        assert st1["voice_status"] == "voice_failed"
        assert llm.calls == 1

        # 2. Clear fault and resume: skips analyze (llm.calls stays 1), skips line 1 WAV, completes!
        tts.fail_on_call = None
        start2 = client.post(f"/projects/{pid}/generate", json={"quality": "draft"})
        assert start2.status_code == 202
        st2: dict[str, Any] = {}
        for _ in range(50):
            st2 = client.get(f"/projects/{pid}/status").json()
            if st2["stage"] == "done":
                break
            time.sleep(0.05)
        else:
            raise AssertionError(f"Expected generate job to reach done, got {st2}")
        assert llm.calls == 1
        assert st2["percent"] == 100
        assert st2["download_url"] == f"/projects/{pid}/render/download"
        dl = client.get(st2["download_url"])
        assert dl.status_code == 200
        assert dl.content == b"GENERATED_MP4"
        assert client.get(f"/projects/{pid}/download").status_code == 200

        # 3. Stuck job recovery marks active pipeline jobs failed on startup.
        with get_session_factory(settings)() as db:
            row = db.get(Project, uuid.UUID(pid))
            assert row is not None
            row.status = "analyzing"
            row.job_stage = "analyzing"
            db.commit()
        assert runner.recover_stale_jobs() == 1
        st_rec = client.get(f"/projects/{pid}/status").json()
        assert st_rec["stage"] == "failed"
        assert st_rec["analysis_status"] == "failed"


def test_celery_job_runner_eager_mode_executes_pipeline_and_config_requires_redis(
    tmp_path: Path,
) -> None:
    with pytest.raises(ValueError, match="REDIS_URL"):
        Settings(
            app_env="test",
            database_url=f"sqlite:///{(tmp_path / 'bad_celery.db').as_posix()}",
            job_runner="celery",
            redis_url=None,
            _env_file=None,
        )

    settings = _make_settings(tmp_path, name="celery_eager.db")
    _init_db(settings)

    def fake_popen(args: list[str], **kwargs: Any) -> _FakeProcess:
        _ = kwargs
        proj_id = args[args.index("--project-id") + 1]
        out_file = settings.storage_dir / "output" / f"{proj_id}_{'b' * 16}.mp4"
        out_file.write_bytes(b"CELERY_EAGER_MP4")
        lines = [
            json.dumps(
                {"type": "progress", "phase": "rendering", "scenesDone": 1, "scenesTotal": 1}
            ),
            f"PROJECT_RENDER_OK project={proj_id} quality=draft out=storage/output/{out_file.name}",
        ]
        return _FakeProcess(pid=81818, lines=lines, returncode=0)

    app = create_app(settings)
    celery_runner = CeleryJobRunner(
        settings=settings,
        session_factory=get_session_factory(settings),
        eager=True,
        popen_fn=fake_popen,
        kill_fn=lambda _pid: None,
        process_inspector=lambda _pid: False,
        orphan_finder=lambda _active: [],
        llm_provider=_StubLLM(),
        tts_provider=FakeTTSProvider(storage_dir=settings.storage_dir),
    )
    app.state.render_job_runner = celery_runner

    with TestClient(app, headers={"X-Requested-With": "StoryToon"}) as client:
        assert (
            client.post(
                "/auth/register",
                json={"email": "celery@example.com", "password": "strong-password-123"},
            ).status_code
            == 201
        )
        pid = client.post(
            "/projects",
            json={
                "title": "Celery Eager",
                "script": "Ramu and Sita talk.",
                "selected_characters": ["ramu", "sita"],
                "language": "hi",
            },
        ).json()["id"]

        gen = client.post(f"/projects/{pid}/generate", json={"quality": "draft"})
        assert gen.status_code == 202
        body = gen.json()
        assert body["stage"] == "done"
        assert body["percent"] == 100
        assert body["download_url"] == f"/projects/{pid}/render/download"
        assert client.get(body["download_url"]).content == b"CELERY_EAGER_MP4"
