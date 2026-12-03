from typing import Literal

import httpx

from app.config import Settings
from app.services.asset_library import AssetLibrary
from app.services.tts.azure_provider import AzureTTSProvider
from app.services.tts.base import TTSConfigError, TTSLanguage, TTSProvider, validate_voice_id
from app.services.tts.elevenlabs_provider import ElevenLabsProvider
from app.services.tts.fake_provider import FakeTTSProvider

TTSProviderName = Literal["fake", "elevenlabs", "azure"]


def resolve_line_provider_and_voice(
    *,
    speaker: str,
    line_language: TTSLanguage,
    library: AssetLibrary,
    settings: Settings,
) -> tuple[TTSProviderName, str]:
    """Resolve the single project TTS provider and validated voice ID for a dialogue line."""
    selected_provider = settings.tts_provider

    if selected_provider == "fake":
        if speaker == "narrator":
            return "fake", validate_voice_id(f"fake-narrator-{line_language}")
        manifest = library.get_character(speaker)
        if manifest is None:
            raise TTSConfigError(f"Speaker '{speaker}' is not present in the asset library.")
        azure_voice = manifest.voices.get("azure")
        if azure_voice is not None:
            return "fake", validate_voice_id(azure_voice.voice_id)
        any_voice = next(iter(manifest.voices.values()), None)
        if any_voice is not None:
            return "fake", validate_voice_id(any_voice.voice_id)
        return "fake", validate_voice_id(f"fake-{speaker}")

    if speaker == "narrator":
        voice_id = settings.get_narrator_voice(selected_provider, line_language)
        return selected_provider, validate_voice_id(voice_id)

    manifest = library.get_character(speaker)
    if manifest is None:
        raise TTSConfigError(f"Speaker '{speaker}' is not present in the asset library.")

    voice_cfg = manifest.voices.get(selected_provider)
    if voice_cfg is None:
        raise TTSConfigError(
            f"Character '{speaker}' has no voice configured for "
            f"TTS_PROVIDER='{selected_provider}'."
        )
    return selected_provider, validate_voice_id(voice_cfg.voice_id)


def create_tts_provider(
    provider_name: TTSProviderName,
    settings: Settings,
    *,
    client: httpx.Client | None = None,
) -> TTSProvider:
    """Instantiate a TTSProvider by name using Settings."""
    if provider_name == "fake":
        return FakeTTSProvider(
            storage_dir=settings.storage_dir,
            media_timeout_sec=settings.tts_timeout_sec,
        )

    if provider_name == "elevenlabs":
        api_key = (
            settings.elevenlabs_api_key.get_secret_value().strip()
            if settings.elevenlabs_api_key is not None
            else ""
        )
        if not api_key:
            raise TTSConfigError(
                "ELEVENLABS_API_KEY is missing or empty. Set ELEVENLABS_API_KEY in .env."
            )
        return ElevenLabsProvider(
            api_key=api_key,
            storage_dir=settings.storage_dir,
            model_id=settings.elevenlabs_model_id,
            timeout_sec=settings.tts_timeout_sec,
            media_timeout_sec=settings.tts_timeout_sec,
            max_attempts=settings.tts_transient_max_attempts,
            client=client,
        )

    if provider_name == "azure":
        api_key = (
            settings.azure_speech_key.get_secret_value().strip()
            if settings.azure_speech_key is not None
            else ""
        )
        if not api_key:
            raise TTSConfigError(
                "AZURE_SPEECH_KEY is missing or empty. Set AZURE_SPEECH_KEY in .env."
            )
        return AzureTTSProvider(
            api_key=api_key,
            region=settings.azure_speech_region,
            storage_dir=settings.storage_dir,
            timeout_sec=settings.tts_timeout_sec,
            media_timeout_sec=settings.tts_timeout_sec,
            max_attempts=settings.tts_transient_max_attempts,
            client=client,
        )

    raise TTSConfigError(f"Unsupported TTS_PROVIDER: {provider_name}")
