import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from app.services.http_retry import (
    DEFAULT_TRANSIENT_MAX_ATTEMPTS,
    MAX_ERROR_DETAIL_CHARS,
    MAX_RETRY_AFTER_SEC,
    TRANSIENT_HTTP_STATUS_CODES,
    TransientRetryError,
    compute_retry_wait_seconds,
    format_error_detail,
    parse_retry_after_seconds,
    redact_secret,
    run_with_transient_retry,
)


class LLMError(RuntimeError):
    """Base error for LLM provider failures."""


class LLMConfigError(LLMError):
    """Raised when required LLM provider configuration (such as API key) is missing."""


class LLMApiError(LLMError):
    """Raised when an upstream LLM API call fails or times out."""


class LLMOutputError(LLMError):
    """Raised when an LLM returns an empty, thinking-only, or truncated response."""


@dataclass(frozen=True)
class LLMResponse:
    """Normalized response returned by an LLMProvider."""

    text: str
    input_tokens: int
    output_tokens: int
    thinking_tokens: int = 0
    finish_reason: str | None = None
    attempts: int = 1


class LLMProvider(Protocol):
    """Unified interface for text/JSON generation across LLM providers."""

    provider_name: str

    def generate(
        self,
        system: str,
        user: str,
        max_tokens: int,
        timeout_sec: float,
    ) -> LLMResponse:
        """Generate a completion from system and user prompts."""
        ...


class TransientAttemptError(TransientRetryError):
    """Internal signal for a retryable LLM error carrying final LLMApiError."""

    def __init__(
        self,
        *,
        status_label: str,
        retry_after_sec: float | None,
        api_error: LLMApiError,
        log_warning_fn: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(
            status_label=status_label,
            retry_after_sec=retry_after_sec,
            final_error=api_error,
            log_warning_fn=log_warning_fn,
        )
        self.api_error = api_error


def execute_with_transient_retry[T](
    *,
    provider_name: str,
    max_attempts: int,
    attempt_fn: Callable[[], T],
    sleep_fn: Callable[[float], None] | None = None,
    jitter_fn: Callable[[], float] | None = None,
    logger: logging.Logger,
) -> tuple[T, int]:
    """Run attempt_fn with bounded retries for TransientAttemptError only."""
    return run_with_transient_retry(
        service_label="LLM",
        provider_name=provider_name,
        max_attempts=max_attempts,
        attempt_fn=attempt_fn,
        sleep_fn=sleep_fn,
        jitter_fn=jitter_fn,
        logger=logger,
    )


__all__ = [
    "DEFAULT_TRANSIENT_MAX_ATTEMPTS",
    "LLMApiError",
    "LLMConfigError",
    "LLMError",
    "LLMOutputError",
    "LLMProvider",
    "LLMResponse",
    "MAX_ERROR_DETAIL_CHARS",
    "MAX_RETRY_AFTER_SEC",
    "TRANSIENT_HTTP_STATUS_CODES",
    "TransientAttemptError",
    "compute_retry_wait_seconds",
    "execute_with_transient_retry",
    "format_error_detail",
    "parse_retry_after_seconds",
    "redact_secret",
]
