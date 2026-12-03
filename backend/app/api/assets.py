import re
from typing import cast

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse

from app.config import Settings
from app.schemas.assets import BackgroundResponse, CharacterResponse
from app.services.asset_library import (
    AssetLibrary,
    UnsafeAssetPathError,
    resolve_safe_asset_path,
)

router = APIRouter(tags=["assets"])
AUDIO_FILENAME_PATTERN = re.compile(r"^[0-9a-f]{64}\.wav$")


def _get_library(request: Request) -> AssetLibrary:
    return cast(AssetLibrary, request.app.state.asset_library)


def _get_settings(request: Request) -> Settings:
    return cast(Settings, request.app.state.settings)


@router.get("/characters", response_model=list[CharacterResponse])
async def list_characters(request: Request) -> list[CharacterResponse]:
    """List all validated characters from the asset library."""
    return _get_library(request).list_characters()


@router.get("/backgrounds", response_model=list[BackgroundResponse])
async def list_backgrounds(request: Request) -> list[BackgroundResponse]:
    """List all validated backgrounds from the asset library."""
    return _get_library(request).list_backgrounds()


@router.get("/media/assets/{path:path}")
async def get_asset_media(path: str, request: Request) -> FileResponse:
    """Serve static media strictly from assets/, rejecting traversal and escapes."""
    raw_path = request.scope.get("raw_path")
    if isinstance(raw_path, bytes):
        raw_text = raw_path.decode("utf-8", errors="ignore")
        if "%2e" in raw_text.lower() or ".." in raw_text or "\\" in raw_text:
            raise HTTPException(status_code=400, detail="Invalid asset path.")

    library = _get_library(request)
    try:
        resolved, _ = resolve_safe_asset_path(library.assets_dir, path)
    except UnsafeAssetPathError as exc:
        raise HTTPException(status_code=400, detail="Invalid asset path.") from exc

    if not resolved.is_file():
        raise HTTPException(status_code=404, detail="Asset not found.")

    return FileResponse(path=resolved)


@router.get("/media/storage/audio/{filename:path}")
async def get_voiced_audio_media(filename: str, request: Request) -> FileResponse:
    """Serve normalized voiced WAV files strictly matching [0-9a-f]{64}.wav."""
    raw_path = request.scope.get("raw_path")
    if isinstance(raw_path, bytes):
        raw_text = raw_path.decode("utf-8", errors="ignore")
        if "%2e" in raw_text.lower() or ".." in raw_text or "\\" in raw_text:
            raise HTTPException(status_code=400, detail="Invalid audio filename.")

    if not AUDIO_FILENAME_PATTERN.match(filename):
        raise HTTPException(status_code=400, detail="Invalid audio filename.")

    settings = _get_settings(request)
    audio_dir = (settings.storage_dir / "audio").resolve()
    candidate = audio_dir / filename
    if candidate.is_symlink():
        raise HTTPException(status_code=400, detail="Invalid audio filename.")

    resolved = candidate.resolve()
    if resolved.parent != audio_dir:
        raise HTTPException(status_code=400, detail="Invalid audio filename.")

    if not resolved.is_file():
        raise HTTPException(status_code=404, detail="Audio file not found.")

    return FileResponse(path=resolved, media_type="audio/wav")
