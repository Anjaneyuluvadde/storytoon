import json
import random
import uuid
import wave
from pathlib import Path
from typing import Any

import pytest
from alembic.config import Config
from fastapi.testclient import TestClient
from pydantic import SecretStr

from alembic import command
from app.config import REPO_ROOT, Settings
from app.main import create_app
from app.schemas.scene import SceneDocument
from app.schemas.timeline import TimelineDocument
from app.services.asset_library import AssetLibrary
from app.services.llm import LLMApiError, LLMResponse
from app.services.scene_validator import parse_scene_document
from app.services.timeline import (
    TimelineValidationError,
    build_timeline,
    compute_timeline_source_hash,
    seconds_to_frames,
    timeline_snapshot_path,
    write_timeline_atomic,
)
from app.services.tts import FakeTTSProvider, TTSApiError, TTSLanguage, TTSResult
from scripts.export_timeline_schema import SCHEMA_PATH, render_timeline_schema_json


def _make_dummy_wav(storage_dir: Path, hex_char: str = "a") -> str:
    digest = hex_char * 64
    rel_key = f"audio/{digest}.wav"
    dest = storage_dir / "audio" / f"{digest}.wav"
    dest.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(dest), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(44100)
        wf.writeframes(b"\x01\x00" * 1000)
    return rel_key


def _make_settings(
    tmp_path: Path,
    *,
    fps: int = 30,
    max_video_minutes: int = 30,
    max_scenes: int = 200,
    max_lines_per_scene: int = 100,
) -> Settings:
    return Settings(
        app_env="test",
        database_url=f"sqlite:///{(tmp_path / 'timeline_test.db').as_posix()}",
        assets_dir=REPO_ROOT / "assets",
        storage_dir=tmp_path,
        video_fps=fps,
        max_video_minutes=max_video_minutes,
        max_scenes=max_scenes,
        max_lines_per_scene=max_lines_per_scene,
        _env_file=None,
    )


def _voiced_scene_dict(
    *,
    audio_keys: list[str],
    durations: list[float],
    scene_count: int = 1,
) -> dict[str, Any]:
    scenes: list[dict[str, Any]] = []
    idx_cursor = 0
    for s_idx in range(1, scene_count + 1):
        lines: list[dict[str, Any]] = []
        for l_idx in range(len(durations) // scene_count):
            speaker = "ramu" if l_idx % 2 == 0 else "sita"
            lines.append(
                {
                    "speaker": speaker,
                    "text": f"Line {idx_cursor + 1} text",
                    "emotion": "happy" if speaker == "ramu" else "neutral",
                    "action": "pointing" if speaker == "ramu" else None,
                    "audio_path": audio_keys[idx_cursor],
                    "duration_sec": durations[idx_cursor],
                }
            )
            idx_cursor += 1
        scenes.append(
            {
                "id": s_idx,
                "background": "village_road_day" if s_idx % 2 == 1 else "shop_interior",
                "time_of_day": "day" if s_idx % 2 == 1 else "indoor",
                "camera": "slow_zoom_in" if s_idx % 2 == 1 else "static",
                "music": "light_village",
                "sfx": ["birds"] if s_idx % 2 == 1 else ["door_knock"],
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
                        "pose": "back_view",
                        "expression": "neutral",
                    },
                ],
                "dialogue": lines,
            }
        )
    return {"title": "Timeline Test", "scenes": scenes}


def test_timeline_json_schema_file_matches_models_and_utf8_lf() -> None:
    """docs/timeline.schema.json exists, uses UTF-8 without BOM + LF, and matches models."""
    assert SCHEMA_PATH.is_file(), (
        "Run scripts/export_timeline_schema.py to generate docs/timeline.schema.json"
    )
    raw_bytes = SCHEMA_PATH.read_bytes()
    assert not raw_bytes.startswith(b"\xef\xbb\xbf"), "Schema file must not have UTF-8 BOM"
    assert b"\r\n" not in raw_bytes, "Schema file must use LF line endings"
    assert raw_bytes.decode("utf-8") == render_timeline_schema_json()


def test_seconds_to_frames_exact_values_allowed_fps_and_boundary_rounding() -> None:
    """seconds_to_frames handles exact boundaries, 1ms over-boundary ceiling, and 5 FPS values."""
    assert seconds_to_frames(1.1, 30) == 33
    assert seconds_to_frames(2.4, 30) == 72
    assert seconds_to_frames(0.1, 30) == 3
    assert seconds_to_frames(0.7, 30) == 21
    assert seconds_to_frames(0.5, 30) == 15
    assert seconds_to_frames(0.4, 30) == 12
    assert seconds_to_frames(0.0, 30) == 0

    # Just above frame boundaries rounds up by exactly 1 frame
    assert seconds_to_frames(1.001, 30) == 31
    assert seconds_to_frames(0.501, 30) == 16
    assert seconds_to_frames(2.401, 30) == 73
    assert seconds_to_frames(0.0001, 30) == 1

    # All 5 allowed FPS values
    for fps in (24, 25, 30, 50, 60):
        assert seconds_to_frames(1.0, fps) == fps
    assert seconds_to_frames(2.5, 24) == 60
    assert seconds_to_frames(2.4, 25) == 60
    assert seconds_to_frames(0.5, 50) == 25
    assert seconds_to_frames(0.5, 60) == 30

    with pytest.raises(TimelineValidationError):
        seconds_to_frames(1.0, 29)
    with pytest.raises(TimelineValidationError):
        seconds_to_frames(-0.1, 30)


def test_one_line_and_ten_line_scenes_pads_gaps_and_global_offsets(tmp_path: Path) -> None:
    """Exact integer pads/gaps, scene-local lines, global scene offsets, and relative keys."""
    library = AssetLibrary.load(REPO_ROOT / "assets")
    settings = _make_settings(tmp_path, fps=30)
    a1 = _make_dummy_wav(tmp_path, "1")

    # 1-line scene: 2.4 s = 72 frames; pads 15 + 21 => 108 total frames
    doc_one = SceneDocument.model_validate(_voiced_scene_dict(audio_keys=[a1], durations=[2.4]))
    tl_one = build_timeline(doc_one, library, settings, voice_status="voiced")
    assert tl_one.fps == 30
    assert tl_one.width == 1920
    assert tl_one.height == 1080
    assert tl_one.total_frames == 108
    s1 = tl_one.scenes[0]
    assert s1.start_frame == 0
    assert s1.end_frame == 108
    assert s1.duration_frames == 108
    assert s1.lines[0].start_frame == 15
    assert s1.lines[0].end_frame == 87
    assert s1.lines[0].duration_frames == 72
    assert s1.lines[0].subtitle == "Line 1 text"
    assert s1.lines[0].emotion_expression_path == "characters/ramu/expressions/happy.png"
    assert s1.lines[0].action_pose_path == "characters/ramu/poses/pointing.png"
    assert s1.background == "backgrounds/village_road_day.png"
    assert s1.music == "music/light_village.wav"
    assert s1.sfx == ["sfx/birds.wav"]
    assert s1.characters[0].pose_path == "characters/ramu/poses/standing.png"
    assert s1.characters[0].mouth_open_path == "characters/ramu/expressions/mouth_open.png"

    # Verify zero absolute paths or URLs anywhere in serialized JSON
    raw_json = json.dumps(tl_one.model_dump(mode="json"), ensure_ascii=False)
    assert str(tmp_path) not in raw_json
    assert "/media/" not in raw_json
    assert "\\" not in raw_json

    # 10-line scene across 2 scenes (5 lines each) -> verify gaps and global contiguity
    ten_keys = [_make_dummy_wav(tmp_path, hex(i)[2:]) for i in range(10)]
    ten_durs = [1.1] * 10  # 33 frames each @ 30fps
    doc_ten = SceneDocument.model_validate(
        _voiced_scene_dict(audio_keys=ten_keys, durations=ten_durs, scene_count=2)
    )
    tl_ten = build_timeline(doc_ten, library, settings, voice_status="voiced")
    # Per 5-line scene: 15 + 5*33 + 4*12 + 21 = 15 + 165 + 48 + 21 = 249 frames
    assert tl_ten.scenes[0].start_frame == 0
    assert tl_ten.scenes[0].end_frame == 249
    assert tl_ten.scenes[0].duration_frames == 249
    assert tl_ten.scenes[1].start_frame == 249
    assert tl_ten.scenes[1].end_frame == 498
    assert tl_ten.scenes[1].duration_frames == 249
    assert tl_ten.total_frames == sum(sc.duration_frames for sc in tl_ten.scenes) == 498

    # Also verify a single 10-line scene: 15 + 10*33 + 9*12 + 21 = 474 frames
    doc_single_ten = SceneDocument.model_validate(
        _voiced_scene_dict(audio_keys=ten_keys, durations=ten_durs, scene_count=1)
    )
    tl_single_ten = build_timeline(doc_single_ten, library, settings, voice_status="voiced")
    assert tl_single_ten.total_frames == 474
    lines = tl_single_ten.scenes[0].lines
    for idx, line in enumerate(lines):
        expected_start = 15 + idx * (33 + 12)
        assert line.start_frame == expected_start
        assert line.end_frame == expected_start + 33


def test_build_timeline_rejects_missing_hostile_zero_audio_and_limits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Validation rejects bad voice_status, zero durations, hostile audio paths, and limits."""
    library = AssetLibrary.load(REPO_ROOT / "assets")
    settings = _make_settings(tmp_path)
    valid_key = _make_dummy_wav(tmp_path, "a")

    # Wrong voice_status
    valid_doc = SceneDocument.model_validate(
        _voiced_scene_dict(audio_keys=[valid_key], durations=[1.0])
    )
    with pytest.raises(TimelineValidationError, match="voice_status"):
        build_timeline(valid_doc, library, settings, voice_status="voice_failed")

    # Zero-length duration rejected
    zero_doc = SceneDocument.model_validate(
        _voiced_scene_dict(audio_keys=[valid_key], durations=[0.0])
    )
    with pytest.raises(TimelineValidationError, match="duration_sec"):
        build_timeline(zero_doc, library, settings)

    # Missing audio file on disk rejected
    missing_doc = SceneDocument.model_validate(
        _voiced_scene_dict(audio_keys=[f"audio/{'b' * 64}.wav"], durations=[1.0])
    )
    with pytest.raises(TimelineValidationError, match="Missing audio file"):
        build_timeline(missing_doc, library, settings)

    # 0-byte audio file rejected
    empty_digest = "c" * 64
    empty_file = tmp_path / "audio" / f"{empty_digest}.wav"
    empty_file.write_bytes(b"")
    empty_doc = SceneDocument.model_validate(
        _voiced_scene_dict(audio_keys=[f"audio/{empty_digest}.wav"], durations=[1.0])
    )
    with pytest.raises(TimelineValidationError, match="empty"):
        build_timeline(empty_doc, library, settings)

    # Hostile audio_path values rejected
    for bad_audio in (
        "../secret.wav",
        "audio/not_hex.wav",
        f"audio/{'A' * 64}.wav",
        f"audio/sub/{'a' * 64}.wav",
        f"audio/{'a' * 64}.mp3",
        f"/audio/{'a' * 64}.wav",
        f"audio\\{'a' * 64}.wav",
    ):
        bad_doc = SceneDocument.model_validate(
            _voiced_scene_dict(audio_keys=[bad_audio], durations=[1.0])
        )
        with pytest.raises(TimelineValidationError, match="Invalid audio_path"):
            build_timeline(bad_doc, library, settings)

    # Symlink escape outside storage/audio/ rejected
    outside = tmp_path / f"{'e' * 64}.wav"
    outside.write_bytes(b"RIFFdata")
    sym_digest = "d" * 64
    sym_path = tmp_path / "audio" / f"{sym_digest}.wav"
    try:
        sym_path.symlink_to(outside)
    except OSError:
        sym_path.write_bytes(b"RIFFstub")
        orig_resolve = Path.resolve

        def _fake_resolve(self: Path, strict: bool = False) -> Path:
            if self.name == f"{sym_digest}.wav":
                return outside
            return orig_resolve(self, strict=strict)

        monkeypatch.setattr(Path, "resolve", _fake_resolve)

    sym_doc = SceneDocument.model_validate(
        _voiced_scene_dict(audio_keys=[f"audio/{sym_digest}.wav"], durations=[1.0])
    )
    with pytest.raises(TimelineValidationError, match="symlink|escapes"):
        build_timeline(sym_doc, library, settings)

    # MAX_VIDEO_MINUTES exceeded
    short_cap_settings = _make_settings(tmp_path, max_video_minutes=1)
    long_doc = SceneDocument.model_validate(
        _voiced_scene_dict(audio_keys=[valid_key], durations=[65.0])
    )
    with pytest.raises(TimelineValidationError, match="MAX_VIDEO_MINUTES"):
        build_timeline(long_doc, library, short_cap_settings)

    # MAX_SCENES exceeded
    two_scene_doc = SceneDocument.model_validate(
        _voiced_scene_dict(audio_keys=[valid_key, valid_key], durations=[1.0, 1.0], scene_count=2)
    )
    with pytest.raises(TimelineValidationError, match="MAX_SCENES"):
        build_timeline(two_scene_doc, library, _make_settings(tmp_path, max_scenes=1))

    # MAX_LINES_PER_SCENE exceeded
    two_line_doc = SceneDocument.model_validate(
        _voiced_scene_dict(audio_keys=[valid_key, valid_key], durations=[1.0, 1.0], scene_count=1)
    )
    with pytest.raises(TimelineValidationError, match="MAX_LINES_PER_SCENE"):
        build_timeline(two_line_doc, library, _make_settings(tmp_path, max_lines_per_scene=1))

    # Nothing written under storage/timelines/
    assert not (tmp_path / "timelines").exists()


def test_source_hash_canonical_invariance_and_fps_staleness(tmp_path: Path) -> None:
    """Key ordering/whitespace do not alter source_hash; changing VIDEO_FPS or content does."""
    library = AssetLibrary.load(REPO_ROOT / "assets")
    a1 = _make_dummy_wav(tmp_path, "1")
    payload = _voiced_scene_dict(audio_keys=[a1], durations=[1.1])

    # Re-ordered dict keys + extra whitespace JSON
    reordered_raw = json.dumps(
        {
            "scenes": [
                {
                    "dialogue": [
                        {
                            "duration_sec": 1.1,
                            "audio_path": a1,
                            "action": "pointing",
                            "emotion": "happy",
                            "text": "Line 1 text",
                            "speaker": "ramu",
                        }
                    ],
                    "characters": payload["scenes"][0]["characters"],
                    "sfx": ["birds"],
                    "music": "light_village",
                    "camera": "slow_zoom_in",
                    "time_of_day": "day",
                    "background": "village_road_day",
                    "id": 1,
                }
            ],
            "title": "Timeline Test",
        },
        indent=4,
    )
    doc_a, errs_a = parse_scene_document(payload)
    doc_b, errs_b = parse_scene_document(reordered_raw)
    assert not errs_a and doc_a is not None
    assert not errs_b and doc_b is not None

    s30 = _make_settings(tmp_path, fps=30)
    s24 = _make_settings(tmp_path, fps=24)

    hash_a = compute_timeline_source_hash(doc_a, library, s30)
    hash_b = compute_timeline_source_hash(doc_b, library, s30)
    assert hash_a == hash_b

    hash_24 = compute_timeline_source_hash(doc_a, library, s24)
    assert hash_24 != hash_a


def test_write_timeline_atomic_creates_clean_json_without_temp_files(tmp_path: Path) -> None:
    """write_timeline_atomic writes valid TimelineDocument JSON and leaves no temp artifacts."""
    library = AssetLibrary.load(REPO_ROOT / "assets")
    settings = _make_settings(tmp_path, fps=30)
    a1 = _make_dummy_wav(tmp_path, "1")
    doc = SceneDocument.model_validate(_voiced_scene_dict(audio_keys=[a1], durations=[1.0]))
    timeline = build_timeline(doc, library, settings)

    pid = uuid.uuid4()
    dest = write_timeline_atomic(timeline, pid, tmp_path)
    assert dest == timeline_snapshot_path(tmp_path, pid)
    assert dest.is_file()
    loaded = TimelineDocument.model_validate_json(dest.read_text(encoding="utf-8"))
    assert loaded == timeline

    files_in_dir = [p.name for p in dest.parent.iterdir()]
    assert files_in_dir == [f"{pid}.json"]


def test_seeded_random_200_scenes_timeline_invariants(tmp_path: Path) -> None:
    """Seeded 200-scene random test verifies non-overlap, bounds, contiguity, and totals."""
    rng = random.Random(20261203)  # noqa: S311
    library = AssetLibrary.load(REPO_ROOT / "assets")
    settings = _make_settings(tmp_path, fps=30, max_scenes=200, max_video_minutes=60)
    audio_pool = [_make_dummy_wav(tmp_path, hex(i)[2:]) for i in range(6)]
    backgrounds = ["village_road_day", "shop_interior", "night_street", "banyan_tree"]
    cameras = ["static", "slow_zoom_in", "slow_zoom_out", "pan_left", "pan_right"]
    emotions = ["neutral", "happy", "angry", "sad", "surprised"]

    scenes: list[dict[str, Any]] = []
    for scene_id in range(1, 201):
        num_lines = rng.randint(1, 8)
        dialogue: list[dict[str, Any]] = []
        for _ in range(num_lines):
            speaker = rng.choice(["ramu", "sita", "narrator"])
            dialogue.append(
                {
                    "speaker": speaker,
                    "text": f"Random dialogue line {scene_id}-{len(dialogue) + 1}",
                    "emotion": rng.choice(emotions),
                    "action": (
                        rng.choice([None, "standing", "pointing", "walking"])
                        if speaker != "narrator"
                        else None
                    ),
                    "audio_path": rng.choice(audio_pool),
                    "duration_sec": round(rng.uniform(0.05, 4.5), 3),
                }
            )
        scenes.append(
            {
                "id": scene_id,
                "background": rng.choice(backgrounds),
                "time_of_day": "day",
                "camera": rng.choice(cameras),
                "music": "light_village",
                "sfx": ["birds"],
                "characters": [
                    {
                        "id": "ramu",
                        "position": "left",
                        "pose": "standing",
                        "expression": "neutral",
                    },
                    {
                        "id": "sita",
                        "position": "right",
                        "pose": "side_view",
                        "expression": "happy",
                    },
                ],
                "dialogue": dialogue,
            }
        )

    doc = SceneDocument.model_validate({"title": "Randomized 200", "scenes": scenes})
    timeline = build_timeline(doc, library, settings)
    assert len(timeline.scenes) == 200

    start_pad = seconds_to_frames(settings.scene_start_pad_sec, settings.video_fps)
    gap = seconds_to_frames(settings.line_gap_sec, settings.video_fps)
    end_pad = seconds_to_frames(settings.scene_end_pad_sec, settings.video_fps)

    expected_global_start = 0
    for scene in timeline.scenes:
        assert scene.start_frame == expected_global_start
        assert scene.end_frame == scene.start_frame + scene.duration_frames
        expected_global_start = scene.end_frame

        prev_end: int | None = None
        for line in scene.lines:
            assert start_pad <= line.start_frame < line.end_frame <= scene.duration_frames - end_pad
            if prev_end is not None:
                assert line.start_frame > prev_end
                assert line.start_frame == prev_end + gap
            prev_end = line.end_frame

    assert timeline.total_frames == expected_global_start
    assert timeline.total_frames == sum(sc.duration_frames for sc in timeline.scenes)


def _setup_timeline_api(
    tmp_path: Path,
    *,
    scene_payload: dict[str, Any],
    fps: int = 30,
) -> tuple[TestClient, Settings]:
    class _FakeLLM:
        provider_name = "fake_llm"

        def __init__(self, payload: dict[str, Any]) -> None:
            self._raw = json.dumps(payload, ensure_ascii=False)

        def generate(
            self, system: str, user: str, max_tokens: int, timeout_sec: float
        ) -> LLMResponse:
            _ = (system, user, max_tokens, timeout_sec)
            return LLMResponse(text=self._raw, input_tokens=10, output_tokens=20)

    db_url = f"sqlite:///{(tmp_path / 'tl_api.db').as_posix()}"
    backend_dir = Path(__file__).resolve().parents[1]
    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    cfg.set_main_option("storytoon.storage_dir", str(tmp_path))
    command.upgrade(cfg, "head")

    settings = Settings(
        app_env="test",
        database_url=db_url,
        assets_dir=REPO_ROOT / "assets",
        storage_dir=tmp_path,
        video_fps=fps,
        tts_provider="fake",
        _env_file=None,
    )
    app = create_app(settings)
    app.state.llm_provider = _FakeLLM(scene_payload)
    app.state.tts_provider = FakeTTSProvider(storage_dir=tmp_path)
    return TestClient(app, headers={"X-Requested-With": "StoryToon"}), settings


def _register_owner(client: TestClient) -> None:
    resp = client.post(
        "/auth/register",
        json={"email": "timeline@example.com", "password": "strong-password-123"},
    )
    assert resp.status_code == 201


def _api_sample_scene_payload() -> dict[str, Any]:
    return {
        "title": "Timeline API Sample",
        "scenes": [
            {
                "id": 1,
                "background": "village_road_day",
                "time_of_day": "day",
                "camera": "slow_zoom_in",
                "music": "light_village",
                "sfx": ["birds"],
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
                        "pose": "back_view",
                        "expression": "neutral",
                    },
                ],
                "dialogue": [
                    {
                        "speaker": "ramu",
                        "text": "सुप्रभात सीता!",
                        "emotion": "happy",
                        "action": "pointing",
                    },
                    {
                        "speaker": "sita",
                        "text": "हाँ रामू, चलो!",
                        "emotion": "happy",
                    },
                ],
            }
        ],
    }


def _assert_timeline_invariant(project_data: dict[str, Any]) -> None:
    """Assert timeline_json exists only when voice_status == 'voiced'."""
    if project_data["timeline_json"] is not None:
        assert project_data["voice_status"] == "voiced"


def test_timeline_endpoints_happy_path_404_stale_and_snapshot_mismatch(
    tmp_path: Path,
) -> None:
    """POST/GET /projects/{id}/timeline handle 404, relative keys, FPS stale, and hash mismatch."""
    client, settings = _setup_timeline_api(tmp_path, scene_payload=_api_sample_scene_payload())
    with client:
        _register_owner(client)
        created = client.post(
            "/projects",
            json={
                "title": "Timeline API",
                "script": "Ramu and Sita greet each other.",
                "selected_characters": ["ramu", "sita"],
                "language": "hi",
            },
        ).json()
        pid = created["id"]

        assert client.get(f"/projects/{pid}/timeline").status_code == 404
        assert client.post(f"/projects/{pid}/timeline").status_code == 422
        assert client.post(f"/projects/{pid}/analyze").status_code == 200
        assert client.post(f"/projects/{pid}/timeline").status_code == 422
        assert client.post(f"/projects/{pid}/voice").status_code == 200

        built = client.post(f"/projects/{pid}/timeline")
        assert built.status_code == 200
        bdata = built.json()
        assert bdata["is_stale"] is False
        assert bdata["error"] is None
        assert bdata["snapshot_path"] == f"timelines/{pid}.json"
        assert bdata["timeline"]["fps"] == 30
        assert bdata["timeline"]["total_frames"] > 0

        snapshot_file = timeline_snapshot_path(tmp_path, uuid.UUID(pid))
        assert snapshot_file.is_file()

        fetched = client.get(f"/projects/{pid}/timeline")
        assert fetched.status_code == 200
        assert fetched.json()["is_stale"] is False
        assert fetched.json()["error"] is None

        # Changing VIDEO_FPS marks the timeline stale
        client.app.state.settings = Settings(  # type: ignore[attr-defined]
            app_env="test",
            database_url=settings.database_url,
            assets_dir=settings.assets_dir,
            storage_dir=settings.storage_dir,
            video_fps=24,
            tts_provider="fake",
            jwt_secret_key=SecretStr(settings.get_jwt_secret()),
            _env_file=None,
        )
        stale_resp = client.get(f"/projects/{pid}/timeline")
        assert stale_resp.status_code == 200
        assert stale_resp.json()["is_stale"] is True
        assert stale_resp.json()["error"] is None

        # Restore 30fps and tamper with snapshot on disk -> error reports hash mismatch
        client.app.state.settings = settings  # type: ignore[attr-defined]
        disk_obj = json.loads(snapshot_file.read_text(encoding="utf-8"))
        disk_obj["total_frames"] = disk_obj["total_frames"] + 1
        disk_obj["scenes"][0]["duration_frames"] += 1
        disk_obj["scenes"][0]["end_frame"] += 1
        snapshot_file.write_text(json.dumps(disk_obj), encoding="utf-8")

        mismatch_resp = client.get(f"/projects/{pid}/timeline")
        assert mismatch_resp.status_code == 200
        mdata = mismatch_resp.json()
        assert mdata["is_stale"] is False
        assert mdata["error"] is not None
        assert "hash does not match" in mdata["error"]

        # Deleting snapshot reports missing snapshot error while returning DB timeline
        snapshot_file.unlink()
        missing_snap = client.get(f"/projects/{pid}/timeline")
        assert missing_snap.status_code == 200
        assert missing_snap.json()["error"] is not None
        assert "missing" in missing_snap.json()["error"]


def test_timeline_invariant_across_lifecycle(tmp_path: Path) -> None:
    """timeline_json exists only when voice_status == 'voiced' across all mutations."""

    class _FailLine2TTS:
        provider_name = "fake"
        model_name = "fail-line2-v1"
        output_format = "wav_44100_mono_pcm"

        def __init__(self, storage_dir: Path) -> None:
            self._inner = FakeTTSProvider(storage_dir=storage_dir)
            self.fail_on_call: int | None = None
            self.calls = 0

        def synthesize(self, text: str, voice: str, language: TTSLanguage) -> TTSResult:
            self.calls += 1
            if self.fail_on_call is not None and self.calls == self.fail_on_call:
                raise TTSApiError("line 2 outage")
            return self._inner.synthesize(text, voice, language)

    class _FailLLM:
        provider_name = "fail_llm"

        def generate(
            self, system: str, user: str, max_tokens: int, timeout_sec: float
        ) -> LLMResponse:
            _ = (system, user, max_tokens, timeout_sec)
            raise LLMApiError("llm outage")

    client, _ = _setup_timeline_api(tmp_path, scene_payload=_api_sample_scene_payload())
    tts = _FailLine2TTS(tmp_path)
    client.app.state.tts_provider = tts  # type: ignore[attr-defined]

    with client:
        _register_owner(client)
        draft = client.post(
            "/projects",
            json={
                "title": "Timeline Invariant",
                "script": "Ramu and Sita speak.",
                "selected_characters": ["ramu", "sita"],
            },
        ).json()
        pid = draft["id"]
        _assert_timeline_invariant(draft)

        analyzed = client.post(f"/projects/{pid}/analyze").json()
        assert analyzed["timeline_json"] is None
        _assert_timeline_invariant(analyzed)

        voiced = client.post(f"/projects/{pid}/voice").json()
        assert voiced["voice_status"] == "voiced"
        assert voiced["timeline_json"] is None
        _assert_timeline_invariant(voiced)

        assert client.post(f"/projects/{pid}/timeline").status_code == 200
        with_tl = client.get(f"/projects/{pid}").json()
        assert with_tl["timeline_json"] is not None
        _assert_timeline_invariant(with_tl)

        # Failed re-analysis preserves old consistent voiced + timeline_json
        good_llm = client.app.state.llm_provider  # type: ignore[attr-defined]
        client.app.state.llm_provider = _FailLLM()  # type: ignore[attr-defined]
        assert client.post(f"/projects/{pid}/analyze").status_code == 502
        after_fail_analyze = client.get(f"/projects/{pid}").json()
        assert after_fail_analyze["voice_status"] == "voiced"
        assert after_fail_analyze["timeline_json"] == with_tl["timeline_json"]
        _assert_timeline_invariant(after_fail_analyze)

        # Restore good LLM; successful re-analysis clears voice_status and timeline_json together
        client.app.state.llm_provider = good_llm  # type: ignore[attr-defined]
        reanalyzed = client.post(f"/projects/{pid}/analyze").json()
        assert reanalyzed["voice_status"] is None
        assert reanalyzed["timeline_json"] is None
        _assert_timeline_invariant(reanalyzed)

        # Re-voice + build timeline, then re-voice with failure clears timeline_json atomically
        assert client.post(f"/projects/{pid}/voice").status_code == 200
        assert client.post(f"/projects/{pid}/timeline").status_code == 200
        tts.calls = 0
        tts.fail_on_call = 2
        assert client.post(f"/projects/{pid}/voice").status_code == 502
        after_voice_fail = client.get(f"/projects/{pid}").json()
        assert after_voice_fail["voice_status"] == "voice_failed"
        assert after_voice_fail["timeline_json"] is None
        _assert_timeline_invariant(after_voice_fail)

        # Resume voicing succeeds and still keeps timeline_json cleared until rebuilt
        tts.fail_on_call = None
        resumed = client.post(f"/projects/{pid}/voice").json()
        assert resumed["voice_status"] == "voiced"
        assert resumed["timeline_json"] is None
        _assert_timeline_invariant(resumed)
