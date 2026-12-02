import io
import subprocess
import sys
from pathlib import Path
from typing import Any

from app.config import Settings
from app.services.llm import LLMApiError, LLMResponse
from scripts.llm_ping import run_ping

BACKEND_DIR = Path(__file__).resolve().parents[1]


class _FakePingProvider:
    provider_name = "gemini"

    def __init__(self, outcome: LLMResponse | Exception) -> None:
        self._outcome = outcome
        self.calls: list[dict[str, Any]] = []

    def generate(
        self,
        system: str,
        user: str,
        max_tokens: int,
        timeout_sec: float,
    ) -> LLMResponse:
        self.calls.append(
            {
                "system": system,
                "user": user,
                "max_tokens": max_tokens,
                "timeout_sec": timeout_sec,
            }
        )
        if isinstance(self._outcome, Exception):
            raise self._outcome
        return self._outcome


def test_llm_ping_mock_succeeds_without_network() -> None:
    """run_ping --mock succeeds deterministically and reports token counts and attempts."""
    buf = io.StringIO()
    exit_code = run_ping(use_mock=True, out=buf)
    output = buf.getvalue()
    assert exit_code == 0
    assert "status=OK" in output
    assert "response_text='OK'" in output
    assert "finish_reason='STOP'" in output
    assert "input_tokens=6" in output
    assert "output_tokens=1" in output
    assert "thinking_tokens=0" in output
    assert "attempts=1" in output


def test_llm_ping_redacts_secrets_on_provider_error() -> None:
    """run_ping prints status=FAILED and scrubs any API key on LLMError."""
    secret = "AIzaSyFakePingSecretKey9876543210"  # noqa: S105
    settings = Settings(
        app_env="test",
        database_url="sqlite:///./storage/dev.db",
        llm_provider="gemini",
        llm_model="gemini-3.6-flash",
        llm_thinking_level="low",
        gemini_api_key=secret,
        _env_file=None,
    )
    fake_provider = _FakePingProvider(
        LLMApiError(f"gemini API returned HTTP 503 for key {secret}")
    )
    buf = io.StringIO()
    exit_code = run_ping(settings=settings, provider=fake_provider, out=buf)
    output = buf.getvalue()

    assert exit_code == 1
    assert "status=FAILED" in output
    assert "503" in output
    assert "[REDACTED]" in output
    assert secret not in output
    assert fake_provider.calls[0]["max_tokens"] == 1024
    assert fake_provider.calls[0]["user"] == "Reply with the single word OK"


def test_llm_ping_cli_mock_runs_cleanly() -> None:
    """Running scripts/llm_ping.py --mock as a CLI exits 0."""
    proc = subprocess.run(  # noqa: S603
        [sys.executable, str(BACKEND_DIR / "scripts" / "llm_ping.py"), "--mock"],
        cwd=BACKEND_DIR,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0
    assert "status=OK" in proc.stdout
    assert "response_text='OK'" in proc.stdout
