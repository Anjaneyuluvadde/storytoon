import json
import uuid
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from urllib.parse import unquote

from PIL import Image, UnidentifiedImageError
from pydantic import ValidationError

from app.schemas.assets import (
    BackgroundManifestItem,
    BackgroundResponse,
    CharacterManifest,
    CharacterResponse,
    MusicManifestItem,
    SfxManifestItem,
)

FOOT_ANCHOR_TOLERANCE_PX = 2
MIN_BACKGROUND_WIDTH = 1920
MIN_BACKGROUND_HEIGHT = 1080


class AssetLibraryError(RuntimeError):
    """Raised when asset manifests or referenced asset files are invalid or missing."""


class UnsafeAssetPathError(ValueError):
    """Raised when a requested asset path attempts traversal or escapes assets/."""


def resolve_safe_asset_path(assets_root: Path, relative_path: str) -> tuple[Path, str]:
    """Validate a relative asset path, reject traversal/escapes, and return (Path, posix_rel)."""
    raw = relative_path.strip()
    decoded = unquote(raw)
    for candidate in (raw, decoded):
        if not candidate:
            raise UnsafeAssetPathError("Asset path must not be empty.")
        if "\x00" in candidate:
            raise UnsafeAssetPathError("Null byte in asset path.")
        if "\\" in candidate or candidate.startswith("/"):
            raise UnsafeAssetPathError(f"Unsafe asset path '{relative_path}'.")
        if len(candidate) >= 2 and candidate[1] == ":":
            raise UnsafeAssetPathError(f"Drive path not allowed: '{relative_path}'.")
        if "%2e" in candidate.lower():
            raise UnsafeAssetPathError(f"Encoded traversal segment in '{relative_path}'.")

    posix = PurePosixPath(decoded)
    if posix.is_absolute() or any(part in ("", ".", "..") for part in posix.parts):
        raise UnsafeAssetPathError(f"Invalid path segments in '{relative_path}'.")

    root_resolved = assets_root.resolve()
    candidate_path = root_resolved.joinpath(*posix.parts)

    # Check every existing parent component and the target itself for symlink escapes.
    resolved_target = candidate_path.resolve()
    if not resolved_target.is_relative_to(root_resolved):
        raise UnsafeAssetPathError(f"Path escapes assets directory: '{relative_path}'.")

    return resolved_target, posix.as_posix()


def _load_json_file(path: Path, context: str) -> object:
    if not path.is_file():
        raise AssetLibraryError(f"Missing manifest file for {context}: {path}")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise AssetLibraryError(f"Invalid JSON in {context} ({path}): {exc}") from exc


def _validate_png_rgba(path: Path, label: str) -> tuple[int, int, int | None]:
    """Validate that path is an RGBA PNG and return (width, height, lowest_opaque_row)."""
    try:
        with Image.open(path) as img:
            if img.format != "PNG":
                raise AssetLibraryError(f"Asset '{label}' must be a PNG file: {path.name}")
            rgba = img.convert("RGBA")
            width, height = rgba.size
            alpha = rgba.getchannel("A")
            bbox = alpha.getbbox()
            lowest_row = (bbox[3] - 1) if bbox is not None else None
            return width, height, lowest_row
    except (OSError, UnidentifiedImageError) as exc:
        raise AssetLibraryError(f"Unreadable image for '{label}' ({path.name}): {exc}") from exc


def _validate_background_png(path: Path, tag: str) -> tuple[int, int]:
    """Validate that background file is a readable PNG of at least 1920x1080."""
    try:
        with Image.open(path) as img:
            if img.format != "PNG":
                raise AssetLibraryError(f"Background '{tag}' must be a PNG file: {path.name}")
            width, height = img.size
            if width < MIN_BACKGROUND_WIDTH or height < MIN_BACKGROUND_HEIGHT:
                raise AssetLibraryError(
                    f"Background '{tag}' must be at least "
                    f"{MIN_BACKGROUND_WIDTH}x{MIN_BACKGROUND_HEIGHT}, got {width}x{height}."
                )
            return width, height
    except (OSError, UnidentifiedImageError) as exc:
        raise AssetLibraryError(
            f"Unreadable background image '{tag}' ({path.name}): {exc}"
        ) from exc


def _media_url(posix_rel: str) -> str:
    return f"/media/assets/{posix_rel}"


@dataclass(frozen=True)
class LoadedCharacter:
    """Validated character manifest plus relative URL mapping."""

    manifest: CharacterManifest
    response: CharacterResponse
    rel_prefix: str = ""


@dataclass(frozen=True)
class LoadedBackground:
    """Validated background manifest plus relative URL."""

    manifest: BackgroundManifestItem
    response: BackgroundResponse
    rel_prefix: str = ""


def validate_character_pose_metrics(
    *,
    char_id: str,
    pose_metrics: list[tuple[str, int, int, int | None]],
) -> tuple[int, int]:
    """Validate matching canvas dimensions, non-empty alpha, and foot-anchor tolerance."""
    if not pose_metrics:
        raise AssetLibraryError(f"Character '{char_id}' defines no poses.")

    canvas_size: tuple[int, int] | None = None
    foot_rows: list[tuple[str, int]] = []
    for pose_name, width, height, lowest_row in pose_metrics:
        if canvas_size is None:
            canvas_size = (width, height)
        elif (width, height) != canvas_size:
            raise AssetLibraryError(
                f"Character '{char_id}' pose '{pose_name}' size {width}x{height} "
                f"does not match canvas size {canvas_size[0]}x{canvas_size[1]}."
            )
        if lowest_row is None:
            raise AssetLibraryError(
                f"Character '{char_id}' pose '{pose_name}' has no opaque pixels."
            )
        foot_rows.append((pose_name, lowest_row))

    if canvas_size is None:
        raise AssetLibraryError(f"Character '{char_id}' defines no poses.")
    baseline_row = foot_rows[0][1]
    for pose_name, row in foot_rows[1:]:
        if abs(row - baseline_row) > FOOT_ANCHOR_TOLERANCE_PX:
            raise AssetLibraryError(
                f"Character '{char_id}' pose '{pose_name}' foot anchor row {row} "
                f"differs from '{foot_rows[0][0]}' row {baseline_row} by more than "
                f"{FOOT_ANCHOR_TOLERANCE_PX}px."
            )
    return canvas_size


class AssetLibrary:
    """Loads, validates, and serves metadata for the fixed StoryToon asset library."""

    def __init__(self, assets_dir: Path) -> None:
        self.assets_dir = assets_dir.resolve()
        self.characters: dict[str, LoadedCharacter] = {}
        self.backgrounds: dict[str, LoadedBackground] = {}
        self.sfx: dict[str, SfxManifestItem] = {}
        self.music: dict[str, MusicManifestItem] = {}

    @classmethod
    def load(cls, assets_dir: Path) -> "AssetLibrary":
        """Load and validate all manifests and referenced files under assets_dir."""
        library = cls(assets_dir)
        library._load_all()
        return library

    def for_user(self, user_id: uuid.UUID) -> "AssetLibrary":
        """Return an isolated view combining built-in assets with this user's custom assets."""
        scoped = AssetLibrary(self.assets_dir)
        scoped.characters = dict(self.characters)
        scoped.backgrounds = dict(self.backgrounds)
        scoped.sfx = self.sfx
        scoped.music = self.music

        rel_prefix = f"custom/{user_id}/"
        custom_root = self.assets_dir / "custom" / str(user_id)
        custom_chars_dir = custom_root / "characters"
        if custom_chars_dir.is_dir():
            for manifest_path in sorted(custom_chars_dir.glob("*/manifest.json")):
                loaded = scoped._load_character_manifest(manifest_path, rel_prefix=rel_prefix)
                if loaded.manifest.id in scoped.characters:
                    raise AssetLibraryError(
                        f"Duplicate custom character id: '{loaded.manifest.id}'"
                    )
                scoped.characters[loaded.manifest.id] = loaded

        custom_bg_manifest = custom_root / "backgrounds" / "manifest.json"
        if custom_bg_manifest.is_file():
            for bg_loaded in scoped._load_background_manifest(
                custom_bg_manifest,
                rel_prefix=rel_prefix,
                allow_empty=True,
            ):
                if bg_loaded.manifest.tag in scoped.backgrounds:
                    raise AssetLibraryError(
                        f"Duplicate custom background tag: '{bg_loaded.manifest.tag}'"
                    )
                scoped.backgrounds[bg_loaded.manifest.tag] = bg_loaded

        return scoped

    def _load_all(self) -> None:
        if not self.assets_dir.is_dir():
            raise AssetLibraryError(f"Assets directory does not exist: {self.assets_dir}")

        self._load_characters()
        self._load_backgrounds()
        self._load_sfx()
        self._load_music()

    def _resolve_existing_file(self, rel_from_assets: str, label: str) -> tuple[Path, str]:
        try:
            resolved, posix_rel = resolve_safe_asset_path(self.assets_dir, rel_from_assets)
        except UnsafeAssetPathError as exc:
            raise AssetLibraryError(f"Invalid path for {label}: {exc}") from exc
        if not resolved.is_file():
            raise AssetLibraryError(f"Missing asset file for {label}: {posix_rel}")
        return resolved, posix_rel

    def _load_characters(self) -> None:
        chars_dir = self.assets_dir / "characters"
        if not chars_dir.is_dir():
            raise AssetLibraryError(f"Missing characters directory: {chars_dir}")

        manifest_paths = sorted(chars_dir.glob("*/manifest.json"))
        if not manifest_paths:
            raise AssetLibraryError(f"No character manifests found under {chars_dir}")

        for manifest_path in manifest_paths:
            loaded = self._load_character_manifest(
                manifest_path,
                rel_prefix="",
                existing_ids=self.characters,
            )
            self.characters[loaded.manifest.id] = loaded

    def _load_character_manifest(
        self,
        manifest_path: Path,
        *,
        rel_prefix: str = "",
        existing_ids: dict[str, LoadedCharacter] | None = None,
    ) -> LoadedCharacter:
        folder_name = manifest_path.parent.name
        raw_data = _load_json_file(manifest_path, f"character '{folder_name}'")
        try:
            manifest = CharacterManifest.model_validate(raw_data)
        except ValidationError as exc:
            raise AssetLibraryError(
                f"Invalid character manifest in '{folder_name}': {exc}"
            ) from exc

        if existing_ids is not None and manifest.id in existing_ids:
            raise AssetLibraryError(f"Duplicate character id: '{manifest.id}'")
        if manifest.id != folder_name:
            raise AssetLibraryError(
                f"Character manifest id '{manifest.id}' must match folder '{folder_name}'."
            )
        if manifest.default_pose not in manifest.poses:
            raise AssetLibraryError(
                f"Character '{manifest.id}' default_pose '{manifest.default_pose}' "
                "is not defined in poses."
            )

        pose_metrics: list[tuple[str, int, int, int | None]] = []
        pose_urls: dict[str, str] = {}
        expression_urls: dict[str, str] = {}

        for pose_name, rel_file in manifest.poses.items():
            rel_from_assets = f"{rel_prefix}characters/{folder_name}/{rel_file}"
            file_path, posix_rel = self._resolve_existing_file(
                rel_from_assets, f"character '{manifest.id}' pose '{pose_name}'"
            )
            width, height, lowest_row = _validate_png_rgba(
                file_path, f"{manifest.id}.poses.{pose_name}"
            )
            pose_metrics.append((pose_name, width, height, lowest_row))
            pose_urls[pose_name] = _media_url(posix_rel)

        canvas_size = validate_character_pose_metrics(
            char_id=manifest.id,
            pose_metrics=pose_metrics,
        )

        for expr_name, rel_file in manifest.expressions.items():
            rel_from_assets = f"{rel_prefix}characters/{folder_name}/{rel_file}"
            file_path, posix_rel = self._resolve_existing_file(
                rel_from_assets, f"character '{manifest.id}' expression '{expr_name}'"
            )
            width, height, _ = _validate_png_rgba(
                file_path, f"{manifest.id}.expressions.{expr_name}"
            )
            if (width, height) != canvas_size:
                raise AssetLibraryError(
                    f"Character '{manifest.id}' expression '{expr_name}' size "
                    f"{width}x{height} does not match pose canvas size "
                    f"{canvas_size[0]}x{canvas_size[1]}."
                )
            expression_urls[expr_name] = _media_url(posix_rel)

        mouth_open_url = self._validate_optional_overlay(
            manifest.id,
            folder_name,
            "mouth_open",
            manifest.mouth_open,
            canvas_size,
            rel_prefix=rel_prefix,
        )
        mouth_closed_url = self._validate_optional_overlay(
            manifest.id,
            folder_name,
            "mouth_closed",
            manifest.mouth_closed,
            canvas_size,
            rel_prefix=rel_prefix,
        )

        response = CharacterResponse(
            id=manifest.id,
            display_name=manifest.display_name,
            voices=manifest.voices,
            default_pose=manifest.default_pose,
            poses=pose_urls,
            expressions=expression_urls,
            mouth_open=mouth_open_url,
            mouth_closed=mouth_closed_url,
        )
        return LoadedCharacter(manifest=manifest, response=response, rel_prefix=rel_prefix)

    def _validate_optional_overlay(
        self,
        char_id: str,
        folder_name: str,
        layer_name: str,
        rel_file: str | None,
        canvas_size: tuple[int, int],
        *,
        rel_prefix: str = "",
    ) -> str | None:
        if rel_file is None:
            return None
        rel_from_assets = f"{rel_prefix}characters/{folder_name}/{rel_file}"
        file_path, posix_rel = self._resolve_existing_file(
            rel_from_assets, f"character '{char_id}' {layer_name}"
        )
        width, height, _ = _validate_png_rgba(file_path, f"{char_id}.{layer_name}")
        if (width, height) != canvas_size:
            raise AssetLibraryError(
                f"Character '{char_id}' {layer_name} size {width}x{height} "
                f"does not match pose canvas size {canvas_size[0]}x{canvas_size[1]}."
            )
        return _media_url(posix_rel)

    def _load_backgrounds(self) -> None:
        manifest_path = self.assets_dir / "backgrounds" / "manifest.json"
        for loaded in self._load_background_manifest(
            manifest_path, rel_prefix="", allow_empty=False
        ):
            if loaded.manifest.tag in self.backgrounds:
                raise AssetLibraryError(f"Duplicate background tag: '{loaded.manifest.tag}'")
            self.backgrounds[loaded.manifest.tag] = loaded

    def _load_background_manifest(
        self,
        manifest_path: Path,
        *,
        rel_prefix: str = "",
        allow_empty: bool = False,
    ) -> list[LoadedBackground]:
        raw_list = _load_json_file(manifest_path, "backgrounds")
        if not isinstance(raw_list, list) or (not raw_list and not allow_empty):
            raise AssetLibraryError("backgrounds/manifest.json must be a non-empty JSON list.")

        seen_tags: set[str] = set()
        loaded_items: list[LoadedBackground] = []
        for index, raw_item in enumerate(raw_list):
            try:
                item = BackgroundManifestItem.model_validate(raw_item)
            except ValidationError as exc:
                raise AssetLibraryError(
                    f"Invalid background entry at index {index}: {exc}"
                ) from exc

            if item.tag in seen_tags:
                raise AssetLibraryError(f"Duplicate background tag: '{item.tag}'")
            seen_tags.add(item.tag)

            file_path, posix_rel = self._resolve_existing_file(
                f"{rel_prefix}backgrounds/{item.file}", f"background '{item.tag}'"
            )
            _validate_background_png(file_path, item.tag)

            response = BackgroundResponse(
                tag=item.tag,
                description=item.description,
                time_of_day=item.time_of_day,
                indoor_outdoor=item.indoor_outdoor,
                url=_media_url(posix_rel),
            )
            loaded_items.append(
                LoadedBackground(manifest=item, response=response, rel_prefix=rel_prefix)
            )
        return loaded_items

    def _load_sfx(self) -> None:
        manifest_path = self.assets_dir / "sfx" / "manifest.json"
        raw_list = _load_json_file(manifest_path, "sfx")
        if not isinstance(raw_list, list):
            raise AssetLibraryError("sfx/manifest.json must be a JSON list.")

        for index, raw_item in enumerate(raw_list):
            try:
                item = SfxManifestItem.model_validate(raw_item)
            except ValidationError as exc:
                raise AssetLibraryError(f"Invalid sfx entry at index {index}: {exc}") from exc

            if item.tag in self.sfx:
                raise AssetLibraryError(f"Duplicate sfx tag: '{item.tag}'")

            file_path, _ = self._resolve_existing_file(f"sfx/{item.file}", f"sfx '{item.tag}'")
            if file_path.stat().st_size == 0:
                raise AssetLibraryError(f"SFX file for '{item.tag}' is empty: {item.file}")
            self.sfx[item.tag] = item

    def _load_music(self) -> None:
        manifest_path = self.assets_dir / "music" / "manifest.json"
        raw_list = _load_json_file(manifest_path, "music")
        if not isinstance(raw_list, list):
            raise AssetLibraryError("music/manifest.json must be a JSON list.")

        for index, raw_item in enumerate(raw_list):
            try:
                item = MusicManifestItem.model_validate(raw_item)
            except ValidationError as exc:
                raise AssetLibraryError(f"Invalid music entry at index {index}: {exc}") from exc

            if item.tag in self.music:
                raise AssetLibraryError(f"Duplicate music tag: '{item.tag}'")

            file_path, _ = self._resolve_existing_file(
                f"music/{item.file}", f"music '{item.tag}'"
            )
            if file_path.stat().st_size == 0:
                raise AssetLibraryError(f"Music file for '{item.tag}' is empty: {item.file}")
            self.music[item.tag] = item

    def list_characters(self) -> list[CharacterResponse]:
        """Return all characters ordered by ID with relative forward-slash URLs."""
        return [self.characters[key].response for key in sorted(self.characters)]

    def list_backgrounds(self) -> list[BackgroundResponse]:
        """Return all backgrounds ordered by tag with relative forward-slash URLs."""
        return [self.backgrounds[key].response for key in sorted(self.backgrounds)]

    def list_sfx(self) -> list[SfxManifestItem]:
        """Return all SFX manifest items ordered by tag."""
        return [self.sfx[key] for key in sorted(self.sfx)]

    def list_music(self) -> list[MusicManifestItem]:
        """Return all music manifest items ordered by tag."""
        return [self.music[key] for key in sorted(self.music)]

    def get_character(self, char_id: str) -> CharacterManifest | None:
        """Return validated character manifest for char_id, or None if unknown."""
        loaded = self.characters.get(char_id)
        return loaded.manifest if loaded is not None else None

    def has_character(self, char_id: str) -> bool:
        """Return True if char_id exists in the loaded asset library."""
        return char_id in self.characters

    def get_background(self, tag: str) -> BackgroundManifestItem | None:
        """Return validated background manifest item for tag, or None if unknown."""
        loaded = self.backgrounds.get(tag)
        return loaded.manifest if loaded is not None else None

    def has_background(self, tag: str) -> bool:
        """Return True if background tag exists in the loaded asset library."""
        return tag in self.backgrounds

    def has_sfx(self, tag: str) -> bool:
        """Return True if SFX tag exists in the loaded asset library."""
        return tag in self.sfx

    def has_music(self, tag: str) -> bool:
        """Return True if music tag exists in the loaded asset library."""
        return tag in self.music

    def get_background_asset_path(self, tag: str) -> str:
        """Return assets-relative forward-slash path for a validated background tag."""
        loaded = self.backgrounds.get(tag)
        if loaded is None:
            raise AssetLibraryError(f"Unknown background tag: '{tag}'.")
        return f"{loaded.rel_prefix}backgrounds/{loaded.manifest.file}"

    def get_sfx_asset_path(self, tag: str) -> str:
        """Return assets-relative forward-slash path for a validated SFX tag."""
        item = self.sfx.get(tag)
        if item is None:
            raise AssetLibraryError(f"Unknown sfx tag: '{tag}'.")
        return f"sfx/{item.file}"

    def get_music_asset_path(self, tag: str) -> str:
        """Return assets-relative forward-slash path for a validated music tag."""
        item = self.music.get(tag)
        if item is None:
            raise AssetLibraryError(f"Unknown music tag: '{tag}'.")
        return f"music/{item.file}"

    def get_character_pose_asset_path(self, char_id: str, pose: str) -> str:
        """Return assets-relative forward-slash path for a validated character pose."""
        loaded = self.characters.get(char_id)
        if loaded is None:
            raise AssetLibraryError(f"Unknown character id: '{char_id}'.")
        rel_file = loaded.manifest.poses.get(pose)
        if rel_file is None:
            raise AssetLibraryError(f"Character '{char_id}' has no pose '{pose}'.")
        return f"{loaded.rel_prefix}characters/{char_id}/{rel_file}"

    def get_character_expression_asset_path(self, char_id: str, expression: str) -> str:
        """Return assets-relative forward-slash path for a validated character expression."""
        loaded = self.characters.get(char_id)
        if loaded is None:
            raise AssetLibraryError(f"Unknown character id: '{char_id}'.")
        rel_file = loaded.manifest.expressions.get(expression)
        if rel_file is None:
            raise AssetLibraryError(
                f"Character '{char_id}' has no expression '{expression}'."
            )
        return f"{loaded.rel_prefix}characters/{char_id}/{rel_file}"

    def get_character_mouth_asset_paths(self, char_id: str) -> tuple[str | None, str | None]:
        """Return (mouth_open, mouth_closed) assets-relative forward-slash paths."""
        loaded = self.characters.get(char_id)
        if loaded is None:
            raise AssetLibraryError(f"Unknown character id: '{char_id}'.")
        manifest = loaded.manifest
        open_path = (
            f"{loaded.rel_prefix}characters/{char_id}/{manifest.mouth_open}"
            if manifest.mouth_open is not None
            else None
        )
        closed_path = (
            f"{loaded.rel_prefix}characters/{char_id}/{manifest.mouth_closed}"
            if manifest.mouth_closed is not None
            else None
        )
        return open_path, closed_path
