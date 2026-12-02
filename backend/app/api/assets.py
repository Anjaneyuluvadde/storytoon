from typing import cast

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse

from app.schemas.assets import BackgroundResponse, CharacterResponse
from app.services.asset_library import (
    AssetLibrary,
    UnsafeAssetPathError,
    resolve_safe_asset_path,
)

router = APIRouter(tags=["assets"])


def _get_library(request: Request) -> AssetLibrary:
    return cast(AssetLibrary, request.app.state.asset_library)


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
