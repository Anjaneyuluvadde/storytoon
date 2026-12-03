import logging
import urllib.parse
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

from app.services.http_retry import (
    DEFAULT_TRANSIENT_MAX_ATTEMPTS,
    TRANSIENT_HTTP_STATUS_CODES,
    TransientRetryError,
    format_error_detail,
    parse_retry_after_seconds,
    redact_secret,
    run_with_transient_retry,
)
from app.services.tts.audio_processing import (
    DEFAULT_MEDIA_TOOL_TIMEOUT_SEC,
    normalize_and_cache_audio,
    try_read_cached_audio,
)
from app.services.tts.base import (
    TTSApiError,
    TTSConfigError,
    TTSLanguage,
    TTSResult,
    compute_tts_cache_key,
    validate_voice_id,
)

logger = logging.getLogger("storytoon.tts.elevenlabs")

DEFAULT_ELEVENLABS_MODEL_ID = "eleven_multilingual_v2"
ELEVENLABS_OUTPUT_FORMAT = "mp3_44100_128"
ELEVENLABS_LANGUAGE_CODE_MODELS = frozenset({"eleven_turbo_v2_5", "eleven_flash_v2_5"})


def _extract_elevenlabs_error_detail(
    response: httpx.Response, api_key_secret: str
) -> str:
    error_type: str | None = None
    error_msg: str | None = None
    try:
        payload: Any = response.json()
    except ValueError:
        payload = None

    if isinstance(payload, dict):
        detail = payload.get("detail")
        if isinstance(detail, dict):
            raw_type = detail.get("status") or detail.get("type")
            if isinstance(raw_type, str) and raw_type.strip():
                error_type = raw_type.strip()
            if isinstance(detail.get("message"), str) and detail["message"].strip():
                error_msg = detail["message"].strip()
        elif isinstance(detail, str) and detail.strip():
            error_msg = detail.strip()
        elif isinstance(payload.get("error"), dict):
            err_obj = payload["error"]
            if isinstance(err_obj.get("type"), str):
                error_type = err_obj["type"].strip() or None
            if isinstance(err_obj.get("message"), str):
                error_msg = err_obj["message"].strip() or None
        elif isinstance(payload.get("message"), str) and payload["message"].strip():
            error_msg = payload["message"].strip()
    if error_msg is None and response.text.strip():
        error_msg = response.text.strip()

    return format_error_detail(
        error_type=error_type,
        error_message=error_msg,
        api_key_secret=api_key_secret,
    )


class ElevenLabsProvider:
    """TTSProvider backed by ElevenLabs REST API (/v1/text-to-speech/{voice_id})."""

    provider_name = "elevenlabs"
    output_format = ELEVENLABS_OUTPUT_FORMAT

    def __init__(
        self,
        *,
        api_key: str,
        storage_dir: Path,
        model_id: str = DEFAULT_ELEVENLABS_MODEL_ID,
        timeout_sec: float = 30.0,
        media_timeout_sec: float = DEFAULT_MEDIA_TOOL_TIMEOUT_SEC,
        max_attempts: int = DEFAULT_TRANSIENT_MAX_ATTEMPTS,
        client: httpx.Client | None = None,
        sleep_fn: Callable[[float], None] | None = None,
        jitter_fn: Callable[[], float] | None = None,
    ) -> None:
        cleaned_key = api_key.strip()
        if not cleaned_key:
            raise TTSConfigError(
                "ELEVENLABS_API_KEY is missing or empty. Set ELEVENLABS_API_KEY in .env."
            )
        cleaned_model = model_id.strip()
        if not cleaned_model:
            raise TTSConfigError("ELEVENLABS_MODEL_ID must not be empty.")
        self._api_key = cleaned_key
        self._audio_dir = storage_dir / "audio"
        self.model_name = cleaned_model
        self._timeout_sec = timeout_sec
        self._media_timeout_sec = media_timeout_sec
        self._max_attempts = max(1, max_attempts)
        self._client = client
        self._sleep_fn = sleep_fn
        self._jitter_fn = jitter_fn

    def build_request_body(self, *, text: str, language: TTSLanguage) -> dict[str, Any]:
        """Build JSON request body, omitting language_code for unsupported models."""
        body: dict[str, Any] = {
            "text": text,
            "model_id": self.model_name,
        }
        if self.model_name in ELEVENLABS_LANGUAGE_CODE_MODELS:
            body["language_code"] = language
        return body

    def synthesize(
        self,
        text: str,
        voice: str,
        language: TTSLanguage,
    ) -> TTSResult:
        """Synthesize via ElevenLabs REST API, normalize to 44.1kHz mono WAV, and cache."""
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

        quoted_voice = urllib.parse.quote(valid_voice, safe="")
        url = f"https://api.elevenlabs.io/v1/text-to-speech/{quoted_voice}"
        headers = {
            "xi-api-key": self._api_key,
            "Content-Type": "application/json",
        }
        body = self.build_request_body(text=clean_text, language=language)

        def _post_with_client(http_client: httpx.Client) -> tuple[bytes, int]:
            def _invoke_once() -> bytes:
                try:
                    resp = http_client.post(
                        url,
                        params={"output_format": self.output_format},
                        headers=headers,
                        json=body,
                    )
                except httpx.TimeoutException as exc:
                    raise TransientRetryError(
                        status_label="timeout",
                        retry_after_sec=None,
                        final_error=TTSApiError(
                            f"{self.provider_name} TTS API request timed out."
                        ),
                        log_warning_fn=lambda: logger.warning(
                            "TTS provider=%s request timed out (model=%s).",
                            self.provider_name,
                            self.model_name,
                        ),
                    ) from exc
                except httpx.TransportError as exc:
                    safe_detail = redact_secret(str(exc), self._api_key).strip()[:300]
                    raise TransientRetryError(
                        status_label="connection_error",
                        retry_after_sec=None,
                        final_error=TTSApiError(
                            f"Unable to reach {self.provider_name} TTS API."
                        ),
                        log_warning_fn=lambda: logger.warning(
                            "TTS provider=%s connection error (model=%s): %s",
                            self.provider_name,
                            self.model_name,
                            safe_detail,
                        ),
                    ) from exc

                if resp.status_code >= 400:
                    detail = _extract_elevenlabs_error_detail(resp, self._api_key)
                    suffix = f": {detail}" if detail else "."

                    def _log_status_warning() -> None:
                        logger.warning(
                            "TTS provider=%s status error %s (model=%s): %s",
                            self.provider_name,
                            resp.status_code,
                            self.model_name,
                            detail,
                        )

                    if resp.status_code in (401, 403):
                        _log_status_warning()
                        raise TTSApiError(
                            f"{self.provider_name} TTS authentication failed "
                            f"(HTTP {resp.status_code}){suffix}"
                        )
                    if resp.status_code in TRANSIENT_HTTP_STATUS_CODES:
                        retry_after = parse_retry_after_seconds(resp.headers)
                        msg = (
                            f"{self.provider_name} TTS rate limit exceeded "
                            f"(HTTP {resp.status_code}){suffix}"
                            if resp.status_code == 429
                            else f"{self.provider_name} TTS API returned "
                            f"HTTP {resp.status_code}{suffix}"
                        )
                        raise TransientRetryError(
                            status_label=str(resp.status_code),
                            retry_after_sec=retry_after,
                            final_error=TTSApiError(msg),
                            log_warning_fn=_log_status_warning,
                        )
                    _log_status_warning()
                    raise TTSApiError(
                        f"{self.provider_name} TTS API returned HTTP {resp.status_code}{suffix}"
                    )

                return resp.content

            return run_with_transient_retry(
                service_label="TTS",
                provider_name=self.provider_name,
                max_attempts=self._max_attempts,
                attempt_fn=_invoke_once,
                sleep_fn=self._sleep_fn,
                jitter_fn=self._jitter_fn,
                logger=logger,
            )

        if self._client is not None:
            raw_bytes, attempts = _post_with_client(self._client)
        else:
            with httpx.Client(timeout=self._timeout_sec) as owned_client:
                raw_bytes, attempts = _post_with_client(owned_client)

        duration_sec, sample_rate = normalize_and_cache_audio(
            raw_bytes=raw_bytes,
            input_ext="mp3",
            dest_path=dest_path,
            timeout_sec=self._media_timeout_sec,
        )
        return TTSResult(
            audio_path=rel_key,
            duration_sec=duration_sec,
            sample_rate=sample_rate,
            provider=self.provider_name,
            cached=False,
            attempts=attempts,
        )
