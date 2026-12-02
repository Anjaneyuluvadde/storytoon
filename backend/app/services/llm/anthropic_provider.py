import logging
from typing import Any

import anthropic

from app.services.llm.base import (
    LLMApiError,
    LLMConfigError,
    LLMOutputError,
    LLMResponse,
    format_error_detail,
    redact_secret,
)

logger = logging.getLogger("storytoon.llm.anthropic")


def _extract_response_text(response: Any) -> tuple[str, bool]:
    """Return concatenated text blocks and whether any thinking blocks were present."""
    content = getattr(response, "content", None)
    if not isinstance(content, list):
        return "", False
    texts: list[str] = []
    has_thinking = False
    for block in content:
        block_type = getattr(block, "type", None)
        block_text = getattr(block, "text", None)
        if block_type == "text" and isinstance(block_text, str):
            texts.append(block_text)
        elif block_type in ("thinking", "redacted_thinking"):
            has_thinking = True
    return "\n".join(texts).strip(), has_thinking


def _extract_status_error_detail(
    exc: anthropic.APIStatusError, api_key_secret: str | None
) -> str:
    error_type: str | None = exc.type if isinstance(exc.type, str) and exc.type.strip() else None
    error_msg: str | None = (
        exc.api_message
        if isinstance(exc.api_message, str) and exc.api_message.strip()
        else None
    )

    if isinstance(exc.body, dict):
        err_obj = exc.body.get("error")
        if isinstance(err_obj, dict):
            if error_type is None and isinstance(err_obj.get("type"), str):
                error_type = err_obj["type"].strip() or None
            if error_msg is None and isinstance(err_obj.get("message"), str):
                error_msg = err_obj["message"].strip() or None

    return format_error_detail(
        error_type=error_type,
        error_message=error_msg,
        api_key_secret=api_key_secret,
    )


class AnthropicProvider:
    """LLMProvider backed by Anthropic's official Python SDK."""

    provider_name = "anthropic"

    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        client: Any | None = None,
    ) -> None:
        cleaned_key = api_key.strip()
        if not cleaned_key and client is None:
            raise LLMConfigError(
                "ANTHROPIC_API_KEY is missing or empty. Set ANTHROPIC_API_KEY in .env."
            )
        self._api_key = cleaned_key
        self._model = model
        self._client = client

    def generate(
        self,
        system: str,
        user: str,
        max_tokens: int,
        timeout_sec: float,
    ) -> LLMResponse:
        """Call Anthropic Messages API and return normalized text and token counts."""
        client = (
            self._client
            if self._client is not None
            else anthropic.Anthropic(api_key=self._api_key, timeout=timeout_sec)
        )
        try:
            response = client.messages.create(
                model=self._model,
                max_tokens=max_tokens,
                system=system,
                messages=[{"role": "user", "content": user}],
            )
        except anthropic.AuthenticationError as exc:
            detail = _extract_status_error_detail(exc, self._api_key)
            logger.warning(
                "LLM provider=%s authentication error (model=%s): %s",
                self.provider_name,
                self._model,
                detail,
            )
            suffix = f" ({detail})" if detail else ""
            raise LLMApiError(
                f"{self.provider_name} API authentication failed. "
                f"Check ANTHROPIC_API_KEY.{suffix}"
            ) from exc
        except anthropic.APITimeoutError as exc:
            logger.warning(
                "LLM provider=%s request timed out (model=%s).",
                self.provider_name,
                self._model,
            )
            raise LLMApiError(f"{self.provider_name} API request timed out.") from exc
        except anthropic.RateLimitError as exc:
            detail = _extract_status_error_detail(exc, self._api_key)
            logger.warning(
                "LLM provider=%s rate limit exceeded (model=%s): %s",
                self.provider_name,
                self._model,
                detail,
            )
            suffix = f" ({detail})" if detail else ""
            raise LLMApiError(
                f"{self.provider_name} API rate limit exceeded. Please retry later.{suffix}"
            ) from exc
        except anthropic.APIConnectionError as exc:
            logger.warning(
                "LLM provider=%s connection error (model=%s).",
                self.provider_name,
                self._model,
            )
            raise LLMApiError(f"Unable to reach {self.provider_name} API.") from exc
        except anthropic.APIStatusError as exc:
            status_code = getattr(exc, "status_code", "unknown")
            detail = _extract_status_error_detail(exc, self._api_key)
            logger.warning(
                "LLM provider=%s status error %s (model=%s): %s",
                self.provider_name,
                status_code,
                self._model,
                detail,
            )
            msg = (
                f"{self.provider_name} API returned HTTP {status_code}: {detail}"
                if detail
                else f"{self.provider_name} API returned HTTP {status_code}."
            )
            raise LLMApiError(msg) from exc
        except anthropic.AnthropicError as exc:
            safe_detail = redact_secret(str(exc), self._api_key).strip()
            if len(safe_detail) > 300:
                safe_detail = safe_detail[:297] + "..."
            logger.warning(
                "LLM provider=%s client error (model=%s): %s",
                self.provider_name,
                self._model,
                safe_detail,
            )
            raise LLMApiError(f"{self.provider_name} API error: {safe_detail}") from exc

        stop_reason = getattr(response, "stop_reason", None)
        if stop_reason == "max_tokens":
            raise LLMOutputError(
                f"{self.provider_name} output was truncated at max_tokens={max_tokens} "
                "(stop_reason=max_tokens). Increase LLM_MAX_OUTPUT_TOKENS and retry."
            )

        raw_text, has_thinking = _extract_response_text(response)
        if not raw_text:
            if has_thinking:
                raise LLMOutputError(
                    f"{self.provider_name} returned thinking output only with no text content."
                )
            raise LLMOutputError(
                f"{self.provider_name} returned an empty response with no text content."
            )

        usage = getattr(response, "usage", None)
        input_tokens = int(getattr(usage, "input_tokens", 0) or 0)
        output_tokens = int(getattr(usage, "output_tokens", 0) or 0)
        return LLMResponse(
            text=raw_text,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            thinking_tokens=0,
            finish_reason=str(stop_reason) if stop_reason is not None else None,
        )
