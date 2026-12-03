import logging
import re
from collections.abc import Callable
from pathlib import Path
from xml.sax.saxutils import escape as xml_escape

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
    validate_azure_region,
    validate_voice_id,
)

logger = logging.getLogger("storytoon.tts.azure")

AZURE_OUTPUT_FORMAT = "riff-44100hz-16bit-mono-pcm"
_VOICE_LOCALE_PREFIX_PATTERN = re.compile(r"^([a-z]{2}-[A-Z]{2})-")


def _resolve_ssml_lang(voice: str, language: TTSLanguage) -> str:
    match = _VOICE_LOCALE_PREFIX_PATTERN.match(voice)
    if match:
        return match.group(1)
    return "hi-IN" if language == "hi" else "en-US"


def _extract_azure_error_detail(
    response: httpx.Response, api_key_secret: str
) -> str:
    error_type: str | None = response.reason_phrase or None
    error_msg: str | None = None

    try:
        payload = response.json()
    except ValueError:
        payload = None

    if isinstance(payload, dict):
        err_obj = payload.get("error")
        if isinstance(err_obj, dict):
            raw_type = err_obj.get("code") or err_obj.get("status")
            if isinstance(raw_type, str) and raw_type.strip():
                error_type = raw_type.strip()
            if isinstance(err_obj.get("message"), str) and err_obj["message"].strip():
                error_msg = err_obj["message"].strip()
        elif isinstance(payload.get("message"), str) and payload["message"].strip():
            error_msg = payload["message"].strip()

    if error_msg is None and response.text.strip():
        error_msg = response.text.strip()

    return format_error_detail(
        error_type=error_type,
        error_message=error_msg,
        api_key_secret=api_key_secret,
    )


class AzureTTSProvider:
    """TTSProvider backed by Azure AI Speech REST API (/cognitiveservices/v1)."""

    provider_name = "azure"
    model_name = "azure-neural-tts"
    output_format = AZURE_OUTPUT_FORMAT

    def __init__(
        self,
        *,
        api_key: str,
        region: str,
        storage_dir: Path,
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
                "AZURE_SPEECH_KEY is missing or empty. Set AZURE_SPEECH_KEY in .env."
            )
        self._region = validate_azure_region(region)
        self._api_key = cleaned_key
        self._audio_dir = storage_dir / "audio"
        self._timeout_sec = timeout_sec
        self._media_timeout_sec = media_timeout_sec
        self._max_attempts = max(1, max_attempts)
        self._client = client
        self._sleep_fn = sleep_fn
        self._jitter_fn = jitter_fn

    def build_ssml(self, *, text: str, voice: str, language: TTSLanguage) -> str:
        """Build validated, XML-escaped SSML payload."""
        valid_voice = validate_voice_id(voice)
        xml_lang = _resolve_ssml_lang(valid_voice, language)
        escaped_text = xml_escape(text, {"'": "&apos;", '"': "&quot;"})
        return (
            "<speak version='1.0' xmlns='http://www.w3.org/2001/10/synthesis' "
            f"xml:lang='{xml_lang}'>"
            f"<voice name='{valid_voice}'>{escaped_text}</voice>"
            "</speak>"
        )

    def synthesize(
        self,
        text: str,
        voice: str,
        language: TTSLanguage,
    ) -> TTSResult:
        """Synthesize via Azure Neural TTS REST API, normalize to 44.1kHz mono WAV, and cache."""
        clean_text = text.strip()
        if not clean_text:
            raise TTSConfigError("Dialogue text must not be empty for TTS synthesis.")
        valid_voice = validate_voice_id(voice)

        digest = compute_tts_cache_key(
            provider=self.provider_name,
            model=f"{self.model_name}:{self._region}",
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

        url = f"https://{self._region}.tts.speech.microsoft.com/cognitiveservices/v1"
        headers = {
            "Ocp-Apim-Subscription-Key": self._api_key,
            "Content-Type": "application/ssml+xml",
            "X-Microsoft-OutputFormat": self.output_format,
            "User-Agent": "StoryToon",
        }
        ssml = self.build_ssml(text=clean_text, voice=valid_voice, language=language)

        def _post_with_client(http_client: httpx.Client) -> tuple[bytes, int]:
            def _invoke_once() -> bytes:
                try:
                    resp = http_client.post(
                        url,
                        headers=headers,
                        content=ssml.encode("utf-8"),
                    )
                except httpx.TimeoutException as exc:
                    raise TransientRetryError(
                        status_label="timeout",
                        retry_after_sec=None,
                        final_error=TTSApiError(
                            f"{self.provider_name} TTS API request timed out."
                        ),
                        log_warning_fn=lambda: logger.warning(
                            "TTS provider=%s request timed out (region=%s).",
                            self.provider_name,
                            self._region,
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
                            "TTS provider=%s connection error (region=%s): %s",
                            self.provider_name,
                            self._region,
                            safe_detail,
                        ),
                    ) from exc

                if resp.status_code >= 400:
                    detail = _extract_azure_error_detail(resp, self._api_key)
                    suffix = f": {detail}" if detail else "."

                    def _log_status_warning() -> None:
                        logger.warning(
                            "TTS provider=%s status error %s (region=%s): %s",
                            self.provider_name,
                            resp.status_code,
                            self._region,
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
            attempts=attempts,
        )
