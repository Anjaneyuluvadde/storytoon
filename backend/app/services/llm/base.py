import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Protocol

_ANTHROPIC_KEY_PATTERN = re.compile(r"sk-ant-[A-Za-z0-9_-]+")
_GEMINI_KEY_PATTERN = re.compile(r"AIza[A-Za-z0-9_-]{16,}")
MAX_ERROR_DETAIL_CHARS = 300


class LLMError(RuntimeError):
    """Base error for LLM provider failures."""


class LLMConfigError(LLMError):
    """Raised when required LLM provider configuration (such as API key) is missing."""


class LLMApiError(LLMError):
    """Raised when an upstream LLM API call fails or times out."""


class LLMOutputError(LLMError):
    """Raised when an LLM returns an empty or unusable response."""


@dataclass(frozen=True)
class LLMResponse:
    """Normalized response returned by an LLMProvider."""

    text: str
    input_tokens: int
    output_tokens: int
    thinking_tokens: int = 0
    finish_reason: str | None = None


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
