import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.assets import router as assets_router
from app.api.auth import router as auth_router
from app.api.projects import router as projects_router
from app.config import Settings, get_settings
from app.db import get_session_factory
from app.health import HealthState, check_health
from app.services.asset_library import AssetLibrary
from app.services.http_retry import redact_secret
from app.services.rate_limit import SlidingWindowRateLimiter
from app.services.render_jobs import LocalThreadJobRunner, safe_recover_stale_renders

_STATE_CHANGING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})

_STATUS_CODE_MAP: dict[int, str] = {
    400: "bad_request",
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    409: "conflict",
    422: "validation_error",
    429: "rate_limited",
    502: "upstream_error",
    503: "service_unavailable",
}


class HealthResponse(BaseModel):
    """Response model for /health."""

    app: HealthState
    database: HealthState
    redis: HealthState


def _all_secrets(settings: Settings) -> list[str]:
    secrets = settings.llm_api_key_secrets() + settings.tts_api_key_secrets()
    if settings.jwt_secret_key is not None:
        jwt_val = settings.jwt_secret_key.get_secret_value().strip()
        if jwt_val:
            secrets.append(jwt_val)
    return secrets


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure the StoryToon FastAPI application."""
    resolved_settings = settings or get_settings()
    logging.basicConfig(
        level=getattr(logging, resolved_settings.log_level),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )

    @asynccontextmanager
    async def lifespan(app_instance: FastAPI) -> AsyncIterator[None]:
        app_instance.state.asset_library = AssetLibrary.load(resolved_settings.assets_dir)
        if getattr(app_instance.state, "render_job_runner", None) is None:
            app_instance.state.render_job_runner = LocalThreadJobRunner(
                settings=resolved_settings,
                session_factory=get_session_factory(resolved_settings),
            )
        safe_recover_stale_renders(app_instance.state.render_job_runner, resolved_settings)
        try:
            yield
        finally:
            runner = getattr(app_instance.state, "render_job_runner", None)
            if runner is not None:
                runner.shutdown()

    is_dev = resolved_settings.app_env == "development"
    application = FastAPI(
        title="StoryToon API",
        version="0.1.0",
        description="Backend API for converting scripts and characters into animated 2D MP4s.",
        openapi_url="/openapi.json" if is_dev else None,
        docs_url="/docs" if is_dev else None,
        redoc_url="/redoc" if is_dev else None,
        lifespan=lifespan,
    )
    application.state.settings = resolved_settings
    application.state.auth_rate_limiter = SlidingWindowRateLimiter(
        max_attempts=resolved_settings.auth_rate_limit_max_attempts,
        window_sec=resolved_settings.auth_rate_limit_window_sec,
    )

    @application.middleware("http")
    async def csrf_custom_header_middleware(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        if request.method.upper() in _STATE_CHANGING_METHODS:
            header_val = request.headers.get("x-requested-with", "").strip()
            if not header_val:
                return JSONResponse(
                    status_code=403,
                    content={
                        "error": {
                            "code": "csrf_header_required",
                            "message": "Missing required X-Requested-With header.",
                        }
                    },
                )
        return await call_next(request)

    cors_origins = resolved_settings.cors_origins_list()
    if cors_origins:
        application.add_middleware(
            CORSMiddleware,
            allow_origins=cors_origins,
            allow_credentials=True,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
            allow_headers=["Content-Type", "X-Requested-With"],
        )

    @application.exception_handler(StarletteHTTPException)
    async def http_exception_handler(
        _request: Request, exc: StarletteHTTPException
    ) -> JSONResponse:
        if (
            isinstance(exc.detail, dict)
            and "code" in exc.detail
            and "message" in exc.detail
        ):
            code = str(exc.detail["code"])
            raw_message = str(exc.detail["message"])
        else:
            code = _STATUS_CODE_MAP.get(exc.status_code, "http_error")
            raw_message = str(exc.detail) if exc.detail is not None else "Request failed."

        safe_message = redact_secret(raw_message, _all_secrets(resolved_settings))
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": {"code": code, "message": safe_message}},
            headers=exc.headers,
        )

    @application.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        parts: list[str] = []
        for err in exc.errors()[:5]:
            loc = ".".join(str(item) for item in err.get("loc", ()) if item != "body")
            msg = str(err.get("msg", "Invalid input"))
            parts.append(f"{loc}: {msg}" if loc else msg)
        combined = "; ".join(parts) or "Validation failed."
        safe_message = redact_secret(combined, _all_secrets(resolved_settings))
        return JSONResponse(
            status_code=422,
            content={"error": {"code": "validation_error", "message": safe_message}},
        )

    @application.exception_handler(Exception)
    async def unhandled_exception_handler(
        request: Request, _exc: Exception
    ) -> JSONResponse:
        logger = logging.getLogger("storytoon.api")
        logger.exception("Unhandled server error on %s %s", request.method, request.url.path)
        return JSONResponse(
            status_code=500,
            content={
                "error": {
                    "code": "internal_error",
                    "message": "Internal server error.",
                }
            },
        )

    @application.get("/health", response_model=HealthResponse, tags=["health"])
    async def health() -> HealthResponse:
        """Report app, database, and Redis readiness without crashing when deps are down."""
        return HealthResponse(**check_health(resolved_settings))

    application.include_router(auth_router)
    application.include_router(assets_router)
    application.include_router(projects_router)

    return application


app = create_app()
