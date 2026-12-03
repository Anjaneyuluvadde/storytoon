import uuid
from datetime import UTC, datetime, timedelta
from typing import cast

import jwt
from fastapi import HTTPException, Request
from pwdlib import PasswordHash
from pwdlib.hashers.argon2 import Argon2Hasher

from app.config import Settings
from app.db import get_session_factory
from app.models.user import User

_PASSWORD_HASHER = PasswordHash((Argon2Hasher(),))
# Precomputed Argon2id dummy hash so unknown-email login performs real constant-time work.
_DUMMY_ARGON2_HASH = _PASSWORD_HASHER.hash("storytoon-constant-time-dummy-password")


def normalize_email(email: str) -> str:
    """Normalize an email address to trimmed lowercase."""
    return email.strip().lower()


def hash_password(password: str) -> str:
    """Hash a plaintext password using Argon2 via pwdlib."""
    return _PASSWORD_HASHER.hash(password)


def verify_password_with_dummy(password: str, stored_hash: str | None) -> tuple[bool, str | None]:
    """Verify password in constant time even when stored_hash is None (missing user)."""
    if stored_hash is None:
        _PASSWORD_HASHER.verify(password, _DUMMY_ARGON2_HASH)
        return False, None
    return _PASSWORD_HASHER.verify_and_update(password, stored_hash)


def create_access_token(*, user_id: uuid.UUID, settings: Settings) -> str:
    """Create a short-lived signed JWT access token for user_id."""
    now = datetime.now(UTC)
    exp = now + timedelta(minutes=settings.jwt_expire_minutes)
    payload = {
        "sub": str(user_id),
        "type": "access",
        "iat": int(now.timestamp()),
        "exp": int(exp.timestamp()),
    }
    return jwt.encode(payload, settings.get_jwt_secret(), algorithm=settings.jwt_algorithm)


def decode_access_token(*, token: str, settings: Settings) -> uuid.UUID:
    """Validate and decode a signed JWT access token, returning the user UUID."""
    try:
        payload = jwt.decode(
            token,
            settings.get_jwt_secret(),
            algorithms=[settings.jwt_algorithm],
            options={"require": ["sub", "exp", "iat"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise HTTPException(
            status_code=401,
            detail={"code": "session_expired", "message": "Session expired. Please sign in again."},
        ) from exc
    except jwt.InvalidTokenError as exc:
        raise HTTPException(
            status_code=401,
            detail={"code": "invalid_session", "message": "Authentication required."},
        ) from exc

    if payload.get("type") != "access":
        raise HTTPException(
            status_code=401,
            detail={"code": "invalid_session", "message": "Authentication required."},
        )

    sub = payload.get("sub")
    if not isinstance(sub, str):
        raise HTTPException(
            status_code=401,
            detail={"code": "invalid_session", "message": "Authentication required."},
        )
    try:
        return uuid.UUID(sub)
    except ValueError as exc:
        raise HTTPException(
            status_code=401,
            detail={"code": "invalid_session", "message": "Authentication required."},
        ) from exc


def get_current_user(request: Request) -> User:
    """Authenticate the current user from the httpOnly JWT session cookie."""
    settings = cast(Settings, request.app.state.settings)
    token = request.cookies.get(settings.auth_cookie_name)
    if not token:
        raise HTTPException(
            status_code=401,
            detail={"code": "unauthenticated", "message": "Authentication required."},
        )

    user_id = decode_access_token(token=token, settings=settings)
    session_factory = get_session_factory(settings)
    with session_factory() as db:
        user = db.get(User, user_id)
        if user is None:
            raise HTTPException(
                status_code=401,
                detail={"code": "unauthenticated", "message": "Authentication required."},
            )
        return user
