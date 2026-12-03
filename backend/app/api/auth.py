from collections.abc import Iterator
from typing import cast

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import Settings
from app.db import get_db_session
from app.models.user import User
from app.schemas.auth import LoginRequest, LogoutResponse, RegisterRequest, UserResponse
from app.services.auth import (
    create_access_token,
    get_current_user,
    hash_password,
    verify_password_with_dummy,
)
from app.services.rate_limit import SlidingWindowRateLimiter

router = APIRouter(prefix="/auth", tags=["auth"])


def _get_settings(request: Request) -> Settings:
    return cast(Settings, request.app.state.settings)


def _get_db(request: Request) -> Iterator[Session]:
    yield from get_db_session(_get_settings(request))


def _get_rate_limiter(request: Request) -> SlidingWindowRateLimiter:
    return cast(SlidingWindowRateLimiter, request.app.state.auth_rate_limiter)


def _client_ip(request: Request) -> str:
    if request.client is not None and request.client.host:
        return request.client.host
    return "unknown"


def _enforce_auth_rate_limit(request: Request, bucket: str) -> None:
    limiter = _get_rate_limiter(request)
    key = f"{bucket}:{_client_ip(request)}"
    allowed, retry_after = limiter.check_and_record(key)
    if not allowed:
        raise HTTPException(
            status_code=429,
            detail={
                "code": "rate_limited",
                "message": "Too many authentication attempts. Please try again later.",
            },
            headers={"Retry-After": str(retry_after)},
        )


def _set_session_cookie(response: Response, *, token: str, settings: Settings) -> None:
    response.set_cookie(
        key=settings.auth_cookie_name,
        value=token,
        max_age=settings.jwt_expire_minutes * 60,
        path="/",
        httponly=True,
        samesite="lax",
        secure=settings.auth_cookie_secure,
    )


@router.post("/register", response_model=UserResponse, status_code=201)
def register(
    payload: RegisterRequest,
    request: Request,
    response: Response,
    db: Session = Depends(_get_db),
) -> UserResponse:
    """Register a new user account, hash password with Argon2, and set session cookie."""
    _enforce_auth_rate_limit(request, "register")
    settings = _get_settings(request)

    existing = db.scalar(select(User).where(User.email == payload.email))
    if existing is not None:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "email_already_registered",
                "message": "An account with this email already exists.",
            },
        )

    user = User(
        email=payload.email,
        password_hash=hash_password(payload.password),
    )
    db.add(user)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail={
                "code": "email_already_registered",
                "message": "An account with this email already exists.",
            },
        ) from exc
    db.refresh(user)

    token = create_access_token(user_id=user.id, settings=settings)
    _set_session_cookie(response, token=token, settings=settings)
    return UserResponse.model_validate(user)


@router.post("/login", response_model=UserResponse)
def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    db: Session = Depends(_get_db),
) -> UserResponse:
    """Authenticate an existing user with constant-time Argon2 verification."""
    _enforce_auth_rate_limit(request, "login")
    settings = _get_settings(request)

    user = db.scalar(select(User).where(User.email == payload.email))
    valid, updated_hash = verify_password_with_dummy(
        payload.password,
        user.password_hash if user is not None else None,
    )
    if not valid or user is None:
        raise HTTPException(
            status_code=401,
            detail={"code": "invalid_credentials", "message": "Invalid email or password."},
        )

    if updated_hash is not None:
        user.password_hash = updated_hash
        db.commit()
        db.refresh(user)

    token = create_access_token(user_id=user.id, settings=settings)
    _set_session_cookie(response, token=token, settings=settings)
    return UserResponse.model_validate(user)


@router.post("/logout", response_model=LogoutResponse)
def logout(request: Request, response: Response) -> LogoutResponse:
    """Clear the authentication cookie."""
    settings = _get_settings(request)
    response.delete_cookie(
        key=settings.auth_cookie_name,
        path="/",
        httponly=True,
        samesite="lax",
        secure=settings.auth_cookie_secure,
    )
    return LogoutResponse(ok=True)


@router.get("/me", response_model=UserResponse)
def me(current_user: User = Depends(get_current_user)) -> UserResponse:
    """Return the currently authenticated user."""
    return UserResponse.model_validate(current_user)
