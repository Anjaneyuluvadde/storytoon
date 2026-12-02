import logging

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.config import Settings, get_settings
from app.health import HealthState, check_health


class HealthResponse(BaseModel):
    """Response model for /health."""

    app: HealthState
    database: HealthState
    redis: HealthState


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure the StoryToon FastAPI application."""
    resolved_settings = settings or get_settings()
    logging.basicConfig(
        level=getattr(logging, resolved_settings.log_level),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )

    application = FastAPI(
        title="StoryToon API",
        version="0.1.0",
        description="Backend API for converting scripts and characters into animated 2D MP4s.",
    )

    cors_origins = resolved_settings.cors_origins_list()
    if cors_origins:
        application.add_middleware(
            CORSMiddleware,
            allow_origins=cors_origins,
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
        )

    @application.exception_handler(Exception)
    async def unhandled_exception_handler(
        request: Request, exc: Exception
    ) -> JSONResponse:
        logger = logging.getLogger("storytoon.api")
        logger.exception("Unhandled server error on %s %s", request.method, request.url.path)
        return JSONResponse(
            status_code=500,
            content={"detail": "Internal server error"},
        )

    @application.get("/health", response_model=HealthResponse, tags=["health"])
    async def health() -> HealthResponse:
        """Report app, database, and Redis readiness without crashing when deps are down."""
        return HealthResponse(**check_health(resolved_settings))

    return application


app = create_app()
