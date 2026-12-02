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

from alembic import command
from app.config import REPO_ROOT, Settings
from app.main import create_app
from app.services.llm import (
    AnthropicProvider,
    GeminiProvider,
    LLMApiError,
    LLMConfigError,
    create_llm_provider,
)


class _MockAnthropicMessages:
    def __init__(self, outcome: Any) -> None:
        self._outcome = outcome
        self.calls: list[dict[str, Any]] = []

    def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        if isinstance(self._outcome, Exception):
            raise self._outcome
        return self._outcome


class _MockAnthropicClient:
    def __init__(self, outcome: Any) -> None:
        self.messages = _MockAnthropicMessages(outcome)


class _MockGeminiModels:
    def __init__(self, outcome: Any) -> None:
        self._outcome = outcome
        self.calls: list[dict[str, Any]] = []

    def generate_content(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        if isinstance(self._outcome, Exception):
            raise self._outcome
        return self._outcome


class _MockGeminiClient:
    def __init__(self, outcome: Any) -> None:
        self.models = _MockGeminiModels(outcome)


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
    return TestClient(app)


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
    """GeminiProvider sets JSON response_mime_type and returns text and token counts."""
    mock_response = SimpleNamespace(
        text='{"title":"Test","scenes":[]}',
        usage_metadata=SimpleNamespace(prompt_token_count=210, candidates_token_count=75),
    )
    mock_client = _MockGeminiClient(mock_response)
    provider = GeminiProvider(
        api_key="AIzaSyFakeValidMockKey1234567890",
        model="gemini-3.8-flash",
        client=mock_client,
    )

    result = provider.generate(
        system="sys prompt",
        user="user prompt",
        max_tokens=4096,
        timeout_sec=60.0,
    )
    assert result.text == '{"title":"Test","scenes":[]}'
    assert result.input_tokens == 210
    assert result.output_tokens == 75

    sent = mock_client.models.calls[0]
    assert sent["model"] == "gemini-3.8-flash"
    assert sent["contents"] == "user prompt"
    assert sent["config"].system_instruction == "sys prompt"
    assert sent["config"].max_output_tokens == 4096
    assert sent["config"].response_mime_type == "application/json"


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
    req_a = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    anthropic_provider = AnthropicProvider(
        api_key="sk-ant-timeout-test",
        model="claude-sonnet-5-5",
        client=_MockAnthropicClient(anthropic.APITimeoutError(request=req_a)),
    )
    with pytest.raises(LLMApiError, match="anthropic.*timed out"):
        anthropic_provider.generate(system="s", user="u", max_tokens=20, timeout_sec=5.0)

    gemini_provider = GeminiProvider(
        api_key="AIzaSyFakeTimeoutTestKey1234567890",
        model="gemini-3.8-flash",
        client=_MockGeminiClient(httpx2.ReadTimeout("timed out")),
    )
    with pytest.raises(LLMApiError, match="gemini.*timed out"):
        gemini_provider.generate(system="s", user="u", max_tokens=20, timeout_sec=5.0)
