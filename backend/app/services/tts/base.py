import hashlib
import json
import re
from dataclasses import dataclass
from typing import Literal, Protocol

TTSLanguage = Literal["hi", "en"]

VOICE_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
AZURE_REGION_PATTERN = re.compile(r"^[a-z0-9-]+$")


class TTSError(RuntimeError):
    """Base error for TTS synthesis and voicing failures."""


class TTSConfigError(TTSError):
    """Raised when required TTS configuration, keys, or voice identifiers are invalid."""


class TTSApiError(TTSError):
    """Raised when an upstream TTS HTTP request fails or times out."""


class TTSAudioError(TTSError):
    """Raised when FFmpeg normalization or ffprobe audio inspection fails."""


@dataclass(frozen=True)
class TTSResult:
    """Result of synthesizing and normalizing a single dialogue line."""

    audio_path: str
    duration_sec: float
    sample_rate: int
    provider: str
    cached: bool = False
    attempts: int = 1


class TTSProvider(Protocol):
    """Unified interface for TTS synthesis providers."""

    provider_name: str
    model_name: str
    output_format: str

    def synthesize(
        self,
        text: str,
        voice: str,
        language: TTSLanguage,
    ) -> TTSResult:
        """Synthesize text into a normalized WAV under storage/audio/ and measure duration."""
        ...


def validate_voice_id(voice: str) -> str:
    """Validate a TTS voice identifier against safe characters."""
    cleaned = voice.strip()
    if not VOICE_ID_PATTERN.match(cleaned):
        raise TTSConfigError(
            "Invalid TTS voice identifier: must match ^[A-Za-z0-9_-]{1,128}$."
        )
    return cleaned


def validate_azure_region(region: str) -> str:
    """Validate an Azure Speech region against ^[a-z0-9-]+$."""
    cleaned = region.strip()
    if not AZURE_REGION_PATTERN.match(cleaned):
        raise TTSConfigError(
            "Invalid AZURE_SPEECH_REGION: must match ^[a-z0-9-]+$."
        )
    return cleaned


def compute_tts_cache_key(
    *,
    provider: str,
    model: str,
    voice: str,
    language: str,
    text: str,
    output_format: str,
) -> str:
    """Return deterministic SHA-256 hex digest for a TTS synthesis request."""
    payload = json.dumps(
        [provider, model, voice, language, text, output_format],
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()
