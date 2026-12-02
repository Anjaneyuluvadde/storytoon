import logging
import random
import re
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any, Protocol

_ANTHROPIC_KEY_PATTERN = re.compile(r"sk-ant-[A-Za-z0-9_-]+")
_GEMINI_KEY_PATTERN = re.compile(r"AIza[A-Za-z0-9_-]{16,}")
MAX_ERROR_DETAIL_CHARS = 300
DEFAULT_TRANSIENT_MAX_ATTEMPTS = 3
TRANSIENT_HTTP_STATUS_CODES = frozenset({429, 500, 503, 504})
_TRANSIENT_BASE_DELAYS_SEC = (2.0, 5.0)
MAX_RETRY_AFTER_SEC = 30.0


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


class TransientAttemptError(Exception):
    """Internal signal for a retryable provider error carrying final LLMApiError."""

    def __init__(
        self,
        *,
        status_label: str,
        retry_after_sec: float | None,
        api_error: LLMApiError,
        log_warning_fn: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(str(api_error))
        self.status_label = status_label
        self.retry_after_sec = retry_after_sec
        self.api_error = api_error
        self.log_warning_fn = log_warning_fn


def redact_secret(text: str, secret: str | Iterable[str | None] | None = None) -> str:
    """Scrub API keys and known secrets from error or log strings."""
    cleaned = _ANTHROPIC_KEY_PATTERN.sub("[REDACTED]", text)
    cleaned = _GEMINI_KEY_PATTERN.sub("[REDACTED]", cleaned)
    if secret is None:
        return cleaned
    if isinstance(secret, str):
        candidates: Iterable[str | None] = (secret,)
    else:
        candidates = secret
    for item in candidates:
        if item and item.strip():
            cleaned = cleaned.replace(item.strip(), "[REDACTED]")
    return cleaned


def format_error_detail(
    *,
    error_type: str | None,
    error_message: str | None,
    api_key_secret: str | None,
    max_chars: int = MAX_ERROR_DETAIL_CHARS,
) -> str:
    """Format, redact, and truncate upstream error type/message without headers."""
    clean_type = error_type.strip() if isinstance(error_type, str) and error_type.strip() else None
    clean_msg = (
        error_message.strip()
        if isinstance(error_message, str) and error_message.strip()
        else None
    )
    if clean_type and clean_msg:
        raw_detail = f"{clean_type}: {clean_msg}"
    elif clean_type:
        raw_detail = clean_type
    elif clean_msg:
        raw_detail = clean_msg
    else:
        raw_detail = ""

    sanitized = redact_secret(raw_detail, api_key_secret).strip()
    if len(sanitized) > max_chars:
        return sanitized[: max_chars - 3] + "..."
    return sanitized


def parse_retry_after_seconds(headers: Any) -> float | None:
    """Extract and cap Retry-After header (seconds or HTTP-date) without exposing headers."""
    if not isinstance(headers, Mapping):
        return None
    raw_value: str | None = None
    for key, val in headers.items():
        if isinstance(key, str) and key.lower() == "retry-after" and isinstance(val, str):
            raw_value = val.strip()
            break
    if not raw_value:
        return None
    try:
        seconds = float(raw_value)
    except ValueError:
        try:
            dt = parsedate_to_datetime(raw_value)
        except (TypeError, ValueError):
            return None
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        seconds = (dt.astimezone(UTC) - datetime.now(UTC)).total_seconds()
    return min(max(0.0, seconds), MAX_RETRY_AFTER_SEC)


def compute_retry_wait_seconds(
    *,
    retry_index: int,
    retry_after_sec: float | None,
    jitter_fn: Callable[[], float] | None = None,
) -> float:
    """Compute bounded wait time (~2s, then ~5s + jitter, or Retry-After capped at 30s)."""
    if retry_after_sec is not None:
        return min(max(0.0, retry_after_sec), MAX_RETRY_AFTER_SEC)
    if retry_index < len(_TRANSIENT_BASE_DELAYS_SEC):
        base = _TRANSIENT_BASE_DELAYS_SEC[retry_index]
    else:
        base = min(MAX_RETRY_AFTER_SEC, 5.0 * (2 ** (retry_index - 1)))
    jitter = jitter_fn() if jitter_fn is not None else random.uniform(0.0, 0.5)  # noqa: S311
    return min(MAX_RETRY_AFTER_SEC, max(0.0, base + max(0.0, jitter)))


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
    attempts_limit = max(1, max_attempts)
    sleeper = sleep_fn if sleep_fn is not None else time.sleep

    for attempt in range(1, attempts_limit + 1):
        try:
            return attempt_fn(), attempt
        except TransientAttemptError as exc:
            if attempt >= attempts_limit:
                if exc.log_warning_fn is not None:
                    exc.log_warning_fn()
                raise exc.api_error from exc.__cause__
            wait_sec = compute_retry_wait_seconds(
                retry_index=attempt - 1,
                retry_after_sec=exc.retry_after_sec,
                jitter_fn=jitter_fn,
            )
            logger.warning(
                "LLM provider=%s transient error (status=%s, attempt=%d/%d); "
                "retrying in %.2fs.",
                provider_name,
                exc.status_label,
                attempt,
                attempts_limit,
                wait_sec,
            )
            sleeper(wait_sec)

    raise AssertionError("Unreachable retry termination")
