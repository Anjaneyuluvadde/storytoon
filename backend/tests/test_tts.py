import json
import logging
import shutil
import subprocess
import uuid
import wave
from datetime import timedelta
from pathlib import Path
from typing import Any, Literal

import httpx
import pytest
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from alembic import command
from app.config import REPO_ROOT, Settings
from app.db import create_db_engine
from app.main import create_app
from app.models.project import Project, utc_now
from app.schemas.assets import VoiceConfig
from app.services.asset_library import AssetLibrary
from app.services.llm import LLMApiError, LLMProvider, LLMResponse
from app.services.tts import (
    AzureTTSProvider,
    ElevenLabsProvider,
    FakeTTSProvider,
    TTSApiError,
    TTSAudioError,
    TTSConfigError,
    TTSLanguage,
    TTSResult,
    create_tts_provider,
    probe_audio_file,
    resolve_line_provider_and_voice,
    try_read_cached_audio,
)
from app.services.tts.fake_provider import _generate_soft_tone_wav
from app.services.voicer import (
    VoicingPreconditionError,
    detect_line_language,
    voice_project_scenes,
)


class _FakeLLMForVoice:
    provider_name = "fake_llm"

    def __init__(self, scene_payload: dict[str, Any]) -> None:
        self._payload = json.dumps(scene_payload, ensure_ascii=False)

    def generate(
        self, system: str, user: str, max_tokens: int, timeout_sec: float
    ) -> LLMResponse:
        _ = (system, user, max_tokens, timeout_sec)
        return LLMResponse(text=self._payload, input_tokens=10, output_tokens=20)


def _sample_scene_payload(
    *,
    ramu_text: str = "सुप्रभात सीता! आज मौसम बहुत अच्छा है।",
    narrator_text: str = "Both walked down the sunlit village road.",
    sita_text: str = "हाँ रामू, चलो चलें!",
    background: str = "village_road_day",
) -> dict[str, Any]:
    return {
        "title": "नूडल्स की दुकान",
        "scenes": [
            {
                "id": 1,
                "background": background,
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
                        "text": ramu_text,
                        "emotion": "happy",
                        "action": "pointing",
                    },
                    {
                        "speaker": "narrator",
                        "text": narrator_text,
                        "emotion": "neutral",
                    },
                    {
                        "speaker": "sita",
                        "text": sita_text,
                        "emotion": "happy",
                    },
                ],
            }
        ],
    }


def _setup_migrated_app(
    tmp_path: Path,
    *,
    scene_payload: dict[str, Any] | None = None,
    tts_provider_name: Literal["fake", "elevenlabs", "azure"] = "fake",
    max_tts_chars: int = 20000,
    voicing_stale_timeout_sec: int = 300,
    elevenlabs_key: str | None = None,
    azure_key: str | None = None,
    tts_override: Any = None,
    app_env: Literal["development", "staging", "production", "test"] = "test",
    enable_dev_public_media: bool = False,
) -> tuple[TestClient, str]:
    db_url = f"sqlite:///{(tmp_path / 'tts_test.db').as_posix()}"
    backend_dir = Path(__file__).resolve().parents[1]
    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    cfg.set_main_option("storytoon.storage_dir", str(tmp_path))
    command.upgrade(cfg, "head")

    settings = Settings(
        app_env=app_env,
        enable_dev_public_media=enable_dev_public_media,
        database_url=db_url,
        storage_dir=tmp_path,
        assets_dir=REPO_ROOT / "assets",
        tts_provider=tts_provider_name,
        max_tts_characters_per_project=max_tts_chars,
        voicing_stale_timeout_sec=voicing_stale_timeout_sec,
        elevenlabs_api_key=elevenlabs_key,
        azure_speech_key=azure_key,
        _env_file=None,
    )
    app = create_app(settings)
    if scene_payload is not None:
        llm_provider: LLMProvider = _FakeLLMForVoice(scene_payload)
        app.state.llm_provider = llm_provider
    if tts_override is not None:
        app.state.tts_provider = tts_override
    return TestClient(app, headers={"X-Requested-With": "StoryToon"}), db_url


def _register_owner(client: TestClient) -> None:
    resp = client.post(
        "/auth/register",
        json={"email": "tts@example.com", "password": "strong-password-123"},
    )
    assert resp.status_code == 201


def _make_sample_mp3_bytes(tmp_path: Path) -> bytes:
    """Generate a tiny real MP3 from a soft WAV using ffmpeg for mocked ElevenLabs tests."""
    ffmpeg_bin = shutil.which("ffmpeg")
    assert ffmpeg_bin is not None
    wav_bytes = _generate_soft_tone_wav(0.6, 330.0)
    src = tmp_path / "seed.wav"
    dst = tmp_path / "seed.mp3"
    src.write_bytes(wav_bytes)
    subprocess.run(  # noqa: S603
        [ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error", "-i", str(src), str(dst)],
        check=True,
        timeout=15,
    )
    return dst.read_bytes()


def test_fake_provider_generates_real_audible_wav_ffprobe_and_cache_hit(
    tmp_path: Path,
) -> None:
    """FakeTTSProvider produces non-silent normalized WAVs, ffprobe > 0, and caches repeats."""
    provider = FakeTTSProvider(storage_dir=tmp_path)

    short_res = provider.synthesize("Hi!", "hi-IN-MadhurNeural", "en")
    long_res = provider.synthesize(
        "This is a substantially longer dialogue line for proportionality testing.",
        "hi-IN-MadhurNeural",
        "en",
    )

    assert short_res.provider == "fake"
    assert short_res.cached is False
    assert short_res.audio_path.startswith("audio/")
    assert short_res.audio_path.endswith(".wav")
    assert short_res.sample_rate == 44100
    assert short_res.duration_sec > 0.0
    assert long_res.duration_sec > short_res.duration_sec
    assert provider.synthesis_calls == 2

    wav_file = tmp_path / short_res.audio_path
    probed_dur, probed_sr = probe_audio_file(wav_file)
    assert probed_dur == short_res.duration_sec
    assert probed_sr == 44100

    # Verify real audible soft tone (not silence)
    with wave.open(str(wav_file), "rb") as wf:
        assert wf.getnchannels() == 1
        assert wf.getframerate() == 44100
        raw_frames = wf.readframes(wf.getnframes())
    assert any(byte != 0 for byte in raw_frames)

    # Repeat call hits cache with zero synthesis calls
    repeat_res = provider.synthesize("Hi!", "hi-IN-MadhurNeural", "en")
    assert repeat_res.cached is True
    assert repeat_res.audio_path == short_res.audio_path
    assert repeat_res.duration_sec == short_res.duration_sec
    assert provider.synthesis_calls == 2


def test_zero_length_or_corrupt_cache_file_is_never_served_and_purged(tmp_path: Path) -> None:
    """Empty or header-only cached files fail ffprobe and are deleted rather than reused."""
    audio_dir = tmp_path / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)
    provider = FakeTTSProvider(storage_dir=tmp_path)
    first = provider.synthesize("Check cache integrity", "hi-IN-MadhurNeural", "en")
    cached_file = tmp_path / first.audio_path
    assert provider.synthesis_calls == 1

    # Corrupt cached file to 0 bytes
    cached_file.write_bytes(b"")
    assert try_read_cached_audio(cached_file) is None
    assert not cached_file.exists()

    # Re-synthesizing rebuilds valid audio
    rebuilt = provider.synthesize("Check cache integrity", "hi-IN-MadhurNeural", "en")
    assert rebuilt.cached is False
    assert rebuilt.duration_sec > 0.0
    assert provider.synthesis_calls == 2

    # 0-second valid WAV header only is rejected by probe_audio_file
    empty_wav = audio_dir / "zero.wav"
    with wave.open(str(empty_wav), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(44100)
        wf.writeframes(b"")
    with pytest.raises(TTSAudioError):
        probe_audio_file(empty_wav)


def test_language_routing_and_character_vs_narrator_voice_selection(tmp_path: Path) -> None:
    """Auto language detects Devanagari per line; character & narrator voices resolve safely."""
    assert detect_line_language("नमस्ते रामू", "auto") == "hi"
    assert detect_line_language("Hello Ramu", "auto") == "en"
    assert detect_line_language("Hello Ramu", "hi") == "hi"
    assert detect_line_language("नमस्ते रामू", "en") == "en"

    library = AssetLibrary.load(REPO_ROOT / "assets")

    fake_settings = Settings(
        app_env="test",
        database_url=f"sqlite:///{(tmp_path / 'lang_fake.db').as_posix()}",
        storage_dir=tmp_path,
        tts_provider="fake",
        _env_file=None,
    )
    assert resolve_line_provider_and_voice(
        speaker="ramu", line_language="hi", library=library, settings=fake_settings
    ) == ("fake", "hi-IN-MadhurNeural")
    assert resolve_line_provider_and_voice(
        speaker="sita", line_language="hi", library=library, settings=fake_settings
    ) == ("fake", "hi-IN-SwaraNeural")
    assert resolve_line_provider_and_voice(
        speaker="narrator", line_language="en", library=library, settings=fake_settings
    ) == ("fake", "fake-narrator-en")

    el_settings = Settings(
        app_env="test",
        database_url=f"sqlite:///{(tmp_path / 'lang_el.db').as_posix()}",
        storage_dir=tmp_path,
        tts_provider="elevenlabs",
        narrator_voice_elevenlabs_hi="custom_el_hi",
        _env_file=None,
    )
    assert resolve_line_provider_and_voice(
        speaker="ramu", line_language="hi", library=library, settings=el_settings
    ) == ("elevenlabs", "placeholder_elevenlabs_ramu")
    assert resolve_line_provider_and_voice(
        speaker="sita", line_language="hi", library=library, settings=el_settings
    ) == ("elevenlabs", "placeholder_elevenlabs_sita")
    assert resolve_line_provider_and_voice(
        speaker="narrator", line_language="hi", library=library, settings=el_settings
    ) == ("elevenlabs", "custom_el_hi")

    az_settings = Settings(
        app_env="test",
        database_url=f"sqlite:///{(tmp_path / 'lang_az.db').as_posix()}",
        storage_dir=tmp_path,
        tts_provider="azure",
        _env_file=None,
    )
    assert resolve_line_provider_and_voice(
        speaker="ramu", line_language="hi", library=library, settings=az_settings
    ) == ("azure", "hi-IN-MadhurNeural")
    assert resolve_line_provider_and_voice(
        speaker="narrator", line_language="hi", library=library, settings=az_settings
    ) == ("azure", "hi-IN-MadhurNeural")

    assert isinstance(create_tts_provider("fake", fake_settings), FakeTTSProvider)
    with pytest.raises(TTSConfigError, match="ELEVENLABS_API_KEY"):
        create_tts_provider("elevenlabs", fake_settings)
    with pytest.raises(TTSConfigError, match="AZURE_SPEECH_KEY"):
        create_tts_provider("azure", fake_settings)


def test_hostile_voice_ids_regions_and_ssml_xml_escaping(tmp_path: Path) -> None:
    """Hostile voice IDs/regions are rejected; valid voices URL-quote and SSML XML-escapes."""
    for bad_voice in ("../admin?x=1", "voice\"onload=\"1", "bad voice", "a/b"):
        with pytest.raises(ValueError):
            VoiceConfig(voice_id=bad_voice, language="hi")

        fake_provider = FakeTTSProvider(storage_dir=tmp_path)
        with pytest.raises(TTSConfigError):
            fake_provider.synthesize("Hello", bad_voice, "en")

    with pytest.raises(TTSConfigError, match="AZURE_SPEECH_REGION"):
        AzureTTSProvider(
            api_key="az-test-key-12345",
            region="eastus.evil.com/x",
            storage_dir=tmp_path,
        )

    azure = AzureTTSProvider(
        api_key="az-test-key-12345",
        region="centralindia",
        storage_dir=tmp_path,
    )
    with pytest.raises(TTSConfigError):
        azure.build_ssml(text="Hello", voice="hi-IN-MadhurNeural'/><evil/>", language="hi")

    ssml = azure.build_ssml(
        text="Ramu <script> & 'Sita' \"hi\"",
        voice="hi-IN-MadhurNeural",
        language="hi",
    )
    assert "&lt;script&gt;" in ssml
    assert "&amp;" in ssml
    assert "&apos;Sita&apos;" in ssml
    assert "&quot;hi&quot;" in ssml
    assert "<voice name='hi-IN-MadhurNeural'>" in ssml


def test_elevenlabs_language_code_model_gating_and_retry_and_redaction(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """ElevenLabs omits language_code for eleven_multilingual_v2, retries 503/429, never 400."""
    mp3_bytes = _make_sample_mp3_bytes(tmp_path)
    secret = "sk_fake_elevenlabs_secret_token_9876543210"  # noqa: S105

    # 1. eleven_multilingual_v2 omits language_code; 503 -> 200 succeeds with fake sleep
    seen_requests: list[tuple[str, dict[str, Any]]] = []
    attempt_counter = 0

    def _handler_v2(request: httpx.Request) -> httpx.Response:
        nonlocal attempt_counter
        attempt_counter += 1
        seen_requests.append((str(request.url), json.loads(request.content.decode("utf-8"))))
        if attempt_counter == 1:
            return httpx.Response(
                503,
                json={"detail": {"status": "service_unavailable", "message": f"Busy {secret}"}},
            )
        return httpx.Response(200, content=mp3_bytes, headers={"content-type": "audio/mpeg"})

    sleeps: list[float] = []
    client_v2 = httpx.Client(transport=httpx.MockTransport(_handler_v2))
    el_v2 = ElevenLabsProvider(
        api_key=secret,
        storage_dir=tmp_path / "v2",
        model_id="eleven_multilingual_v2",
        client=client_v2,
        sleep_fn=sleeps.append,
        jitter_fn=lambda: 0.25,
    )
    with caplog.at_level(logging.WARNING, logger="storytoon.tts.elevenlabs"):
        res = el_v2.synthesize("Hello world", "Voice_ID-123", "hi")

    assert res.provider == "elevenlabs"
    assert res.attempts == 2
    assert res.duration_sec > 0.0
    assert sleeps == [2.25]
    assert "language_code" not in seen_requests[0][1]
    assert "output_format=mp3_44100_128" in seen_requests[0][0]
    assert "provider=elevenlabs" in caplog.text
    assert secret not in caplog.text

    # 2. eleven_flash_v2_5 includes language_code; 429 respects Retry-After capped at 30s
    seen_flash: list[dict[str, Any]] = []
    flash_attempts = 0

    def _handler_flash(request: httpx.Request) -> httpx.Response:
        nonlocal flash_attempts
        flash_attempts += 1
        seen_flash.append(json.loads(request.content.decode("utf-8")))
        if flash_attempts == 1:
            return httpx.Response(
                429,
                headers={"Retry-After": "90"},
                json={"detail": {"status": "rate_limited", "message": "Too fast"}},
            )
        return httpx.Response(200, content=mp3_bytes)

    flash_sleeps: list[float] = []
    el_flash = ElevenLabsProvider(
        api_key=secret,
        storage_dir=tmp_path / "flash",
        model_id="eleven_flash_v2_5",
        client=httpx.Client(transport=httpx.MockTransport(_handler_flash)),
        sleep_fn=flash_sleeps.append,
    )
    flash_res = el_flash.synthesize("नमस्ते", "Voice_ID-123", "hi")
    assert flash_res.attempts == 2
    assert flash_sleeps == [30.0]
    assert seen_flash[0]["language_code"] == "hi"

    # 3. 400 never retried and redacts key
    bad_calls = 0

    def _handler_400(_request: httpx.Request) -> httpx.Response:
        nonlocal bad_calls
        bad_calls += 1
        return httpx.Response(
            400,
            json={"detail": {"status": "invalid_request", "message": f"Bad key {secret}"}},
        )

    bad_sleeps: list[float] = []
    el_400 = ElevenLabsProvider(
        api_key=secret,
        storage_dir=tmp_path / "el400",
        client=httpx.Client(transport=httpx.MockTransport(_handler_400)),
        sleep_fn=bad_sleeps.append,
    )
    with pytest.raises(TTSApiError) as exc_info:
        el_400.synthesize("Hello", "Voice_ID-123", "en")
    assert bad_calls == 1
    assert bad_sleeps == []
    assert "elevenlabs" in str(exc_info.value).lower()
    assert "[REDACTED]" in str(exc_info.value)
    assert secret not in str(exc_info.value)


def test_azure_tts_retry_400_no_retry_and_redaction(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """AzureTTSProvider retries transient 503, never retries 400, and redacts AZURE_SPEECH_KEY."""
    wav_bytes = _generate_soft_tone_wav(0.6, 280.0)
    secret = "azure_secret_key_must_never_leak_123456"  # noqa: S105

    # Persistent 503 ends after 3 attempts
    calls_503 = 0

    def _handler_503(_request: httpx.Request) -> httpx.Response:
        nonlocal calls_503
        calls_503 += 1
        return httpx.Response(503, text=f"Service overloaded for {secret}")

    sleeps_503: list[float] = []
    az_503 = AzureTTSProvider(
        api_key=secret,
        region="centralindia",
        storage_dir=tmp_path / "az503",
        max_attempts=3,
        client=httpx.Client(transport=httpx.MockTransport(_handler_503)),
        sleep_fn=sleeps_503.append,
        jitter_fn=lambda: 0.2,
    )
    with caplog.at_level(logging.WARNING, logger="storytoon.tts.azure"):
        with pytest.raises(TTSApiError) as exc_503:
            az_503.synthesize("नमस्ते", "hi-IN-MadhurNeural", "hi")
    assert calls_503 == 3
    assert sleeps_503 == [2.2, 5.2]
    assert "azure" in str(exc_503.value).lower()
    assert "503" in str(exc_503.value)
    assert "[REDACTED]" in str(exc_503.value)
    assert secret not in str(exc_503.value)
    assert secret not in caplog.text

    # 400 never retried; 200 after 503 succeeds
    calls_400 = 0

    def _handler_400(_request: httpx.Request) -> httpx.Response:
        nonlocal calls_400
        calls_400 += 1
        return httpx.Response(400, text=f"Bad SSML {secret}")

    sleeps_400: list[float] = []
    az_400 = AzureTTSProvider(
        api_key=secret,
        region="centralindia",
        storage_dir=tmp_path / "az400",
        client=httpx.Client(transport=httpx.MockTransport(_handler_400)),
        sleep_fn=sleeps_400.append,
    )
    with pytest.raises(TTSApiError):
        az_400.synthesize("Hello", "en-IN-NeerjaNeural", "en")
    assert calls_400 == 1
    assert sleeps_400 == []

    # 200 success verifies URL, headers, and XML body
    seen_headers: dict[str, str] = {}

    def _handler_ok(request: httpx.Request) -> httpx.Response:
        seen_headers.update({k.lower(): v for k, v in request.headers.items()})
        return httpx.Response(200, content=wav_bytes)

    az_ok = AzureTTSProvider(
        api_key=secret,
        region="centralindia",
        storage_dir=tmp_path / "azok",
        client=httpx.Client(transport=httpx.MockTransport(_handler_ok)),
    )
    ok_res = az_ok.synthesize("Hello", "en-IN-NeerjaNeural", "en")
    assert ok_res.provider == "azure"
    assert ok_res.sample_rate == 44100
    assert seen_headers["ocp-apim-subscription-key"] == secret
    assert seen_headers["x-microsoft-outputformat"] == "riff-44100hz-16bit-mono-pcm"


def test_voicing_endpoint_happy_path_stale_audio_reanalysis_and_logging(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """POST /projects/{id}/voice stores audio/<hash>.wav, audio_urls, and clears on re-analyze."""
    dialogue_marker = "UNIQUE_DIALOGUE_LINE_TEXT_DO_NOT_LOG"
    payload = _sample_scene_payload(ramu_text=dialogue_marker)
    client, db_url = _setup_migrated_app(tmp_path, scene_payload=payload)

    with client:
        _register_owner(client)
        created = client.post(
            "/projects",
            json={
                "title": "Voice Happy Path",
                "script": "Ramu and Sita meet on the road.",
                "selected_characters": ["ramu", "sita"],
                "language": "auto",
            },
        ).json()
        project_id = created["id"]

        analyzed = client.post(f"/projects/{project_id}/analyze")
        assert analyzed.status_code == 200
        assert analyzed.json()["status"] == "analyzed"
        assert analyzed.json()["voice_status"] is None

        with caplog.at_level(logging.INFO, logger="storytoon.voicer"):
            voiced = client.post(f"/projects/{project_id}/voice")
        assert voiced.status_code == 200
        vdata = voiced.json()
        assert vdata["status"] == "analyzed"
        assert vdata["voice_status"] == "voiced"
        assert dialogue_marker not in caplog.text

        lines = vdata["scene_json"]["scenes"][0]["dialogue"]
        assert len(lines) == 3
        for line in lines:
            assert line["audio_path"].startswith("audio/")
            assert line["audio_path"].endswith(".wav")
            assert line["duration_sec"] > 0.0
            rel_url = vdata["audio_urls"][line["audio_path"]]
            assert rel_url.startswith(f"/projects/{project_id}/media/audio/")
            audio_resp = client.get(rel_url)
            assert audio_resp.status_code == 200
            assert audio_resp.content[:4] == b"RIFF"

        # Stale audio test: edit only line 2's text and re-voice -> only 1 line synthesized
        engine = create_db_engine(db_url, storage_dir=tmp_path)
        try:
            with Session(engine) as session:
                row = session.get(Project, uuid.UUID(project_id))
                assert row is not None and row.scene_json is not None
                updated_scene = json.loads(json.dumps(row.scene_json))
                updated_scene["scenes"][0]["dialogue"][1]["text"] = (
                    "Updated narrator text triggers re-synthesis."
                )
                row.scene_json = updated_scene
                session.commit()
        finally:
            engine.dispose()

        lib = AssetLibrary.load(REPO_ROOT / "assets")
        settings = Settings(
            app_env="test",
            database_url=db_url,
            storage_dir=tmp_path,
            assets_dir=REPO_ROOT / "assets",
            tts_provider="fake",
            _env_file=None,
        )
        fake_tts = FakeTTSProvider(storage_dir=tmp_path)
        revoiced = voice_project_scenes(
            scene_json=updated_scene,
            project_language="auto",
            library=lib,
            settings=settings,
            provider=fake_tts,
            project_id=project_id,
        )
        assert revoiced.cached_count == 2
        assert revoiced.synthesized_count == 1
        assert fake_tts.synthesis_calls == 1
        assert revoiced.document.scenes[0].dialogue[0].audio_path == lines[0]["audio_path"]
        assert revoiced.document.scenes[0].dialogue[2].audio_path == lines[2]["audio_path"]
        assert revoiced.document.scenes[0].dialogue[1].audio_path != lines[1]["audio_path"]

        # Re-analysis clears voice_status and all audio_path / duration_sec fields
        reanalyzed = client.post(f"/projects/{project_id}/analyze")
        assert reanalyzed.status_code == 200
        rdata = reanalyzed.json()
        assert rdata["voice_status"] is None
        assert rdata["audio_urls"] == {}
        for line in rdata["scene_json"]["scenes"][0]["dialogue"]:
            assert line["audio_path"] is None
            assert line["duration_sec"] is None


def test_partial_failure_saves_progress_and_resumes_from_cache(tmp_path: Path) -> None:
    """Partial failure sets voice_status='voice_failed', keeps cached lines, and resumes."""

    class _PartialFailTTSProvider:
        provider_name = "fake"
        model_name = "partial-fail-v1"
        output_format = "wav_44100_mono_pcm"

        def __init__(self, storage_dir: Path) -> None:
            self._inner = FakeTTSProvider(storage_dir=storage_dir)
            self.fail_on_call: int | None = 2
            self.calls: int = 0

        def synthesize(self, text: str, voice: str, language: TTSLanguage) -> TTSResult:
            self.calls += 1
            if self.fail_on_call is not None and self.calls == self.fail_on_call:
                raise TTSApiError("azure TTS API returned HTTP 503: temporary glitch")
            return self._inner.synthesize(text, voice, language)

    partial_provider = _PartialFailTTSProvider(tmp_path)
    client, _ = _setup_migrated_app(
        tmp_path,
        scene_payload=_sample_scene_payload(),
        tts_override=partial_provider,
    )

    with client:
        _register_owner(client)
        created = client.post(
            "/projects",
            json={
                "title": "Partial Fail",
                "script": "Ramu and Sita talk.",
                "selected_characters": ["ramu", "sita"],
                "language": "auto",
            },
        ).json()
        pid = created["id"]
        assert client.post(f"/projects/{pid}/analyze").status_code == 200

        failed = client.post(f"/projects/{pid}/voice")
        assert failed.status_code == 502
        fetched = client.get(f"/projects/{pid}").json()
        assert fetched["status"] == "analyzed"
        assert fetched["voice_status"] == "voice_failed"
        assert "scene 1, line 2" in (fetched["error_message"] or "")
        # Line 1 already synthesized and persisted
        line1_audio = fetched["scene_json"]["scenes"][0]["dialogue"][0]["audio_path"]
        assert line1_audio is not None
        assert fetched["scene_json"]["scenes"][0]["dialogue"][1]["audio_path"] is None
        assert partial_provider._inner.synthesis_calls == 1

        # Clear fault and resume: line 1 hits cache (0 synthesis calls), lines 2 & 3 synthesize
        partial_provider.fail_on_call = None
        resumed = client.post(f"/projects/{pid}/voice")
        assert resumed.status_code == 200
        rdata = resumed.json()
        assert rdata["voice_status"] == "voiced"
        assert rdata["scene_json"]["scenes"][0]["dialogue"][0]["audio_path"] == line1_audio
        assert partial_provider._inner.synthesis_calls == 3


def test_voicing_cost_guard_needs_review_gate_and_409_lock(tmp_path: Path) -> None:
    """Cost guard, needs_review gate, and 409 lock + stale timeout behave safely."""
    fake_tts = FakeTTSProvider(storage_dir=tmp_path)
    client, db_url = _setup_migrated_app(
        tmp_path,
        scene_payload=_sample_scene_payload(),
        max_tts_chars=10,
        voicing_stale_timeout_sec=60,
        tts_override=fake_tts,
    )

    with client:
        _register_owner(client)
        created = client.post(
            "/projects",
            json={
                "title": "Cost Guard",
                "script": "Ramu speaks.",
                "selected_characters": ["ramu", "sita"],
            },
        ).json()
        pid = created["id"]
        assert client.post(f"/projects/{pid}/analyze").status_code == 200

        too_expensive = client.post(f"/projects/{pid}/voice")
        assert too_expensive.status_code == 422
        assert "MAX_TTS_CHARACTERS_PER_PROJECT" in too_expensive.json()["error"]["message"]
        assert fake_tts.synthesis_calls == 0

        # needs_review requires explicit allow_needs_review=True
        engine = create_db_engine(db_url, storage_dir=tmp_path)
        try:
            with Session(engine) as session:
                row = session.get(Project, uuid.UUID(pid))
                assert row is not None
                row.status = "needs_review"
                row.voice_status = None
                session.commit()

            blocked = client.post(f"/projects/{pid}/voice")
            assert blocked.status_code == 422
            assert "allow_needs_review" in blocked.json()["error"]["message"]

            # Active voicing returns 409; stale past timeout allows re-voicing
            with Session(engine) as session:
                row = session.get(Project, uuid.UUID(pid))
                assert row is not None
                row.status = "analyzed"
                row.voice_status = "voicing"
                row.updated_at = utc_now()
                session.commit()

            conflict = client.post(f"/projects/{pid}/voice")
            assert conflict.status_code == 409

            with Session(engine) as session:
                row = session.get(Project, uuid.UUID(pid))
                assert row is not None
                row.updated_at = utc_now() - timedelta(seconds=120)
                session.commit()

            still_blocked_by_cost = client.post(f"/projects/{pid}/voice")
            assert still_blocked_by_cost.status_code == 422
        finally:
            engine.dispose()


def test_audio_endpoint_enforces_64hex_wav_and_blocks_traversal_and_symlinks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Legacy /media/storage/audio is off by default and strictly guarded when enabled in dev."""
    disabled_client, _ = _setup_migrated_app(tmp_path / "disabled")
    with disabled_client:
        assert disabled_client.get(f"/media/storage/audio/{'a' * 64}.wav").status_code == 404

    client, _ = _setup_migrated_app(
        tmp_path, app_env="development", enable_dev_public_media=True
    )
    audio_dir = tmp_path / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)
    valid_name = ("a" * 64) + ".wav"
    (audio_dir / valid_name).write_bytes(_generate_soft_tone_wav(0.6, 300.0))
    outside_file = tmp_path / (("b" * 64) + ".wav")
    outside_file.write_bytes(_generate_soft_tone_wav(0.6, 300.0))

    with client:
        ok = client.get(f"/media/storage/audio/{valid_name}")
        assert ok.status_code == 200
        assert ok.headers["content-type"].startswith("audio/wav")

        missing = client.get(f"/media/storage/audio/{'c' * 64}.wav")
        assert missing.status_code == 404

        for bad_name in (
            "not_a_hash.wav",
            f"{'A' * 64}.wav",
            f"{'a' * 63}.wav",
            f"{'a' * 64}.mp3",
            "..%2fsecret.wav",
            "%2e%2e%2fsecret.wav",
            "..%5csecret.wav",
            f"sub/{valid_name}",
        ):
            bad_resp = client.get(f"/media/storage/audio/{bad_name}")
            assert bad_resp.status_code == 400, (
                f"Expected 400 for {bad_name}, got {bad_resp.status_code}"
            )

        # Symlink escape check (fallback to monkeypatched resolve if OS restricts symlinks)
        symlink_name = ("d" * 64) + ".wav"
        symlink_path = audio_dir / symlink_name
        try:
            symlink_path.symlink_to(outside_file)
        except OSError:
            symlink_path.write_bytes(_generate_soft_tone_wav(0.6, 300.0))
            orig_resolve = Path.resolve

            def _fake_resolve(self: Path, strict: bool = False) -> Path:
                if self.name == symlink_name:
                    return outside_file
                return orig_resolve(self, strict=strict)

            monkeypatch.setattr(Path, "resolve", _fake_resolve)
        sym_resp = client.get(f"/media/storage/audio/{symlink_name}")
        assert sym_resp.status_code == 400


def _assert_voice_scene_invariant(project_data: dict[str, Any]) -> None:
    """Assert scene_json has audio_path/duration_sec only when voice_status is active/voiced."""
    voice_status = project_data["voice_status"]
    scene_json = project_data["scene_json"]
    if voice_status in ("voiced", "voicing", "voice_failed"):
        return
    assert project_data["audio_urls"] == {}
    if scene_json is None:
        return
    for scene in scene_json["scenes"]:
        assert scene.get("duration_sec") is None
        for line in scene["dialogue"]:
            assert line.get("audio_path") is None
            assert line.get("duration_sec") is None


def test_failed_reanalysis_keeps_old_scene_json_and_voice_status(tmp_path: Path) -> None:
    """Failed re-analysis leaves previously voiced scene_json and voice_status untouched."""

    class _FailingLLM:
        provider_name = "failing_llm"

        def generate(
            self, system: str, user: str, max_tokens: int, timeout_sec: float
        ) -> LLMResponse:
            _ = (system, user, max_tokens, timeout_sec)
            raise LLMApiError("failing_llm API returned HTTP 503: upstream error")

    client, _ = _setup_migrated_app(tmp_path, scene_payload=_sample_scene_payload())
    with client:
        _register_owner(client)
        created = client.post(
            "/projects",
            json={
                "title": "Failed Reanalysis Preserves Voiced",
                "script": "Ramu and Sita walk.",
                "selected_characters": ["ramu", "sita"],
                "language": "auto",
            },
        ).json()
        pid = created["id"]

        assert client.post(f"/projects/{pid}/analyze").status_code == 200
        voiced = client.post(f"/projects/{pid}/voice")
        assert voiced.status_code == 200
        voiced_data = voiced.json()
        assert voiced_data["voice_status"] == "voiced"
        old_scene_json = voiced_data["scene_json"]
        old_audio_urls = voiced_data["audio_urls"]
        assert old_audio_urls

        client.app.state.llm_provider = _FailingLLM()  # type: ignore[attr-defined]
        failed_reanalyze = client.post(f"/projects/{pid}/analyze")
        assert failed_reanalyze.status_code == 502

        after_fail = client.get(f"/projects/{pid}").json()
        assert after_fail["status"] == "failed"
        assert after_fail["voice_status"] == "voiced"
        assert after_fail["scene_json"] == old_scene_json
        assert after_fail["audio_urls"] == old_audio_urls
        assert after_fail["error_message"] is not None
        _assert_voice_scene_invariant(after_fail)


def test_successful_reanalysis_clears_voice_status_and_audio_fields(tmp_path: Path) -> None:
    """Successful re-analysis atomically updates scene_json and clears voice_status/audio."""
    client, _ = _setup_migrated_app(tmp_path, scene_payload=_sample_scene_payload())
    with client:
        _register_owner(client)
        created = client.post(
            "/projects",
            json={
                "title": "Successful Reanalysis Clears Voiced",
                "script": "Ramu and Sita walk.",
                "selected_characters": ["ramu", "sita"],
                "language": "auto",
            },
        ).json()
        pid = created["id"]

        assert client.post(f"/projects/{pid}/analyze").status_code == 200
        assert client.post(f"/projects/{pid}/voice").json()["voice_status"] == "voiced"

        new_payload = _sample_scene_payload(
            ramu_text="नया संवाद!",
            narrator_text="New narrator line.",
            sita_text="बिल्कुल सही!",
        )
        # Even if an untrusted LLM hallucinated audio_path/duration_sec, analyzer strips them.
        new_payload["scenes"][0]["dialogue"][0]["audio_path"] = "audio/" + ("f" * 64) + ".wav"
        new_payload["scenes"][0]["dialogue"][0]["duration_sec"] = 9.99
        client.app.state.llm_provider = _FakeLLMForVoice(new_payload)  # type: ignore[attr-defined]

        reanalyzed = client.post(f"/projects/{pid}/analyze")
        assert reanalyzed.status_code == 200
        rdata = reanalyzed.json()
        assert rdata["status"] == "analyzed"
        assert rdata["voice_status"] is None
        assert rdata["audio_urls"] == {}
        assert rdata["scene_json"]["scenes"][0]["dialogue"][0]["text"] == "नया संवाद!"
        _assert_voice_scene_invariant(rdata)


def test_scene_voice_status_invariant_across_lifecycle(tmp_path: Path) -> None:
    """Invariant holds across draft, analyzed, voice_failed, voiced, failed & clean re-analyze."""

    class _FailOnceTTSProvider:
        provider_name = "fake"
        model_name = "fail-once-v1"
        output_format = "wav_44100_mono_pcm"

        def __init__(self, storage_dir: Path) -> None:
            self._inner = FakeTTSProvider(storage_dir=storage_dir)
            self.fail_on_call: int | None = 2
            self.calls = 0

        def synthesize(self, text: str, voice: str, language: TTSLanguage) -> TTSResult:
            self.calls += 1
            if self.fail_on_call is not None and self.calls == self.fail_on_call:
                raise TTSApiError("simulated line 2 outage")
            return self._inner.synthesize(text, voice, language)

    class _FailOnceLLM:
        provider_name = "fail_once_llm"

        def generate(
            self, system: str, user: str, max_tokens: int, timeout_sec: float
        ) -> LLMResponse:
            _ = (system, user, max_tokens, timeout_sec)
            raise LLMApiError("simulated LLM outage")

    tts = _FailOnceTTSProvider(tmp_path)
    client, _ = _setup_migrated_app(
        tmp_path, scene_payload=_sample_scene_payload(), tts_override=tts
    )
    with client:
        _register_owner(client)
        draft = client.post(
            "/projects",
            json={
                "title": "Invariant Lifecycle",
                "script": "Ramu meets Sita.",
                "selected_characters": ["ramu", "sita"],
            },
        ).json()
        pid = draft["id"]
        _assert_voice_scene_invariant(draft)

        analyzed = client.post(f"/projects/{pid}/analyze").json()
        assert analyzed["voice_status"] is None
        _assert_voice_scene_invariant(analyzed)

        # Partial failure -> voice_status='voice_failed' (audio allowed)
        assert client.post(f"/projects/{pid}/voice").status_code == 502
        partial = client.get(f"/projects/{pid}").json()
        assert partial["voice_status"] == "voice_failed"
        _assert_voice_scene_invariant(partial)

        # Resume voicing -> voiced
        tts.fail_on_call = None
        voiced = client.post(f"/projects/{pid}/voice").json()
        assert voiced["voice_status"] == "voiced"
        _assert_voice_scene_invariant(voiced)

        # Failed re-analysis preserves voice_status='voiced' & old scene_json;
        # voicing is blocked while status='failed'
        good_llm = client.app.state.llm_provider  # type: ignore[attr-defined]
        client.app.state.llm_provider = _FailOnceLLM()  # type: ignore[attr-defined]
        assert client.post(f"/projects/{pid}/analyze").status_code == 502
        after_failed_reanalyze = client.get(f"/projects/{pid}").json()
        assert after_failed_reanalyze["status"] == "failed"
        assert after_failed_reanalyze["voice_status"] == "voiced"
        assert after_failed_reanalyze["scene_json"] == voiced["scene_json"]
        _assert_voice_scene_invariant(after_failed_reanalyze)
        assert client.post(f"/projects/{pid}/voice").status_code == 422

        # Successful re-analysis -> voice_status=None and audio fields cleared
        client.app.state.llm_provider = good_llm  # type: ignore[attr-defined]
        reanalyzed = client.post(f"/projects/{pid}/analyze").json()
        assert reanalyzed["status"] == "analyzed"
        assert reanalyzed["voice_status"] is None
        _assert_voice_scene_invariant(reanalyzed)


def test_missing_live_voice_fails_before_any_synthesis_and_fake_needs_no_voice(
    tmp_path: Path,
) -> None:
    """Missing live voice fails before line 1; fake works even with voices={}."""
    custom_assets = tmp_path / "assets"
    shutil.copytree(REPO_ROOT / "assets", custom_assets)
    sita_manifest_path = custom_assets / "characters" / "sita" / "manifest.json"
    sita_data = json.loads(sita_manifest_path.read_text(encoding="utf-8"))
    sita_data["voices"] = {}
    sita_manifest_path.write_text(json.dumps(sita_data), encoding="utf-8")

    library = AssetLibrary.load(custom_assets)
    scene_payload = _sample_scene_payload()

    # Fake mode succeeds even when sita has voices={}
    fake_settings = Settings(
        app_env="test",
        database_url=f"sqlite:///{(tmp_path / 'fake_empty.db').as_posix()}",
        storage_dir=tmp_path / "fake_storage",
        assets_dir=custom_assets,
        tts_provider="fake",
        _env_file=None,
    )
    fake_tts = FakeTTSProvider(storage_dir=fake_settings.storage_dir)
    voiced = voice_project_scenes(
        scene_json=scene_payload,
        project_language="auto",
        library=library,
        settings=fake_settings,
        provider=fake_tts,
    )
    assert voiced.synthesized_count == 3

    # Live provider fails on sita BEFORE synthesizing line 1 (ramu) or line 2 (narrator)
    el_settings = Settings(
        app_env="test",
        database_url=f"sqlite:///{(tmp_path / 'el_missing.db').as_posix()}",
        storage_dir=tmp_path / "el_storage",
        assets_dir=custom_assets,
        tts_provider="elevenlabs",
        elevenlabs_api_key="sk_test_fake_key_1234567890123456",
        _env_file=None,
    )
    tracking_tts = FakeTTSProvider(storage_dir=el_settings.storage_dir)
    with pytest.raises(VoicingPreconditionError) as exc_info:
        voice_project_scenes(
            scene_json=scene_payload,
            project_language="auto",
            library=library,
            settings=el_settings,
            provider=tracking_tts,
        )
    assert "sita" in str(exc_info.value)
    assert "elevenlabs" in str(exc_info.value)
    assert tracking_tts.synthesis_calls == 0
