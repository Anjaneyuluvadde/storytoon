import logging
from collections.abc import Callable
from typing import Any

import httpx2
from google import genai
from google.genai import errors as genai_errors
from google.genai import types as genai_types

from app.services.llm.base import (
    DEFAULT_TRANSIENT_MAX_ATTEMPTS,
    TRANSIENT_HTTP_STATUS_CODES,
    LLMApiError,
    LLMConfigError,
    LLMOutputError,
    LLMResponse,
    TransientAttemptError,
    execute_with_transient_retry,
    format_error_detail,
    parse_retry_after_seconds,
    redact_secret,
)

logger = logging.getLogger("storytoon.llm.gemini")
_ALLOWED_THINKING_LEVELS = {"low", "medium", "high"}


def _extract_finish_reason(candidate: Any) -> str | None:
    if candidate is None:
        return None
    raw_reason = getattr(candidate, "finish_reason", None)
    if raw_reason is None:
        return None
    value = getattr(raw_reason, "value", None)
    if isinstance(value, str):
        return value
    return str(raw_reason)


def _has_thought_parts(candidate: Any) -> bool:
    if candidate is None:
        return False
    content = getattr(candidate, "content", None)
    parts = getattr(content, "parts", None)
    if not isinstance(parts, list):
        return False
    return any(bool(getattr(part, "thought", False)) for part in parts)


def _extract_gemini_error_detail(
    exc: genai_errors.APIError, api_key_secret: str | None
) -> tuple[str | None, str]:
    """Extract redacted, truncated (<=300 chars) status/type and message without headers."""
    error_type: str | None = (
        exc.status if isinstance(exc.status, str) and exc.status.strip() else None
    )
    error_msg: str | None = (
        exc.message if isinstance(exc.message, str) and exc.message.strip() else None
    )

    details = getattr(exc, "details", None)
    if isinstance(details, dict):
        err_obj = details.get("error")
        if isinstance(err_obj, dict):
            if error_type is None:
                raw_type = err_obj.get("status") or err_obj.get("type")
                if isinstance(raw_type, str) and raw_type.strip():
                    error_type = raw_type.strip()
            if error_msg is None and isinstance(err_obj.get("message"), str):
                error_msg = err_obj["message"].strip() or None
        if error_type is None:
            raw_top_type = details.get("status") or details.get("type")
            if isinstance(raw_top_type, str) and raw_top_type.strip():
                error_type = raw_top_type.strip()
        if error_msg is None and isinstance(details.get("message"), str):
            error_msg = details["message"].strip() or None

    formatted = format_error_detail(
        error_type=error_type,
        error_message=error_msg,
        api_key_secret=api_key_secret,
    )
    return error_type, formatted


class GeminiProvider:
    """LLMProvider backed by Google's official google-genai SDK."""

    provider_name = "gemini"

    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        response_mime_type: str | None = "application/json",
        thinking_level: str | None = None,
        max_attempts: int = DEFAULT_TRANSIENT_MAX_ATTEMPTS,
        client: Any | None = None,
        sleep_fn: Callable[[float], None] | None = None,
        jitter_fn: Callable[[], float] | None = None,
    ) -> None:
        cleaned_key = api_key.strip()
        if not cleaned_key and client is None:
            raise LLMConfigError(
                "GEMINI_API_KEY is missing or empty. Set GEMINI_API_KEY in .env."
            )
        normalized_thinking: str | None = None
        if thinking_level is not None:
            candidate_level = thinking_level.strip().lower()
            if candidate_level not in _ALLOWED_THINKING_LEVELS:
                raise LLMConfigError(
                    f"Unsupported LLM_THINKING_LEVEL '{thinking_level}'. "
                    "Allowed values: low, medium, high."
                )
            normalized_thinking = candidate_level
        self._api_key = cleaned_key
        self._model = model
        self._response_mime_type = response_mime_type
        self._thinking_level = normalized_thinking
        self._max_attempts = max(1, max_attempts)
        self._client = client
        self._sleep_fn = sleep_fn
        self._jitter_fn = jitter_fn

    def build_config(
        self,
        *,
        system: str,
        max_tokens: int,
    ) -> genai_types.GenerateContentConfig:
        """Build GenerateContentConfig for a request."""
        thinking_config = (
            genai_types.ThinkingConfig(
                thinking_level=genai_types.ThinkingLevel(self._thinking_level.upper())
            )
            if self._thinking_level is not None
            else None
        )
        return genai_types.GenerateContentConfig(
            system_instruction=system if system.strip() else None,
            max_output_tokens=max_tokens,
            response_mime_type=self._response_mime_type,
            thinking_config=thinking_config,
        )

    def generate(
        self,
        system: str,
        user: str,
        max_tokens: int,
        timeout_sec: float,
    ) -> LLMResponse:
        """Call Gemini generate_content and return normalized text and token counts."""
        timeout_ms = max(1, int(round(timeout_sec * 1000)))
        client = (
            self._client
            if self._client is not None
            else genai.Client(
                api_key=self._api_key,
                http_options=genai_types.HttpOptions(timeout=timeout_ms),
            )
        )
        config = self.build_config(system=system, max_tokens=max_tokens)

        def _invoke_once() -> Any:
            try:
                return client.models.generate_content(
                    model=self._model,
                    contents=user,
                    config=config,
                )
            except genai_errors.APIError as exc:
                raw_code = getattr(exc, "code", None)
                status_code = raw_code if raw_code is not None else "unknown"
                error_type, detail = _extract_gemini_error_detail(exc, self._api_key)
                upper_type = (error_type or "").upper()
                suffix = f": {detail}" if detail else "."

                def _log_status_warning() -> None:
                    logger.warning(
                        "LLM provider=%s status error %s (model=%s): %s",
                        self.provider_name,
                        status_code,
                        self._model,
                        detail,
                    )

                if raw_code in (401, 403) or upper_type in (
                    "UNAUTHENTICATED",
                    "PERMISSION_DENIED",
                ):
                    _log_status_warning()
                    raise LLMApiError(
                        f"{self.provider_name} API authentication failed "
                        f"(HTTP {status_code}){suffix}"
                    ) from exc

                if raw_code == 429 or upper_type == "RESOURCE_EXHAUSTED":
                    api_err = LLMApiError(
                        f"{self.provider_name} API rate limit exceeded "
                        f"(HTTP {status_code}){suffix}"
                    )
                    if isinstance(raw_code, int) and raw_code in TRANSIENT_HTTP_STATUS_CODES:
                        retry_after = parse_retry_after_seconds(
                            getattr(getattr(exc, "response", None), "headers", None)
                        )
                        raise TransientAttemptError(
                            status_label=str(raw_code),
                            retry_after_sec=retry_after,
                            api_error=api_err,
                            log_warning_fn=_log_status_warning,
                        ) from exc
                    _log_status_warning()
                    raise api_err from exc

                api_err = LLMApiError(
                    f"{self.provider_name} API returned HTTP {status_code}{suffix}"
                )
                if isinstance(raw_code, int) and raw_code in TRANSIENT_HTTP_STATUS_CODES:
                    retry_after = parse_retry_after_seconds(
                        getattr(getattr(exc, "response", None), "headers", None)
                    )
                    raise TransientAttemptError(
                        status_label=str(raw_code),
                        retry_after_sec=retry_after,
                        api_error=api_err,
                        log_warning_fn=_log_status_warning,
                    ) from exc

                _log_status_warning()
                raise api_err from exc
            except (httpx2.TimeoutException, TimeoutError) as exc:
                raise TransientAttemptError(
                    status_label="timeout",
                    retry_after_sec=None,
                    api_error=LLMApiError(f"{self.provider_name} API request timed out."),
                    log_warning_fn=lambda: logger.warning(
                        "LLM provider=%s request timed out (model=%s).",
                        self.provider_name,
                        self._model,
                    ),
                ) from exc
            except (httpx2.HTTPError, OSError) as exc:
                safe_detail = redact_secret(str(exc), self._api_key).strip()[:300]
                raise TransientAttemptError(
                    status_label="connection_error",
                    retry_after_sec=None,
                    api_error=LLMApiError(f"Unable to reach {self.provider_name} API."),
                    log_warning_fn=lambda: logger.warning(
                        "LLM provider=%s connection error (model=%s): %s",
                        self.provider_name,
                        self._model,
                        safe_detail,
                    ),
                ) from exc

        response, attempts = execute_with_transient_retry(
            provider_name=self.provider_name,
            max_attempts=self._max_attempts,
            attempt_fn=_invoke_once,
            sleep_fn=self._sleep_fn,
            jitter_fn=self._jitter_fn,
            logger=logger,
        )

        candidates = getattr(response, "candidates", None)
        first_candidate = (
            candidates[0] if isinstance(candidates, list) and candidates else None
        )
        finish_reason = _extract_finish_reason(first_candidate)
        if finish_reason is not None and (
            finish_reason == "MAX_TOKENS" or finish_reason.endswith(".MAX_TOKENS")
        ):
            raise LLMOutputError(
                f"{self.provider_name} output was truncated at max_tokens={max_tokens} "
                "(finish_reason=MAX_TOKENS). Increase LLM_MAX_OUTPUT_TOKENS and retry."
            )

        usage = getattr(response, "usage_metadata", None)
        input_tokens = int(getattr(usage, "prompt_token_count", 0) or 0)
        output_tokens = int(getattr(usage, "candidates_token_count", 0) or 0)
        thinking_tokens = int(getattr(usage, "thoughts_token_count", 0) or 0)

        raw_text = (getattr(response, "text", None) or "").strip()
        if not raw_text:
            if _has_thought_parts(first_candidate) or thinking_tokens > 0:
                raise LLMOutputError(
                    f"{self.provider_name} returned thinking output only with no text content."
                )
            raise LLMOutputError(
                f"{self.provider_name} returned an empty response with no text content."
            )

        return LLMResponse(
            text=raw_text,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            thinking_tokens=thinking_tokens,
            finish_reason=finish_reason,
            attempts=attempts,
        )
