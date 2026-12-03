import re
import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

_EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _validate_and_normalize_email(value: str) -> str:
    cleaned = value.strip().lower()
    if len(cleaned) > 254 or not _EMAIL_PATTERN.match(cleaned):
        raise ValueError("Invalid email address format.")
    return cleaned


class ErrorBody(BaseModel):
    """Consistent structured error payload."""

    code: str
    message: str


class ErrorEnvelope(BaseModel):
    """Top-level error response envelope."""

    error: ErrorBody


class RegisterRequest(BaseModel):
    """User registration payload."""

    model_config = ConfigDict(extra="forbid")

    email: str = Field(..., min_length=3, max_length=254)
    password: str = Field(..., min_length=8, max_length=128)

    @field_validator("email")
    @classmethod
    def _normalize_email(cls, value: str) -> str:
        return _validate_and_normalize_email(value)


class LoginRequest(BaseModel):
    """User login payload."""

    model_config = ConfigDict(extra="forbid")

    email: str = Field(..., min_length=3, max_length=254)
    password: str = Field(..., min_length=1, max_length=128)

    @field_validator("email")
    @classmethod
    def _normalize_email(cls, value: str) -> str:
        return _validate_and_normalize_email(value)


class UserResponse(BaseModel):
    """Public representation of an authenticated user (never exposes password_hash)."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    created_at: datetime


class LogoutResponse(BaseModel):
    """Response returned on logout."""

    ok: bool = True
