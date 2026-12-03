import re
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, ValidationError, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_GEMINI_MODEL = "gemini-3.8-flash"
DEFAULT_ANTHROPIC_MODEL = "claude-sonnet-5-5"
AZURE_REGION_PATTERN = re.compile(r"^[a-z0-9-]+$")
VOICE_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,128}$")


class ConfigurationError(RuntimeError):
    """Raised when required application configuration is missing or invalid."""


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=(".env", str(REPO_ROOT / ".env")),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: Literal["development", "staging", "production", "test"] = "development"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    backend_cors_origins: str = "http://localhost:3000"

    assets_dir: Path = Field(default_factory=lambda: REPO_ROOT / "assets")
    storage_dir: Path = Field(default_factory=lambda: REPO_ROOT / "storage")
    video_fps: int = Field(default=30, ge=1, le=120)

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
            return (Path.cwd() / path).resolve()
        return path.resolve()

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
            return Settings(_env_file=env_file)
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
