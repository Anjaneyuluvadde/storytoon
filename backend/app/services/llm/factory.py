from typing import Any

from app.config import Settings
from app.services.llm.anthropic_provider import AnthropicProvider
from app.services.llm.base import LLMConfigError, LLMProvider
from app.services.llm.gemini_provider import GeminiProvider


def create_llm_provider(
    settings: Settings,
    *,
    response_mime_type: str | None = "application/json",
    thinking_level: str | None = None,
    client: Any | None = None,
) -> LLMProvider:
    """Instantiate the configured LLMProvider from Settings."""
    provider_name = settings.llm_provider
    model = settings.llm_model

    if provider_name == "gemini":
        api_key = (
            settings.gemini_api_key.get_secret_value().strip()
            if settings.gemini_api_key is not None
            else ""
        )
        if not api_key:
            raise LLMConfigError(
                "GEMINI_API_KEY is missing or empty. "
                "Set GEMINI_API_KEY in .env before analyzing."
            )
        resolved_thinking = (
            thinking_level if thinking_level is not None else settings.llm_thinking_level
        )
        return GeminiProvider(
            api_key=api_key,
            model=model,
            response_mime_type=response_mime_type,
            thinking_level=resolved_thinking,
            max_attempts=settings.llm_transient_max_attempts,
            client=client,
        )

    if provider_name == "anthropic":
        api_key = (
            settings.anthropic_api_key.get_secret_value().strip()
            if settings.anthropic_api_key is not None
            else ""
        )
        if not api_key:
            raise LLMConfigError(
                "ANTHROPIC_API_KEY is missing or empty. "
                "Set ANTHROPIC_API_KEY in .env before analyzing."
            )
        return AnthropicProvider(
            api_key=api_key,
            model=model,
            max_attempts=settings.llm_transient_max_attempts,
            client=client,
        )

    raise LLMConfigError(f"Unsupported LLM_PROVIDER: {provider_name}")
