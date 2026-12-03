import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.api.assets import router as assets_router
from app.api.projects import router as projects_router
from app.config import Settings, get_settings
from app.db import get_session_factory
from app.health import HealthState, check_health
from app.services.asset_library import AssetLibrary
from app.services.render_jobs import LocalThreadJobRunner, safe_recover_stale_renders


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

    application = FastAPI(
        title="StoryToon API",
        version="0.1.0",
        description="Backend API for converting scripts and characters into animated 2D MP4s.",
        lifespan=lifespan,
    )
    application.state.settings = resolved_settings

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

    application.include_router(assets_router)
    application.include_router(projects_router)

    return application


app = create_app()
