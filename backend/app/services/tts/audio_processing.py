import json
import os
import shutil
import subprocess
import uuid
from pathlib import Path

from app.services.tts.base import TTSAudioError

TARGET_SAMPLE_RATE = 44100
TARGET_CHANNELS = 1
TARGET_AUDIO_CODEC = "pcm_s16le"
LOUDNORM_FILTER = "loudnorm=I=-16:TP=-1.5:LRA=11"
DEFAULT_MEDIA_TOOL_TIMEOUT_SEC = 30.0
_MIN_WAV_BYTES = 45


def probe_audio_file(
    audio_file: Path,
    *,
    timeout_sec: float = DEFAULT_MEDIA_TOOL_TIMEOUT_SEC,
) -> tuple[float, int]:
    """Measure exact duration_sec and sample_rate using ffprobe (never estimated)."""
    if not audio_file.is_file():
        raise TTSAudioError(f"Audio file does not exist: {audio_file.name}")
    if audio_file.stat().st_size < _MIN_WAV_BYTES:
        raise TTSAudioError(f"Audio file is empty or truncated: {audio_file.name}")

    ffprobe_bin = shutil.which("ffprobe")
    if ffprobe_bin is None:
        raise TTSAudioError("ffprobe executable not found on PATH.")

    cmd = [
        ffprobe_bin,
        "-v",
        "error",
        "-show_entries",
        "format=duration:stream=codec_type,sample_rate",
        "-of",
        "json",
        str(audio_file),
    ]
    try:
        proc = subprocess.run(  # noqa: S603
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout_sec,
            check=False,
        )
    except FileNotFoundError as exc:
        raise TTSAudioError("ffprobe executable not found on PATH.") from exc
    except subprocess.TimeoutExpired as exc:
        raise TTSAudioError(f"ffprobe timed out after {timeout_sec:.1f}s.") from exc

    if proc.returncode != 0:
        err = proc.stderr.strip()[:200] or f"exit code {proc.returncode}"
        raise TTSAudioError(f"ffprobe failed: {err}")

    try:
        parsed = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise TTSAudioError("ffprobe returned invalid JSON output.") from exc

    format_obj = parsed.get("format") if isinstance(parsed, dict) else None
    raw_duration = format_obj.get("duration") if isinstance(format_obj, dict) else None
    if not isinstance(raw_duration, (int, float, str)):
        raise TTSAudioError("ffprobe output missing numeric duration.")
    try:
        duration_sec = float(raw_duration)
    except ValueError as exc:
        raise TTSAudioError("ffprobe output missing numeric duration.") from exc

    if duration_sec <= 0.0:
        raise TTSAudioError(f"ffprobe reported non-positive duration ({duration_sec}).")

    sample_rate = 0
    streams = parsed.get("streams") if isinstance(parsed, dict) else None
    if isinstance(streams, list):
        for stream in streams:
            if isinstance(stream, dict) and stream.get("codec_type") == "audio":
                try:
                    sample_rate = int(stream.get("sample_rate", 0))
                except (TypeError, ValueError):
                    sample_rate = 0
                break

    if sample_rate <= 0:
        raise TTSAudioError("ffprobe output missing valid audio stream sample_rate.")

    return round(duration_sec, 6), sample_rate


def try_read_cached_audio(
    dest_path: Path,
    *,
    timeout_sec: float = DEFAULT_MEDIA_TOOL_TIMEOUT_SEC,
) -> tuple[float, int] | None:
    """Return probed (duration_sec, sample_rate) for valid cached WAV, or purge if invalid."""
    if not dest_path.is_file():
        return None
    if dest_path.stat().st_size < _MIN_WAV_BYTES:
        dest_path.unlink(missing_ok=True)
        return None
    try:
        return probe_audio_file(dest_path, timeout_sec=timeout_sec)
    except TTSAudioError:
        dest_path.unlink(missing_ok=True)
        return None


def normalize_and_cache_audio(
    *,
    raw_bytes: bytes,
    input_ext: str,
    dest_path: Path,
    timeout_sec: float = DEFAULT_MEDIA_TOOL_TIMEOUT_SEC,
) -> tuple[float, int]:
    """Loudness-normalize raw audio to 44.1kHz mono WAV and atomically store at dest_path."""
    if not raw_bytes:
        raise TTSAudioError("Provider returned empty audio bytes.")

    safe_ext = "".join(ch for ch in input_ext.lower() if ch.isalnum()) or "bin"
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    token = uuid.uuid4().hex[:12]
    raw_tmp = dest_path.parent / f".{dest_path.stem}.{token}.raw.{safe_ext}"
    out_tmp = dest_path.parent / f".{dest_path.stem}.{token}.norm.wav"

    try:
        ffmpeg_bin = shutil.which("ffmpeg")
        if ffmpeg_bin is None:
            raise TTSAudioError("ffmpeg executable not found on PATH.")
        raw_tmp.write_bytes(raw_bytes)
        cmd = [
            ffmpeg_bin,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(raw_tmp),
            "-vn",
            "-ac",
            str(TARGET_CHANNELS),
            "-ar",
            str(TARGET_SAMPLE_RATE),
            "-c:a",
            TARGET_AUDIO_CODEC,
            "-af",
            LOUDNORM_FILTER,
            str(out_tmp),
        ]
        try:
            proc = subprocess.run(  # noqa: S603
                cmd,
                capture_output=True,
                text=True,
                timeout=timeout_sec,
                check=False,
            )
        except FileNotFoundError as exc:
            raise TTSAudioError("ffmpeg executable not found on PATH.") from exc
        except subprocess.TimeoutExpired as exc:
            raise TTSAudioError(f"ffmpeg timed out after {timeout_sec:.1f}s.") from exc

        if proc.returncode != 0:
            err = proc.stderr.strip()[:200] or f"exit code {proc.returncode}"
            raise TTSAudioError(f"ffmpeg normalization failed: {err}")

        duration_sec, sample_rate = probe_audio_file(out_tmp, timeout_sec=timeout_sec)
        os.replace(out_tmp, dest_path)
        return duration_sec, sample_rate
    finally:
        raw_tmp.unlink(missing_ok=True)
        out_tmp.unlink(missing_ok=True)
