import re
import secrets
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import (
    Field,
    PrivateAttr,
    SecretStr,
    ValidationError,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_GEMINI_MODEL = "gemini-3.8-flash"
DEFAULT_ANTHROPIC_MODEL = "claude-sonnet-5-5"
AZURE_REGION_PATTERN = re.compile(r"^[a-z0-9-]+$")
VOICE_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
ALLOWED_VIDEO_FPS = frozenset({24, 25, 30, 50, 60})


class ConfigurationError(RuntimeError):
    """Raised when required application configuration is missing or invalid."""


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=str(REPO_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: Literal["development", "staging", "production", "test"] = "development"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    backend_cors_origins: str = "http://localhost:3000"
    enable_dev_public_media: bool = False

    jwt_secret_key: SecretStr | None = None
    jwt_algorithm: Literal["HS256"] = "HS256"
    jwt_expire_minutes: int = Field(default=30, ge=1, le=1440)
    auth_cookie_name: str = Field(default="storytoon_session", min_length=1, max_length=64)
    auth_cookie_secure: bool = False
    auth_rate_limit_max_attempts: int = Field(default=10, ge=1, le=1000)
    auth_rate_limit_window_sec: int = Field(default=60, ge=1, le=3600)

    job_runner: Literal["local", "celery"] = "local"

    max_character_upload_bytes: int = Field(default=5 * 1024 * 1024, ge=1024, le=50 * 1024 * 1024)
    max_background_upload_bytes: int = Field(
        default=15 * 1024 * 1024, ge=1024, le=100 * 1024 * 1024
    )
    max_upload_image_pixels: int = Field(default=16_777_216, ge=1024, le=100_000_000)
    user_max_custom_assets_files: int = Field(default=200, ge=1, le=10_000)
    user_max_custom_assets_mb: int = Field(default=100, ge=1, le=10_000)

    _ephemeral_dev_jwt_secret: str = PrivateAttr(
        default_factory=lambda: secrets.token_urlsafe(48)
    )

    assets_dir: Path = Field(default_factory=lambda: REPO_ROOT / "assets")
    storage_dir: Path = Field(default_factory=lambda: REPO_ROOT / "storage")
    video_fps: int = 30
    video_width: int = Field(default=1920, ge=320, le=7680)
    video_height: int = Field(default=1080, ge=240, le=4320)
    scene_start_pad_sec: float = Field(default=0.5, ge=0.0, le=10.0)
    line_gap_sec: float = Field(default=0.4, ge=0.0, le=10.0)
    scene_end_pad_sec: float = Field(default=0.7, ge=0.0, le=10.0)
    max_video_minutes: int = Field(default=30, ge=1, le=240)
    max_scenes: int = Field(default=200, ge=1, le=5000)
    max_lines_per_scene: int = Field(default=100, ge=1, le=1000)

    max_render_workers: int = Field(default=1, ge=1)
    render_concurrency: int = Field(default=1, ge=1)
    render_cooldown_sec: float = Field(default=5.0, ge=0.0, le=60.0)
    scene_cache_max_mb: int = Field(default=2048, ge=16, le=65536)
    min_free_disk_mb: int = Field(default=1024, ge=64, le=1048576)
    output_retention_per_project: int = Field(default=5, ge=1, le=100)
    render_scene_timeout_sec: int = Field(default=180, ge=30, le=3600)
    render_stale_timeout_sec: int = Field(default=3600, ge=60, le=86400)

    llm_provider: Literal["anthropic", "gemini"] = "gemini"
    llm_model: str = DEFAULT_GEMINI_MODEL
    llm_max_output_tokens: int = Field(default=16000, ge=1, le=200000)
    llm_thinking_level: Literal["low", "medium", "high"] = "low"
    llm_transient_max_attempts: int = Field(default=3, ge=1, le=10)
    gemini_api_key: SecretStr | None = None
    anthropic_api_key: SecretStr | None = None
    max_script_words: int = Field(default=20000, ge=1, le=200000)
    analyzer_timeout_sec: float = Field(default=60.0, gt=0.0, le=600.0)
    analyzing_stale_timeout_sec: int = Field(default=300, ge=1, le=86400)

    tts_provider: Literal["fake", "elevenlabs", "azure"] = "fake"
    elevenlabs_model_id: str = "eleven_multilingual_v2"
    tts_timeout_sec: float = Field(default=30.0, gt=0.0, le=300.0)
    tts_transient_max_attempts: int = Field(default=3, ge=1, le=10)
    max_tts_characters_per_project: int = Field(default=20000, ge=1, le=200000)
    voicing_stale_timeout_sec: int = Field(default=300, ge=1, le=86400)
    elevenlabs_api_key: SecretStr | None = None
    azure_speech_key: SecretStr | None = None
    azure_speech_region: str = "centralindia"

    narrator_voice_elevenlabs_hi: str = "narrator-elevenlabs-hi"
    narrator_voice_elevenlabs_en: str = "narrator-elevenlabs-en"
    narrator_voice_azure_hi: str = "hi-IN-MadhurNeural"
    narrator_voice_azure_en: str = "en-IN-NeerjaNeural"

    database_url: str = Field(...)
    redis_url: str | None = None

    @field_validator("assets_dir", "storage_dir", mode="before")
    @classmethod
    def _resolve_directory(cls, value: str | Path) -> Path:
        path = Path(value)
        if not path.is_absolute():
            return (REPO_ROOT / path).resolve()
        return path.resolve()

    @field_validator("max_render_workers", "render_concurrency")
    @classmethod
    def _cap_render_parallelism(cls, value: int) -> int:
        return min(2, value)

    @field_validator("video_fps")
    @classmethod
    def _validate_video_fps(cls, value: int) -> int:
        if value not in ALLOWED_VIDEO_FPS:
            allowed = ", ".join(str(fps) for fps in sorted(ALLOWED_VIDEO_FPS))
            raise ValueError(f"VIDEO_FPS must be one of: {allowed}.")
        return value

    @field_validator(
        "llm_model",
        "elevenlabs_model_id",
        "database_url",
    )
    @classmethod
    def _require_non_empty(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Configuration string must not be empty.")
        return stripped

    @field_validator("azure_speech_region")
    @classmethod
    def _validate_azure_region(cls, value: str) -> str:
        stripped = value.strip()
        if not AZURE_REGION_PATTERN.match(stripped):
            raise ValueError(
                "AZURE_SPEECH_REGION must match ^[a-z0-9-]+$ (lowercase letters, digits, hyphens)."
            )
        return stripped

    @field_validator(
        "narrator_voice_elevenlabs_hi",
        "narrator_voice_elevenlabs_en",
        "narrator_voice_azure_hi",
        "narrator_voice_azure_en",
    )
    @classmethod
    def _validate_narrator_voice_id(cls, value: str) -> str:
        stripped = value.strip()
        if not VOICE_ID_PATTERN.match(stripped):
            raise ValueError(
                "Voice ID must match ^[A-Za-z0-9_-]{1,128}$ "
                "(letters, digits, hyphens, underscores)."
            )
        return stripped

    @model_validator(mode="after")
    def _default_model_for_provider(self) -> "Settings":
        if "llm_model" not in self.model_fields_set:
            self.llm_model = (
                DEFAULT_GEMINI_MODEL if self.llm_provider == "gemini" else DEFAULT_ANTHROPIC_MODEL
            )
        return self

    @model_validator(mode="after")
    def _validate_security_posture(self) -> "Settings":
        if "*" in self.cors_origins_list():
            raise ValueError(
                "BACKEND_CORS_ORIGINS must not contain '*' when credentials are enabled."
            )

        if self.job_runner == "celery" and (not self.redis_url or not self.redis_url.strip()):
            raise ValueError("REDIS_URL is required when JOB_RUNNER=celery.")

        if self.app_env in ("production", "staging"):
            if self.enable_dev_public_media:
                raise ValueError("ENABLE_DEV_PUBLIC_MEDIA must be false in staging/production.")
            raw_secret = (
                self.jwt_secret_key.get_secret_value().strip()
                if self.jwt_secret_key is not None
                else ""
            )
            weak_markers = (
                "changeme",
                "secret",
                "password",
                "storytoon",
                "dev-secret",
                "dev-only",
                "default",
                "example",
                "test-secret",
            )
            lowered = raw_secret.lower()
            if (
                len(raw_secret) < 32
                or len(set(raw_secret)) < 8
                or any(marker in lowered for marker in weak_markers)
            ):
                raise ValueError(
                    "JWT_SECRET_KEY must be set to a strong random secret (>= 32 chars, "
                    "non-placeholder) in staging/production."
                )
        return self

    def get_jwt_secret(self) -> str:
        """Return configured JWT signing secret (or ephemeral dev/test secret if unset)."""
        if self.jwt_secret_key is not None:
            val = self.jwt_secret_key.get_secret_value().strip()
            if val:
                return val
        if self.app_env in ("development", "test"):
            return self._ephemeral_dev_jwt_secret
        raise ConfigurationError("JWT_SECRET_KEY is required in non-development environments.")

    @field_validator("redis_url", mode="before")
    @classmethod
    def _normalize_optional_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        return stripped or None

    def cors_origins_list(self) -> list[str]:
        """Parse comma-separated CORS origins into a non-empty validated list."""
        return [
            origin.strip()
            for origin in self.backend_cors_origins.split(",")
            if origin.strip()
        ]

    def llm_api_key_secrets(self) -> list[str]:
        """Return non-empty configured LLM API key secrets for redaction."""
        secrets: list[str] = []
        for candidate in (self.gemini_api_key, self.anthropic_api_key):
            if candidate is not None:
                val = candidate.get_secret_value().strip()
                if val:
                    secrets.append(val)
        return secrets

    def tts_api_key_secrets(self) -> list[str]:
        """Return non-empty configured TTS API key secrets for redaction."""
        secrets: list[str] = []
        for candidate in (self.elevenlabs_api_key, self.azure_speech_key):
            if candidate is not None:
                val = candidate.get_secret_value().strip()
                if val:
                    secrets.append(val)
        return secrets

    def get_narrator_voice(
        self,
        provider: Literal["elevenlabs", "azure"],
        language: Literal["hi", "en"],
    ) -> str:
        """Return configured narrator voice ID for a TTS provider and language."""
        mapping: dict[tuple[str, str], str] = {
            ("elevenlabs", "hi"): self.narrator_voice_elevenlabs_hi,
            ("elevenlabs", "en"): self.narrator_voice_elevenlabs_en,
            ("azure", "hi"): self.narrator_voice_azure_hi,
            ("azure", "en"): self.narrator_voice_azure_en,
        }
        return mapping[(provider, language)]


def load_settings(env_file: str | Path | None = None) -> Settings:
    """Load and validate settings, failing fast with a clear message on errors."""
    try:
        if env_file is not None:
            resolved_env = Path(env_file)
            if not resolved_env.is_absolute():
                resolved_env = (REPO_ROOT / resolved_env).resolve()
            return Settings(_env_file=resolved_env)
        return Settings()
    except ValidationError as exc:
        fields: list[str] = []
        for error in exc.errors():
            loc = ".".join(str(part) for part in error.get("loc", ()))
            env_name = loc.upper() if loc else "UNKNOWN"
            fields.append(f"{env_name} ({error.get('msg', 'invalid')})")
        joined = ", ".join(fields)
        raise ConfigurationError(
            f"Missing or invalid required environment variable(s): {joined}. "
            "Copy .env.example to .env or set them in the environment."
        ) from exc


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings."""
    return load_settings()
