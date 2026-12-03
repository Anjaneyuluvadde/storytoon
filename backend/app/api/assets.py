import re
from pathlib import Path
from typing import cast

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse

from app.config import Settings
from app.models.user import User
from app.schemas.assets import BackgroundResponse, CharacterResponse
from app.services.asset_library import (
    AssetLibrary,
    UnsafeAssetPathError,
    resolve_safe_asset_path,
)
from app.services.auth import get_current_user

router = APIRouter(tags=["assets"])
AUDIO_FILENAME_PATTERN = re.compile(r"^[0-9a-f]{64}\.wav$")
OUTPUT_FILENAME_PATTERN = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}_[0-9a-f]{16}\.mp4$"
)


def _get_library(request: Request) -> AssetLibrary:
    return cast(AssetLibrary, request.app.state.asset_library)


def _get_settings(request: Request) -> Settings:
    return cast(Settings, request.app.state.settings)


def _ensure_user_library(base_library: AssetLibrary, user: User) -> AssetLibrary:
    for_user = getattr(base_library, "for_user", None)
    if callable(for_user):
        return cast(AssetLibrary, for_user(user.id))
    return base_library


@router.get("/characters", response_model=list[CharacterResponse])
def list_characters(
    request: Request,
    current_user: User = Depends(get_current_user),
) -> list[CharacterResponse]:
    """List built-in and current-user custom characters."""
    return _ensure_user_library(_get_library(request), current_user).list_characters()


@router.get("/backgrounds", response_model=list[BackgroundResponse])
def list_backgrounds(
    request: Request,
    current_user: User = Depends(get_current_user),
) -> list[BackgroundResponse]:
    """List built-in and current-user custom backgrounds."""
    return _ensure_user_library(_get_library(request), current_user).list_backgrounds()


@router.get("/media/assets/{path:path}")
def get_asset_media(
    path: str,
    request: Request,
    current_user: User = Depends(get_current_user),
) -> FileResponse:
    """Serve static media from assets/, scoping custom/<user-uuid>/ strictly to its owner."""
    raw_path = request.scope.get("raw_path")
    if isinstance(raw_path, bytes):
        raw_text = raw_path.decode("utf-8", errors="ignore")
        if "%2e" in raw_text.lower() or ".." in raw_text or "\\" in raw_text:
            raise HTTPException(status_code=400, detail="Invalid asset path.")

    library = _get_library(request)
    try:
        resolved, posix_rel = resolve_safe_asset_path(library.assets_dir, path)
    except UnsafeAssetPathError as exc:
        raise HTTPException(status_code=400, detail="Invalid asset path.") from exc

    if posix_rel == "custom" or posix_rel.startswith("custom/"):
        parts = posix_rel.split("/")
        if len(parts) < 3 or parts[1] != str(current_user.id):
            raise HTTPException(status_code=404, detail="Asset not found.")

    if not resolved.is_file():
        raise HTTPException(status_code=404, detail="Asset not found.")

    return FileResponse(path=resolved)


def resolve_strict_storage_file(
    *,
    request: Request,
    settings: Settings,
    subdir: str,
    filename: str,
    pattern: re.Pattern[str],
    invalid_detail: str,
    missing_detail: str,
) -> Path:
    """Resolve a validated storage file inside storage/<subdir>/ without symlink escapes."""
    raw_path = request.scope.get("raw_path")
    if isinstance(raw_path, bytes):
        raw_text = raw_path.decode("utf-8", errors="ignore")
        if "%2e" in raw_text.lower() or ".." in raw_text or "\\" in raw_text:
            raise HTTPException(status_code=400, detail=invalid_detail)

    if not pattern.match(filename):
        raise HTTPException(status_code=400, detail=invalid_detail)

    target_dir = (settings.storage_dir / subdir).resolve()
    candidate = target_dir / filename
    if candidate.is_symlink():
        raise HTTPException(status_code=400, detail=invalid_detail)

    resolved = candidate.resolve()
    if resolved.parent != target_dir:
        raise HTTPException(status_code=400, detail=invalid_detail)

    if not resolved.is_file():
        raise HTTPException(status_code=404, detail=missing_detail)

    return resolved


def _require_dev_public_media(settings: Settings) -> None:
    if not (settings.enable_dev_public_media and settings.app_env == "development"):
        raise HTTPException(status_code=404, detail="Not found.")


@router.get("/media/storage/audio/{filename:path}")
def get_voiced_audio_media(filename: str, request: Request) -> FileResponse:
    """Dev-only legacy audio route (disabled by default; use /projects/{id}/media/audio/...)."""
    settings = _get_settings(request)
    _require_dev_public_media(settings)
    resolved = resolve_strict_storage_file(
        request=request,
        settings=settings,
        subdir="audio",
        filename=filename,
        pattern=AUDIO_FILENAME_PATTERN,
        invalid_detail="Invalid audio filename.",
        missing_detail="Audio file not found.",
    )
    return FileResponse(path=resolved, media_type="audio/wav")


@router.get("/media/storage/output/{filename:path}")
def get_rendered_output_media(filename: str, request: Request) -> FileResponse:
    """Dev-only legacy output route (disabled by default; use /projects/{id}/render/download)."""
    settings = _get_settings(request)
    _require_dev_public_media(settings)
    resolved = resolve_strict_storage_file(
        request=request,
        settings=settings,
        subdir="output",
        filename=filename,
        pattern=OUTPUT_FILENAME_PATTERN,
        invalid_detail="Invalid output video filename.",
        missing_detail="Rendered video not found.",
    )
    return FileResponse(path=resolved, media_type="video/mp4")
