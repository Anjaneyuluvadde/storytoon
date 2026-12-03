import json
import logging
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Literal

import anthropic
import httpx2
import pytest
from alembic.config import Config
from fastapi.testclient import TestClient
from google.genai import errors as genai_errors
from google.genai import types as genai_types

from alembic import command
from app.config import REPO_ROOT, Settings
from app.main import create_app
from app.services import analyzer as analyzer_service
from app.services.analyzer import AnalyzerOutputError, analyze_script
from app.services.asset_library import AssetLibrary
from app.services.llm import (
    AnthropicProvider,
    GeminiProvider,
    LLMApiError,
    LLMConfigError,
    LLMOutputError,
    create_llm_provider,
)


class _MockAnthropicMessages:
    def __init__(self, outcomes: Any) -> None:
        self._outcomes = list(outcomes) if isinstance(outcomes, list) else [outcomes]
        self.calls: list[dict[str, Any]] = []

    def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        item = self._outcomes.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class _MockAnthropicClient:
    def __init__(self, outcomes: Any) -> None:
        self.messages = _MockAnthropicMessages(outcomes)


class _MockGeminiModels:
    def __init__(self, outcomes: Any) -> None:
        self._outcomes = list(outcomes) if isinstance(outcomes, list) else [outcomes]
        self.calls: list[dict[str, Any]] = []

    def generate_content(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        item = self._outcomes.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class _MockGeminiClient:
    def __init__(self, outcomes: Any) -> None:
        self.models = _MockGeminiModels(outcomes)


def _migrated_client_with_provider(
    tmp_path: Path,
    *,
    llm_provider_name: Literal["anthropic", "gemini"],
    gemini_api_key: str | None = None,
    anthropic_api_key: str | None = None,
    provider: Any,
) -> TestClient:
    db_url = f"sqlite:///{(tmp_path / 'provider_e2e.db').as_posix()}"
    backend_dir = Path(__file__).resolve().parents[1]
    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    cfg.set_main_option("storytoon.storage_dir", str(tmp_path))
    command.upgrade(cfg, "head")

    settings = Settings(
        app_env="test",
        database_url=db_url,
        storage_dir=tmp_path,
        assets_dir=REPO_ROOT / "assets",
        llm_provider=llm_provider_name,
        gemini_api_key=gemini_api_key,
        anthropic_api_key=anthropic_api_key,
        _env_file=None,
    )
    app = create_app(settings)
    app.state.llm_provider = provider
    return TestClient(app, headers={"X-Requested-With": "StoryToon"})


def test_factory_selects_configured_provider_and_requires_key(tmp_path: Path) -> None:
    """create_llm_provider selects GeminiProvider or AnthropicProvider from Settings."""
    gemini_settings = Settings(
        app_env="test",
        database_url=f"sqlite:///{(tmp_path / 'g.db').as_posix()}",
        llm_provider="gemini",
        llm_model="gemini-3.8-flash",
        gemini_api_key="AIzaSyFakeFactoryKey1234567890",
        _env_file=None,
    )
    gemini_provider = create_llm_provider(gemini_settings)
    assert isinstance(gemini_provider, GeminiProvider)
    assert gemini_provider.provider_name == "gemini"
    cfg = gemini_provider.build_config(system="sys", max_tokens=16000)
    assert cfg.thinking_config is not None
    assert cfg.thinking_config.thinking_level == genai_types.ThinkingLevel.LOW

    anthropic_settings = Settings(
        app_env="test",
        database_url=f"sqlite:///{(tmp_path / 'a.db').as_posix()}",
        llm_provider="anthropic",
        llm_model="claude-sonnet-5-5",
        anthropic_api_key="sk-ant-factory-key-12345",
        _env_file=None,
    )
    anthropic_provider = create_llm_provider(anthropic_settings)
    assert isinstance(anthropic_provider, AnthropicProvider)
    assert anthropic_provider.provider_name == "anthropic"

    missing_gemini = Settings(
        app_env="test",
        database_url=f"sqlite:///{(tmp_path / 'mg.db').as_posix()}",
        llm_provider="gemini",
        gemini_api_key=None,
        _env_file=None,
    )
    with pytest.raises(LLMConfigError, match="GEMINI_API_KEY"):
        create_llm_provider(missing_gemini)

    missing_anthropic = Settings(
        app_env="test",
        database_url=f"sqlite:///{(tmp_path / 'ma.db').as_posix()}",
        llm_provider="anthropic",
        anthropic_api_key=None,
        _env_file=None,
    )
    with pytest.raises(LLMConfigError, match="ANTHROPIC_API_KEY"):
        create_llm_provider(missing_anthropic)


def test_anthropic_provider_returns_text_and_token_counts() -> None:
    """AnthropicProvider returns normalized text, input_tokens, and output_tokens."""
    mock_response = SimpleNamespace(
        content=[SimpleNamespace(type="text", text='{"title":"Test","scenes":[]}')],
        usage=SimpleNamespace(input_tokens=123, output_tokens=45),
    )
    mock_client = _MockAnthropicClient(mock_response)
    provider = AnthropicProvider(
        api_key="sk-ant-valid-mock-12345",
        model="claude-sonnet-5-5",
        client=mock_client,
    )

    result = provider.generate(
        system="sys prompt",
        user="user prompt",
        max_tokens=2048,
        timeout_sec=30.0,
    )
    assert result.text == '{"title":"Test","scenes":[]}'
    assert result.input_tokens == 123
    assert result.output_tokens == 45
    assert mock_client.messages.calls[0] == {
        "model": "claude-sonnet-5-5",
        "max_tokens": 2048,
        "system": "sys prompt",
        "messages": [{"role": "user", "content": "user prompt"}],
    }


def test_gemini_provider_returns_text_tokens_and_json_config() -> None:
    """GeminiProvider sets JSON response_mime_type, thinking_level, and token counts."""
    mock_response = SimpleNamespace(
        text='{"title":"Test","scenes":[]}',
        candidates=[
            SimpleNamespace(
                finish_reason=genai_types.FinishReason.STOP,
                content=SimpleNamespace(
                    parts=[SimpleNamespace(text='{"title":"Test","scenes":[]}', thought=False)]
                ),
            )
        ],
        usage_metadata=SimpleNamespace(
            prompt_token_count=210,
            candidates_token_count=75,
            thoughts_token_count=12,
        ),
    )
    mock_client = _MockGeminiClient(mock_response)
    provider = GeminiProvider(
        api_key="AIzaSyFakeValidMockKey1234567890",
        model="gemini-3.8-flash",
        thinking_level="low",
        client=mock_client,
    )

    result = provider.generate(
        system="sys prompt",
        user="user prompt",
        max_tokens=16000,
        timeout_sec=60.0,
    )
    assert result.text == '{"title":"Test","scenes":[]}'
    assert result.input_tokens == 210
    assert result.output_tokens == 75
    assert result.thinking_tokens == 12
    assert result.finish_reason == "STOP"

    sent = mock_client.models.calls[0]
    assert sent["model"] == "gemini-3.8-flash"
    assert sent["contents"] == "user prompt"
    assert sent["config"].system_instruction == "sys prompt"
    assert sent["config"].max_output_tokens == 16000
    assert sent["config"].response_mime_type == "application/json"
    assert sent["config"].thinking_config is not None
    assert sent["config"].thinking_config.thinking_level == genai_types.ThinkingLevel.LOW


def test_anthropic_400_includes_provider_truncated_body_and_never_leaks_headers(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Anthropic 400 error exposes provider name and <=300-char body without headers/key."""
    fake_api_key = "sk-ant-secret-400-leak-check-12345"  # noqa: S105
    long_msg = "model parameter invalid: " + ("Z" * 350)
    req = httpx2.Request(
        "POST",
        "https://api.anthropic.com/v1/messages",
        headers={"x-api-key": fake_api_key},
    )
    http_resp = httpx2.Response(400, request=req)
    bad_req = anthropic.BadRequestError(
        message="Error code: 400",
        response=http_resp,
        body={
            "type": "error",
            "error": {"type": "invalid_request_error", "message": long_msg},
        },
    )
    provider = AnthropicProvider(
        api_key=fake_api_key,
        model="claude-sonnet-5-5",
        client=_MockAnthropicClient(bad_req),
    )

    with caplog.at_level(logging.WARNING, logger="storytoon.llm.anthropic"):
        with pytest.raises(LLMApiError) as exc_info:
            provider.generate(system="sys", user="usr", max_tokens=20, timeout_sec=10.0)

    err_msg = str(exc_info.value)
    assert "anthropic" in err_msg.lower()
    assert "400" in err_msg
    assert "invalid_request_error" in err_msg
    detail_part = err_msg.split("HTTP 400: ", 1)[1]
    assert len(detail_part) <= 300
    assert detail_part.endswith("...")
    assert "provider=anthropic" in caplog.text
    assert "invalid_request_error" in caplog.text
    assert "x-api-key" not in (err_msg + caplog.text).lower()
    assert fake_api_key not in (err_msg + caplog.text)


def test_anthropic_400_redacts_echoed_key_end_to_end(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Anthropic 400 echoing the key is redacted in logs, HTTP response, and project DB."""
    fake_api_key = "sk-ant-echoed-in-400-body-98765"  # noqa: S105
    req = httpx2.Request(
        "POST",
        "https://api.anthropic.com/v1/messages",
        headers={"x-api-key": fake_api_key},
    )
    http_resp = httpx2.Response(400, request=req)
    bad_req = anthropic.BadRequestError(
        message="Error code: 400",
        response=http_resp,
        body={
            "type": "error",
            "error": {
                "type": "invalid_request_error",
                "message": f"Rejected key {fake_api_key} in request",
            },
        },
    )
    provider = AnthropicProvider(
        api_key=fake_api_key,
        model="claude-sonnet-5-5",
        client=_MockAnthropicClient(bad_req),
    )
    client = _migrated_client_with_provider(
        tmp_path,
        llm_provider_name="anthropic",
        anthropic_api_key=fake_api_key,
        provider=provider,
    )

    with client:
        with caplog.at_level(logging.WARNING, logger="storytoon.llm.anthropic"):
            reg = client.post(
                "/auth/register",
                json={"email": "anthropic@example.com", "password": "strong-password-123"},
            )
            assert reg.status_code == 201
            created = client.post(
                "/projects",
                json={
                    "title": "Anthropic 400 Redact",
                    "script": "Ramu walks.",
                    "selected_characters": ["ramu"],
                },
            ).json()
            resp = client.post(f"/projects/{created['id']}/analyze")
            assert resp.status_code == 502
            fetched = client.get(f"/projects/{created['id']}").json()
            assert fetched["status"] == "failed"

            combined = resp.text + (fetched["error_message"] or "") + caplog.text
            assert "anthropic" in combined.lower()
            assert "invalid_request_error" in combined
            assert "[REDACTED]" in combined
            assert "x-api-key" not in combined.lower()
            assert fake_api_key not in combined


def test_gemini_400_includes_provider_truncated_body_and_never_leaks_headers(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Gemini 400 error exposes provider name and <=300-char body without headers/key."""
    fake_api_key = "AIzaSyFakeGemini400LeakCheck123456789"  # noqa: S105
    long_msg = "API key or model argument invalid: " + ("Q" * 350)
    req = httpx2.Request(
        "POST",
        "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.8-flash:generateContent",
        headers={"x-goog-api-key": fake_api_key},
    )
    http_resp = httpx2.Response(400, request=req)
    bad_req = genai_errors.ClientError(
        400,
        {
            "error": {
                "code": 400,
                "message": long_msg,
                "status": "INVALID_ARGUMENT",
            }
        },
        http_resp,
    )
    provider = GeminiProvider(
        api_key=fake_api_key,
        model="gemini-3.8-flash",
        client=_MockGeminiClient(bad_req),
    )

    with caplog.at_level(logging.WARNING, logger="storytoon.llm.gemini"):
        with pytest.raises(LLMApiError) as exc_info:
            provider.generate(system="sys", user="usr", max_tokens=20, timeout_sec=10.0)

    err_msg = str(exc_info.value)
    assert "gemini" in err_msg.lower()
    assert "400" in err_msg
    assert "INVALID_ARGUMENT" in err_msg
    detail_part = err_msg.split("HTTP 400: ", 1)[1]
    assert len(detail_part) <= 300
    assert detail_part.endswith("...")
    assert "provider=gemini" in caplog.text
    assert "INVALID_ARGUMENT" in caplog.text
    assert "x-goog-api-key" not in (err_msg + caplog.text).lower()
    assert fake_api_key not in (err_msg + caplog.text)


def test_gemini_400_redacts_echoed_key_end_to_end(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Gemini 400 echoing the key is redacted in logs, HTTP response, and project DB."""
    fake_api_key = "AIzaSyEchoedInGemini400Body9876543210"  # noqa: S105
    req = httpx2.Request(
        "POST",
        "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.8-flash:generateContent",
        headers={"x-goog-api-key": fake_api_key},
    )
    http_resp = httpx2.Response(400, request=req)
    bad_req = genai_errors.ClientError(
        400,
        {
            "error": {
                "code": 400,
                "message": f"API key not valid: {fake_api_key}",
                "status": "INVALID_ARGUMENT",
            }
        },
        http_resp,
    )
    provider = GeminiProvider(
        api_key=fake_api_key,
        model="gemini-3.8-flash",
        client=_MockGeminiClient(bad_req),
    )
    client = _migrated_client_with_provider(
        tmp_path,
        llm_provider_name="gemini",
        gemini_api_key=fake_api_key,
        provider=provider,
    )

    with client:
        with caplog.at_level(logging.WARNING, logger="storytoon.llm.gemini"):
            reg = client.post(
                "/auth/register",
                json={"email": "gemini@example.com", "password": "strong-password-123"},
            )
            assert reg.status_code == 201
            created = client.post(
                "/projects",
                json={
                    "title": "Gemini 400 Redact",
                    "script": "Ramu walks.",
                    "selected_characters": ["ramu"],
                },
            ).json()
            resp = client.post(f"/projects/{created['id']}/analyze")
            assert resp.status_code == 502
            fetched = client.get(f"/projects/{created['id']}").json()
            assert fetched["status"] == "failed"

            combined = resp.text + (fetched["error_message"] or "") + caplog.text
            assert "gemini" in combined.lower()
            assert "INVALID_ARGUMENT" in combined
            assert "[REDACTED]" in combined
            assert "x-goog-api-key" not in combined.lower()
            assert fake_api_key not in combined


def test_providers_report_timeouts_with_provider_name() -> None:
    """Timeouts include the provider name for both AnthropicProvider and GeminiProvider."""
    sleeps: list[float] = []
    req_a = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    anthropic_provider = AnthropicProvider(
        api_key="sk-ant-timeout-test",
        model="claude-sonnet-5-5",
        max_attempts=2,
        client=_MockAnthropicClient(
            [
                anthropic.APITimeoutError(request=req_a),
                anthropic.APITimeoutError(request=req_a),
            ]
        ),
        sleep_fn=sleeps.append,
        jitter_fn=lambda: 0.1,
    )
    with pytest.raises(LLMApiError, match="anthropic.*timed out"):
        anthropic_provider.generate(system="s", user="u", max_tokens=20, timeout_sec=5.0)
    assert len(sleeps) == 1

    gemini_sleeps: list[float] = []
    gemini_provider = GeminiProvider(
        api_key="AIzaSyFakeTimeoutTestKey1234567890",
        model="gemini-3.8-flash",
        max_attempts=2,
        client=_MockGeminiClient(
            [
                httpx2.ReadTimeout("timed out"),
                httpx2.ReadTimeout("timed out"),
            ]
        ),
        sleep_fn=gemini_sleeps.append,
        jitter_fn=lambda: 0.1,
    )
    with pytest.raises(LLMApiError, match="gemini.*timed out"):
        gemini_provider.generate(system="s", user="u", max_tokens=20, timeout_sec=5.0)
    assert len(gemini_sleeps) == 1


def test_truncation_raises_clear_error_and_never_calls_json_parser(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """MAX_TOKENS / max_tokens raises naming provider, limit, and LLM_MAX_OUTPUT_TOKENS."""
    parser_called = False

    def _forbid_parse(_raw: object) -> Any:
        nonlocal parser_called
        parser_called = True
        raise AssertionError("parse_scene_document must not be called on truncated output")

    monkeypatch.setattr(analyzer_service, "parse_scene_document", _forbid_parse)
    lib = AssetLibrary.load(REPO_ROOT / "assets")
    settings = Settings(
        app_env="test",
        database_url=f"sqlite:///{(tmp_path / 'trunc.db').as_posix()}",
        storage_dir=tmp_path,
        llm_max_output_tokens=16000,
        _env_file=None,
    )

    # Case 1: Gemini MAX_TOKENS
    gemini_truncated = SimpleNamespace(
        text='{"title": "Truncated',
        candidates=[
            SimpleNamespace(
                finish_reason=genai_types.FinishReason.MAX_TOKENS,
                content=SimpleNamespace(
                    parts=[SimpleNamespace(text='{"title": "Truncated', thought=False)]
                ),
            )
        ],
        usage_metadata=SimpleNamespace(
            prompt_token_count=100, candidates_token_count=16000, thoughts_token_count=0
        ),
    )
    gemini_provider = GeminiProvider(
        api_key="AIzaSyFakeTruncTestKey1234567890",
        model="gemini-3.8-flash",
        client=_MockGeminiClient([gemini_truncated, gemini_truncated]),
    )
    with pytest.raises(LLMOutputError) as g_exc:
        gemini_provider.generate(system="s", user="u", max_tokens=16000, timeout_sec=30.0)
    assert "gemini" in str(g_exc.value).lower()
    assert "16000" in str(g_exc.value)
    assert "LLM_MAX_OUTPUT_TOKENS" in str(g_exc.value)

    with pytest.raises(AnalyzerOutputError) as g_ana_exc:
        analyze_script(
            script="Ramu walks.",
            selected_characters=["ramu"],
            language="en",
            library=lib,
            settings=settings,
            provider=gemini_provider,
        )
    assert "gemini" in str(g_ana_exc.value).lower()
    assert "16000" in str(g_ana_exc.value)
    assert "LLM_MAX_OUTPUT_TOKENS" in str(g_ana_exc.value)
    assert parser_called is False

    # Case 2: Anthropic max_tokens
    anthropic_truncated = SimpleNamespace(
        stop_reason="max_tokens",
        content=[SimpleNamespace(type="text", text='{"title": "Truncated')],
        usage=SimpleNamespace(input_tokens=100, output_tokens=16000),
    )
    anthropic_provider = AnthropicProvider(
        api_key="sk-ant-trunc-test-12345",
        model="claude-sonnet-5-5",
        client=_MockAnthropicClient([anthropic_truncated, anthropic_truncated]),
    )
    with pytest.raises(LLMOutputError) as a_exc:
        anthropic_provider.generate(system="s", user="u", max_tokens=16000, timeout_sec=30.0)
    assert "anthropic" in str(a_exc.value).lower()
    assert "16000" in str(a_exc.value)
    assert "LLM_MAX_OUTPUT_TOKENS" in str(a_exc.value)

    with pytest.raises(AnalyzerOutputError) as a_ana_exc:
        analyze_script(
            script="Ramu walks.",
            selected_characters=["ramu"],
            language="en",
            library=lib,
            settings=settings,
            provider=anthropic_provider,
        )
    assert "anthropic" in str(a_ana_exc.value).lower()
    assert "16000" in str(a_ana_exc.value)
    assert "LLM_MAX_OUTPUT_TOKENS" in str(a_ana_exc.value)
    assert parser_called is False


def test_empty_and_thinking_only_responses_raise_clear_errors() -> None:
    """Empty responses and thinking-only responses without text raise clear LLMOutputError."""
    # Gemini empty
    gemini_empty = SimpleNamespace(
        text=None,
        candidates=[SimpleNamespace(finish_reason=genai_types.FinishReason.STOP, content=None)],
        usage_metadata=SimpleNamespace(
            prompt_token_count=10, candidates_token_count=0, thoughts_token_count=0
        ),
    )
    g_empty_provider = GeminiProvider(
        api_key="AIzaSyFakeEmptyTestKey1234567890",
        model="gemini-3.8-flash",
        client=_MockGeminiClient(gemini_empty),
    )
    with pytest.raises(LLMOutputError, match="gemini.*empty"):
        g_empty_provider.generate(system="s", user="u", max_tokens=256, timeout_sec=10.0)

    # Gemini thinking-only (no visible text)
    gemini_thinking_only = SimpleNamespace(
        text=None,
        candidates=[
            SimpleNamespace(
                finish_reason=genai_types.FinishReason.STOP,
                content=SimpleNamespace(
                    parts=[SimpleNamespace(text="internal reasoning", thought=True)]
                ),
            )
        ],
        usage_metadata=SimpleNamespace(
            prompt_token_count=10, candidates_token_count=0, thoughts_token_count=42
        ),
    )
    g_think_provider = GeminiProvider(
        api_key="AIzaSyFakeThinkTestKey1234567890",
        model="gemini-3.8-flash",
        client=_MockGeminiClient(gemini_thinking_only),
    )
    with pytest.raises(LLMOutputError, match="gemini.*thinking.*no text"):
        g_think_provider.generate(system="s", user="u", max_tokens=256, timeout_sec=10.0)

    # Anthropic empty
    anthropic_empty = SimpleNamespace(
        stop_reason="end_turn",
        content=[],
        usage=SimpleNamespace(input_tokens=10, output_tokens=0),
    )
    a_empty_provider = AnthropicProvider(
        api_key="sk-ant-empty-test-12345",
        model="claude-sonnet-5-5",
        client=_MockAnthropicClient(anthropic_empty),
    )
    with pytest.raises(LLMOutputError, match="anthropic.*empty"):
        a_empty_provider.generate(system="s", user="u", max_tokens=256, timeout_sec=10.0)

    # Anthropic thinking-only (no text)
    anthropic_thinking_only = SimpleNamespace(
        stop_reason="end_turn",
        content=[SimpleNamespace(type="thinking", thinking="internal reasoning")],
        usage=SimpleNamespace(input_tokens=10, output_tokens=15),
    )
    a_think_provider = AnthropicProvider(
        api_key="sk-ant-think-test-12345",
        model="claude-sonnet-5-5",
        client=_MockAnthropicClient(anthropic_thinking_only),
    )
    with pytest.raises(LLMOutputError, match="anthropic.*thinking.*no text"):
        a_think_provider.generate(system="s", user="u", max_tokens=256, timeout_sec=10.0)


def _gemini_error(
    status_code: int,
    *,
    api_key: str,
    status_name: str,
    message: str,
    headers: dict[str, str] | None = None,
) -> genai_errors.APIError:
    req = httpx2.Request(
        "POST",
        "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.8-flash:generateContent",
        headers={"x-goog-api-key": api_key},
    )
    resp = httpx2.Response(status_code, request=req, headers=headers or {})
    body = {"error": {"code": status_code, "message": message, "status": status_name}}
    if 400 <= status_code < 500:
        return genai_errors.ClientError(status_code, body, resp)
    return genai_errors.ServerError(status_code, body, resp)


def _anthropic_status_error(
    status_code: int,
    *,
    api_key: str,
    err_type: str,
    message: str,
    headers: dict[str, str] | None = None,
) -> anthropic.APIStatusError:
    req = httpx2.Request(
        "POST",
        "https://api.anthropic.com/v1/messages",
        headers={"x-api-key": api_key},
    )
    resp = httpx2.Response(status_code, request=req, headers=headers or {})
    body = {"type": "error", "error": {"type": err_type, "message": message}}
    if status_code == 429:
        return anthropic.RateLimitError(
            message=f"Error code: {status_code}", response=resp, body=body
        )
    if status_code == 400:
        return anthropic.BadRequestError(
            message=f"Error code: {status_code}", response=resp, body=body
        )
    return anthropic.APIStatusError(
        message=f"Error code: {status_code}", response=resp, body=body
    )


def test_transient_503_retries_then_succeeds_without_leaking_keys(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """503 then success retries with ~2s sleep, returns attempts=2, and logs no key."""
    gemini_key = "AIzaSyFakeTransient503SecretKey12345"  # noqa: S105
    sleeps: list[float] = []
    err_503 = _gemini_error(
        503,
        api_key=gemini_key,
        status_name="UNAVAILABLE",
        message=f"High demand for key {gemini_key}",
    )
    ok_resp = SimpleNamespace(
        text="OK",
        candidates=[
            SimpleNamespace(
                finish_reason=genai_types.FinishReason.STOP,
                content=SimpleNamespace(parts=[SimpleNamespace(text="OK", thought=False)]),
            )
        ],
        usage_metadata=SimpleNamespace(
            prompt_token_count=7, candidates_token_count=1, thoughts_token_count=2
        ),
    )
    mock_client = _MockGeminiClient([err_503, ok_resp])
    provider = GeminiProvider(
        api_key=gemini_key,
        model="gemini-3.8-flash",
        response_mime_type=None,
        thinking_level="low",
        max_attempts=3,
        client=mock_client,
        sleep_fn=sleeps.append,
        jitter_fn=lambda: 0.25,
    )

    with caplog.at_level(logging.WARNING, logger="storytoon.llm.gemini"):
        res = provider.generate(
            system="",
            user="Reply with the single word OK",
            max_tokens=256,
            timeout_sec=30.0,
        )

    assert res.text == "OK"
    assert res.attempts == 2
    assert len(mock_client.models.calls) == 2
    assert sleeps == [2.25]
    assert "provider=gemini" in caplog.text
    assert "status=503" in caplog.text
    assert "2.25s" in caplog.text
    assert gemini_key not in caplog.text
    assert "x-goog-api-key" not in caplog.text.lower()


def test_429_respects_retry_after_and_caps_at_30s(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """429 uses Retry-After header when present and caps wait at 30 seconds."""
    gemini_key = "AIzaSyFakeRateLimitKey1234567890"  # noqa: S105
    g_sleeps: list[float] = []
    g_429_short = _gemini_error(
        429,
        api_key=gemini_key,
        status_name="RESOURCE_EXHAUSTED",
        message="Slow down",
        headers={"Retry-After": "7"},
    )
    g_429_long = _gemini_error(
        429,
        api_key=gemini_key,
        status_name="RESOURCE_EXHAUSTED",
        message="Still busy",
        headers={"Retry-After": "120"},
    )
    g_ok = SimpleNamespace(
        text="OK",
        candidates=[
            SimpleNamespace(
                finish_reason=genai_types.FinishReason.STOP,
                content=SimpleNamespace(parts=[SimpleNamespace(text="OK", thought=False)]),
            )
        ],
        usage_metadata=SimpleNamespace(
            prompt_token_count=5, candidates_token_count=1, thoughts_token_count=0
        ),
    )
    g_provider = GeminiProvider(
        api_key=gemini_key,
        model="gemini-3.8-flash",
        response_mime_type=None,
        max_attempts=3,
        client=_MockGeminiClient([g_429_short, g_429_long, g_ok]),
        sleep_fn=g_sleeps.append,
    )
    with caplog.at_level(logging.WARNING, logger="storytoon.llm.gemini"):
        res = g_provider.generate(system="", user="OK", max_tokens=256, timeout_sec=30.0)
    assert res.attempts == 3
    assert g_sleeps == [7.0, 30.0]
    assert "status=429" in caplog.text
    assert "7.00s" in caplog.text
    assert "30.00s" in caplog.text
    assert gemini_key not in caplog.text

    a_sleeps: list[float] = []
    a_key = "sk-ant-retry-after-test-12345"  # noqa: S105
    a_429 = _anthropic_status_error(
        429,
        api_key=a_key,
        err_type="rate_limit_error",
        message="Rate limit",
        headers={"Retry-After": "45"},
    )
    a_ok = SimpleNamespace(
        stop_reason="end_turn",
        content=[SimpleNamespace(type="text", text="OK")],
        usage=SimpleNamespace(input_tokens=5, output_tokens=1),
    )
    a_provider = AnthropicProvider(
        api_key=a_key,
        model="claude-sonnet-5-5",
        max_attempts=3,
        client=_MockAnthropicClient([a_429, a_ok]),
        sleep_fn=a_sleeps.append,
    )
    a_res = a_provider.generate(system="", user="OK", max_tokens=256, timeout_sec=30.0)
    assert a_res.attempts == 2
    assert a_sleeps == [30.0]


def test_persistent_503_stops_after_3_attempts_and_raises_redacted_error(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Persistent 503 retries twice (~2s, ~5s), stops at 3 attempts, and raises redacted error."""
    gemini_key = "AIzaSyFakePersistent503Key123456789"  # noqa: S105
    sleeps: list[float] = []
    errors = [
        _gemini_error(
            503,
            api_key=gemini_key,
            status_name="UNAVAILABLE",
            message=f"Overloaded for {gemini_key}",
        )
        for _ in range(3)
    ]
    mock_client = _MockGeminiClient(errors)
    provider = GeminiProvider(
        api_key=gemini_key,
        model="gemini-3.8-flash",
        max_attempts=3,
        client=mock_client,
        sleep_fn=sleeps.append,
        jitter_fn=lambda: 0.25,
    )

    with caplog.at_level(logging.WARNING, logger="storytoon.llm.gemini"):
        with pytest.raises(LLMApiError) as exc_info:
            provider.generate(system="s", user="u", max_tokens=256, timeout_sec=30.0)

    assert len(mock_client.models.calls) == 3
    assert sleeps == [2.25, 5.25]
    err_msg = str(exc_info.value)
    assert "gemini" in err_msg.lower()
    assert "503" in err_msg
    assert "UNAVAILABLE" in err_msg
    assert "[REDACTED]" in err_msg
    assert gemini_key not in err_msg
    assert gemini_key not in caplog.text


def test_400_and_truncation_are_never_retried() -> None:
    """HTTP 400 and MAX_TOKENS truncation fail on attempt 1 with zero sleeps."""
    g_sleeps: list[float] = []
    g_400 = _gemini_error(
        400,
        api_key="AIzaSyFake400NoRetryKey12345678",
        status_name="INVALID_ARGUMENT",
        message="Bad param",
    )
    g_client = _MockGeminiClient([g_400])
    g_provider = GeminiProvider(
        api_key="AIzaSyFake400NoRetryKey12345678",
        model="gemini-3.8-flash",
        max_attempts=3,
        client=g_client,
        sleep_fn=g_sleeps.append,
    )
    with pytest.raises(LLMApiError, match="400"):
        g_provider.generate(system="s", user="u", max_tokens=256, timeout_sec=10.0)
    assert len(g_client.models.calls) == 1
    assert g_sleeps == []

    a_sleeps: list[float] = []
    a_400 = _anthropic_status_error(
        400,
        api_key="sk-ant-400-no-retry-12345",
        err_type="invalid_request_error",
        message="Bad param",
    )
    a_client = _MockAnthropicClient([a_400])
    a_provider = AnthropicProvider(
        api_key="sk-ant-400-no-retry-12345",
        model="claude-sonnet-5-5",
        max_attempts=3,
        client=a_client,
        sleep_fn=a_sleeps.append,
    )
    with pytest.raises(LLMApiError, match="400"):
        a_provider.generate(system="s", user="u", max_tokens=256, timeout_sec=10.0)
    assert len(a_client.messages.calls) == 1
    assert a_sleeps == []

    t_sleeps: list[float] = []
    t_resp = SimpleNamespace(
        text='{"cut": true',
        candidates=[
            SimpleNamespace(
                finish_reason=genai_types.FinishReason.MAX_TOKENS,
                content=SimpleNamespace(
                    parts=[SimpleNamespace(text='{"cut": true', thought=False)]
                ),
            )
        ],
        usage_metadata=SimpleNamespace(
            prompt_token_count=10, candidates_token_count=256, thoughts_token_count=0
        ),
    )
    t_client = _MockGeminiClient([t_resp])
    t_provider = GeminiProvider(
        api_key="AIzaSyFakeTruncNoRetry123456789",
        model="gemini-3.8-flash",
        max_attempts=3,
        client=t_client,
        sleep_fn=t_sleeps.append,
    )
    with pytest.raises(LLMOutputError, match="LLM_MAX_OUTPUT_TOKENS"):
        t_provider.generate(system="s", user="u", max_tokens=256, timeout_sec=10.0)
    assert len(t_client.models.calls) == 1
    assert t_sleeps == []


def test_analyzer_requests_end_with_user_turn_and_omit_sampling_params(tmp_path: Path) -> None:
    """Every analyzer request (including retries) ends with a user turn and omits sampling args."""
    lib = AssetLibrary.load(REPO_ROOT / "assets")
    def _scene_json(background: str) -> str:
        return json.dumps(
            {
                "title": "Retry Check",
                "scenes": [
                    {
                        "id": 1,
                        "background": background,
                        "time_of_day": "day",
                        "camera": "static",
                        "music": None,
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
                            {"speaker": "ramu", "text": "Hello!", "emotion": "happy"}
                        ],
                    }
                ],
            }
        )

    bad_json = _scene_json("unknown_moon_bg")
    good_json = _scene_json("village_road_day")

    # 1. GeminiProvider (gemini-3.6-flash, thinking_level="low") through analyze_script
    g_bad_resp = SimpleNamespace(
        text=bad_json,
        candidates=[
            SimpleNamespace(
                finish_reason=genai_types.FinishReason.STOP,
                content=SimpleNamespace(parts=[SimpleNamespace(text=bad_json, thought=False)]),
            )
        ],
        usage_metadata=SimpleNamespace(
            prompt_token_count=100, candidates_token_count=50, thoughts_token_count=5
        ),
    )
    g_good_resp = SimpleNamespace(
        text=good_json,
        candidates=[
            SimpleNamespace(
                finish_reason=genai_types.FinishReason.STOP,
                content=SimpleNamespace(parts=[SimpleNamespace(text=good_json, thought=False)]),
            )
        ],
        usage_metadata=SimpleNamespace(
            prompt_token_count=150, candidates_token_count=50, thoughts_token_count=5
        ),
    )
    g_client = _MockGeminiClient([g_bad_resp, g_good_resp])
    g_settings = Settings(
        app_env="test",
        database_url=f"sqlite:///{(tmp_path / 'g_turn.db').as_posix()}",
        storage_dir=tmp_path,
        llm_provider="gemini",
        llm_model="gemini-3.6-flash",
        llm_thinking_level="low",
        gemini_api_key="AIzaSyFakeTurnCheckKey1234567890",
        _env_file=None,
    )
    g_provider = GeminiProvider(
        api_key="AIzaSyFakeTurnCheckKey1234567890",
        model=g_settings.llm_model,
        thinking_level=g_settings.llm_thinking_level,
        client=g_client,
    )
    g_result = analyze_script(
        script="Ramu greets everyone.",
        selected_characters=["ramu"],
        language="en",
        library=lib,
        settings=g_settings,
        provider=g_provider,
    )
    assert g_result.status == "analyzed"
    assert len(g_client.models.calls) == 2
    assert "unknown_moon_bg" in g_client.models.calls[1]["contents"]
    for call in g_client.models.calls:
        assert isinstance(call["contents"], str)
        cfg = call["config"]
        dumped = cfg.model_dump(exclude_none=True)
        for forbidden in ("temperature", "top_p", "top_k", "candidate_count", "candidateCount"):
            assert forbidden not in dumped
        assert cfg.temperature is None
        assert cfg.top_p is None
        assert cfg.top_k is None
        assert cfg.candidate_count is None
        assert cfg.thinking_config is not None
        assert cfg.thinking_config.thinking_level == genai_types.ThinkingLevel.LOW

    # 2. AnthropicProvider through analyze_script
    a_bad_resp = SimpleNamespace(
        stop_reason="end_turn",
        content=[SimpleNamespace(type="text", text=bad_json)],
        usage=SimpleNamespace(input_tokens=100, output_tokens=50),
    )
    a_good_resp = SimpleNamespace(
        stop_reason="end_turn",
        content=[SimpleNamespace(type="text", text=good_json)],
        usage=SimpleNamespace(input_tokens=150, output_tokens=50),
    )
    a_client = _MockAnthropicClient([a_bad_resp, a_good_resp])
    a_settings = Settings(
        app_env="test",
        database_url=f"sqlite:///{(tmp_path / 'a_turn.db').as_posix()}",
        storage_dir=tmp_path,
        llm_provider="anthropic",
        anthropic_api_key="sk-ant-turn-check-12345",
        _env_file=None,
    )
    a_provider = AnthropicProvider(
        api_key="sk-ant-turn-check-12345",
        model=a_settings.llm_model,
        client=a_client,
    )
    a_result = analyze_script(
        script="Ramu greets everyone.",
        selected_characters=["ramu"],
        language="en",
        library=lib,
        settings=a_settings,
        provider=a_provider,
    )
    assert a_result.status == "analyzed"
    assert len(a_client.messages.calls) == 2
    assert "unknown_moon_bg" in a_client.messages.calls[1]["messages"][-1]["content"]
    for call in a_client.messages.calls:
        assert call["messages"][-1]["role"] == "user"
        assert all(msg["role"] == "user" for msg in call["messages"])
        assert set(call.keys()) == {"model", "max_tokens", "system", "messages"}
