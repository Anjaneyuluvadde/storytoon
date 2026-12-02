"""Single-shot diagnostic ping for the configured StoryToon LLM provider."""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path
from typing import TextIO

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.config import ConfigurationError, Settings, load_settings  # noqa: E402
from app.services.llm import (  # noqa: E402
    LLMError,
    LLMProvider,
    LLMResponse,
    create_llm_provider,
    redact_secret,
)

DEFAULT_PING_PROMPT = "Reply with the single word OK"
DEFAULT_PING_MAX_TOKENS = 1024


class _MockPingProvider:
    """Deterministic offline provider used when --mock is passed."""

    def __init__(self, provider_name: str = "mock") -> None:
        self.provider_name = provider_name

    def generate(
        self,
        system: str,
        user: str,
        max_tokens: int,
        timeout_sec: float,
    ) -> LLMResponse:
        _ = (system, user, max_tokens, timeout_sec)
        return LLMResponse(
            text="OK",
            input_tokens=6,
            output_tokens=1,
            thinking_tokens=0,
            finish_reason="STOP",
            attempts=1,
        )


def run_ping(
    *,
    use_mock: bool = False,
    max_tokens: int = DEFAULT_PING_MAX_TOKENS,
    prompt: str = DEFAULT_PING_PROMPT,
    thinking_level: str | None = None,
    settings: Settings | None = None,
    provider: LLMProvider | None = None,
    out: TextIO = sys.stdout,
) -> int:
    """Execute one diagnostic LLM call (without JSON mode) and print status & metrics."""
    try:
        if settings is None:
            if use_mock:
                resolved_settings = Settings(
                    app_env="test",
                    database_url="sqlite:///./storage/dev.db",
                    llm_provider="gemini",
                    gemini_api_key="AIzaSyMockPingKey1234567890",
                    _env_file=None,
                )
            else:
                resolved_settings = load_settings()
        else:
            resolved_settings = settings
    except ConfigurationError as exc:
        print("status=FAILED", file=out)
        print(f"error={exc}", file=out)
        return 1

    resolved_thinking = (
        thinking_level if thinking_level is not None else resolved_settings.llm_thinking_level
    )
    thinking_label = resolved_thinking if resolved_settings.llm_provider == "gemini" else "n/a"
    print(
        f"provider={resolved_settings.llm_provider} "
        f"model={resolved_settings.llm_model} "
        f"thinking_level={thinking_label} "
        f"max_output_tokens={max_tokens} "
        "response_mime_type=None "
        f"max_attempts={resolved_settings.llm_transient_max_attempts}",
        file=out,
    )

    try:
        resolved_provider: LLMProvider
        if provider is not None:
            resolved_provider = provider
        elif use_mock:
            resolved_provider = _MockPingProvider(provider_name=resolved_settings.llm_provider)
        else:
            resolved_provider = create_llm_provider(
                resolved_settings,
                response_mime_type=None,
                thinking_level=resolved_thinking,
            )

        res = resolved_provider.generate(
            system="",
            user=prompt,
            max_tokens=max_tokens,
            timeout_sec=resolved_settings.analyzer_timeout_sec,
        )
    except LLMError as exc:
        safe_error = redact_secret(str(exc), resolved_settings.llm_api_key_secrets())
        print("status=FAILED", file=out)
        print(f"error={safe_error}", file=out)
        return 1

    print("status=OK", file=out)
    print(f"response_text={res.text!r}", file=out)
    print(f"finish_reason={res.finish_reason!r}", file=out)
    print(f"input_tokens={res.input_tokens}", file=out)
    print(f"output_tokens={res.output_tokens}", file=out)
    print(f"thinking_tokens={res.thinking_tokens}", file=out)
    print(f"attempts={res.attempts}", file=out)
    return 0


def main() -> int:
    """CLI entry point for llm_ping.py."""
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s %(message)s")
    parser = argparse.ArgumentParser(
        description="Run a single diagnostic ping against the configured StoryToon LLM provider."
    )
    parser.add_argument(
        "--mock",
        action="store_true",
        help="Use a deterministic offline mock provider instead of calling a live API.",
    )
    parser.add_argument(
        "--max-tokens",
        type=int,
        default=DEFAULT_PING_MAX_TOKENS,
        help="Maximum output tokens for the diagnostic ping (default: 1024).",
    )
    parser.add_argument(
        "--prompt",
        type=str,
        default=DEFAULT_PING_PROMPT,
        help="Prompt text to send (default: 'Reply with the single word OK').",
    )
    parser.add_argument(
        "--thinking-level",
        choices=("low", "medium", "high"),
        default=None,
        help="Optional Gemini thinking_level override (low, medium, high).",
    )
    args = parser.parse_args()
    if args.max_tokens < 1:
        parser.error("--max-tokens must be >= 1.")
    return run_ping(
        use_mock=bool(args.mock),
        max_tokens=int(args.max_tokens),
        prompt=str(args.prompt),
        thinking_level=args.thinking_level,
    )


if __name__ == "__main__":
    raise SystemExit(main())
