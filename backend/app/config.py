from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, ValidationError, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]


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

    anthropic_api_key: SecretStr | None = None
    anthropic_model: str = "claude-sonnet-4-20250514"

    elevenlabs_api_key: SecretStr | None = None
    azure_speech_key: SecretStr | None = None
    azure_speech_region: str = "centralindia"

    database_url: str = Field(...)
    redis_url: str | None = None

    @field_validator("assets_dir", "storage_dir", mode="before")
    @classmethod
    def _resolve_directory(cls, value: str | Path) -> Path:
        path = Path(value)
        if not path.is_absolute():
            return (Path.cwd() / path).resolve()
        return path.resolve()

    @field_validator("anthropic_model", "azure_speech_region", "database_url")
    @classmethod
    def _require_non_empty(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Configuration string must not be empty.")
        return stripped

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
