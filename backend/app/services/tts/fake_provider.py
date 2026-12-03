import io
import math
import struct
import wave
from pathlib import Path

from app.services.tts.audio_processing import (
    DEFAULT_MEDIA_TOOL_TIMEOUT_SEC,
    TARGET_SAMPLE_RATE,
    normalize_and_cache_audio,
    try_read_cached_audio,
)
from app.services.tts.base import (
    TTSConfigError,
    TTSLanguage,
    TTSResult,
    compute_tts_cache_key,
    validate_voice_id,
)

FAKE_MIN_DURATION_SEC = 0.6
FAKE_MAX_DURATION_SEC = 10.0


def _voice_frequency_hz(voice: str) -> float:
    total = sum(ord(ch) for ch in voice)
    return 220.0 + float(total % 180)


def _generate_soft_tone_wav(duration_sec: float, frequency_hz: float) -> bytes:
    """Generate a real 44.1kHz mono 16-bit PCM soft sine tone (not silence) in memory."""
    num_samples = max(1, int(round(duration_sec * TARGET_SAMPLE_RATE)))
    fade_samples = min(num_samples // 4, int(0.02 * TARGET_SAMPLE_RATE))
    amplitude = 0.15 * 32767.0
    two_pi_f = 2.0 * math.pi * frequency_hz

    frames = bytearray(num_samples * 2)
    for idx in range(num_samples):
        env = 1.0
        if fade_samples > 0:
            if idx < fade_samples:
                env = idx / fade_samples
            elif idx >= num_samples - fade_samples:
                env = (num_samples - 1 - idx) / fade_samples
        sample = int(round(amplitude * env * math.sin(two_pi_f * (idx / TARGET_SAMPLE_RATE))))
        struct.pack_into("<h", frames, idx * 2, max(-32768, min(32767, sample)))

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav_file:
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)
        wav_file.setframerate(TARGET_SAMPLE_RATE)
        wav_file.writeframes(bytes(frames))
    return buf.getvalue()


class FakeTTSProvider:
    """Offline TTSProvider generating proportional soft-tone WAVs via FFmpeg loudnorm."""

    provider_name = "fake"
    model_name = "fake-soft-tone-v1"
    output_format = "wav_44100_mono_pcm"

    def __init__(
        self,
        *,
        storage_dir: Path,
        media_timeout_sec: float = DEFAULT_MEDIA_TOOL_TIMEOUT_SEC,
    ) -> None:
        self._audio_dir = storage_dir / "audio"
        self._media_timeout_sec = media_timeout_sec
        self.synthesis_calls: int = 0

    def synthesize(
        self,
        text: str,
        voice: str,
        language: TTSLanguage,
    ) -> TTSResult:
        """Synthesize a soft-tone WAV proportional to text length, cached by content hash."""
        clean_text = text.strip()
        if not clean_text:
            raise TTSConfigError("Dialogue text must not be empty for TTS synthesis.")
        valid_voice = validate_voice_id(voice)

        digest = compute_tts_cache_key(
            provider=self.provider_name,
            model=self.model_name,
            voice=valid_voice,
            language=language,
            text=clean_text,
            output_format=self.output_format,
        )
        rel_key = f"audio/{digest}.wav"
        dest_path = self._audio_dir / f"{digest}.wav"

        cached = try_read_cached_audio(dest_path, timeout_sec=self._media_timeout_sec)
        if cached is not None:
            duration_sec, sample_rate = cached
            return TTSResult(
                audio_path=rel_key,
                duration_sec=duration_sec,
                sample_rate=sample_rate,
                provider=self.provider_name,
                cached=True,
                attempts=0,
            )

        self.synthesis_calls += 1
        target_sec = max(
            FAKE_MIN_DURATION_SEC,
            min(FAKE_MAX_DURATION_SEC, 0.45 + (len(clean_text) * 0.05)),
        )
        raw_wav = _generate_soft_tone_wav(target_sec, _voice_frequency_hz(valid_voice))
        duration_sec, sample_rate = normalize_and_cache_audio(
            raw_bytes=raw_wav,
            input_ext="wav",
            dest_path=dest_path,
            timeout_sec=self._media_timeout_sec,
        )
        return TTSResult(
            audio_path=rel_key,
            duration_sec=duration_sec,
            sample_rate=sample_rate,
            provider=self.provider_name,
            cached=False,
            attempts=1,
        )
