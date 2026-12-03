import io
import json
import os
import re
import shutil
import struct
import threading
import uuid
import warnings
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from fastapi import UploadFile
from PIL import Image, ImageFile, UnidentifiedImageError

from app.config import Settings
from app.schemas.assets import (
    VOICE_ID_PATTERN,
    BackgroundManifestItem,
    BackgroundResponse,
    CharacterManifest,
    CharacterResponse,
    LiveTTSProvider,
    VoiceConfig,
)
from app.services.asset_library import (
    MIN_BACKGROUND_HEIGHT,
    MIN_BACKGROUND_WIDTH,
    AssetLibrary,
    AssetLibraryError,
    validate_character_pose_metrics,
)

CUSTOM_SLUG_PATTERN = re.compile(r"^[a-z0-9_]{2,40}$")
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
MAX_IMAGE_DIMENSION = 4096

_USER_LOCKS_GUARD = threading.Lock()
_USER_UPLOAD_LOCKS: dict[uuid.UUID, threading.Lock] = {}
_PILLOW_LIMIT_LOCK = threading.Lock()


class AssetUploadError(RuntimeError):
    """Structured error raised when an uploaded custom asset fails validation or quota."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


@dataclass(frozen=True)
class _SanitizedPng:
    data: bytes
    width: int
    height: int
    lowest_opaque_row: int | None


def _user_lock(user_id: uuid.UUID) -> threading.Lock:
    with _USER_LOCKS_GUARD:
        lock = _USER_UPLOAD_LOCKS.get(user_id)
        if lock is None:
            lock = threading.Lock()
            _USER_UPLOAD_LOCKS[user_id] = lock
        return lock


def validate_custom_slug(raw_value: str, field_name: str) -> str:
    """Validate strict slug id/tag (`^[a-z0-9_]{2,40}$`) with zero path characters."""
    cleaned = raw_value.strip()
    if not CUSTOM_SLUG_PATTERN.match(cleaned):
        raise AssetUploadError(
            422,
            f"{field_name} must match ^[a-z0-9_]{{2,40}}$ "
            "(lowercase letters, digits, underscores).",
        )
    return cleaned


def _read_bounded_upload(upload: UploadFile, max_bytes: int, label: str) -> bytes:
    """Read an uploaded file stream up to max_bytes+1 and reject oversized payloads."""
    try:
        upload.file.seek(0)
    except OSError:
        pass
    data = upload.file.read(max_bytes + 1)
    if not data:
        raise AssetUploadError(422, f"Uploaded file '{label}' is empty.")
    if len(data) > max_bytes:
        raise AssetUploadError(
            413,
            f"Uploaded file '{label}' exceeds size limit of {max_bytes} bytes.",
        )
    return data


def _validate_png_chunks(raw: bytes, label: str) -> tuple[int, int]:
    """Verify strict PNG signature, chunk framing, and absence of trailing polyglot bytes."""
    if not raw.startswith(PNG_SIGNATURE):
        raise AssetUploadError(422, f"File '{label}' is not a valid PNG image.")

    pos = len(PNG_SIGNATURE)
    total = len(raw)
    ihdr_size: tuple[int, int] | None = None
    saw_iend = False

    while pos < total:
        if pos + 8 > total:
            raise AssetUploadError(422, f"File '{label}' has truncated PNG chunk header.")
        chunk_len = struct.unpack(">I", raw[pos : pos + 4])[0]
        chunk_type = raw[pos + 4 : pos + 8]
        pos += 8

        if chunk_len > total - pos - 4:
            raise AssetUploadError(422, f"File '{label}' has invalid PNG chunk length.")
        chunk_data = raw[pos : pos + chunk_len]
        pos += chunk_len + 4  # skip chunk data + 4-byte CRC

        if chunk_type == b"IHDR":
            if ihdr_size is not None or chunk_len != 13:
                raise AssetUploadError(422, f"File '{label}' has malformed PNG IHDR chunk.")
            w, h = struct.unpack(">II", chunk_data[:8])
            ihdr_size = (w, h)
        elif chunk_type == b"IEND":
            if chunk_len != 0:
                raise AssetUploadError(422, f"File '{label}' has malformed PNG IEND chunk.")
            saw_iend = True
            if pos != total:
                raise AssetUploadError(
                    422,
                    f"File '{label}' contains unexpected trailing data after PNG end.",
                )
            break

    if not saw_iend or ihdr_size is None:
        raise AssetUploadError(422, f"File '{label}' is missing required PNG chunks.")
    return ihdr_size


def _decode_and_sanitize_png(
    raw: bytes,
    *,
    label: str,
    max_pixels: int,
    require_rgba: bool,
    min_width: int = 1,
    min_height: int = 1,
    max_width: int = MAX_IMAGE_DIMENSION,
    max_height: int = MAX_IMAGE_DIMENSION,
) -> _SanitizedPng:
    """Decode PNG under strict bomb/dimension limits and re-encode clean pixels without metadata."""
    ihdr_w, ihdr_h = _validate_png_chunks(raw, label)
    if (
        ihdr_w < min_width
        or ihdr_h < min_height
        or ihdr_w > max_width
        or ihdr_h > max_height
    ):
        raise AssetUploadError(
            422,
            f"Image '{label}' dimensions {ihdr_w}x{ihdr_h} must be between "
            f"{min_width}x{min_height} and {max_width}x{max_height}.",
        )
    if ihdr_w * ihdr_h > max_pixels:
        raise AssetUploadError(
            422,
            f"Image '{label}' pixel count exceeds MAX_UPLOAD_IMAGE_PIXELS ({max_pixels}).",
        )

    with _PILLOW_LIMIT_LOCK:
        old_max_pixels = Image.MAX_IMAGE_PIXELS
        old_truncated = ImageFile.LOAD_TRUNCATED_IMAGES
        Image.MAX_IMAGE_PIXELS = max_pixels
        ImageFile.LOAD_TRUNCATED_IMAGES = False
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error", Image.DecompressionBombWarning)
                with Image.open(io.BytesIO(raw)) as verify_img:
                    if verify_img.format != "PNG":
                        raise AssetUploadError(422, f"File '{label}' must be a PNG image.")
                    verify_img.verify()

                with Image.open(io.BytesIO(raw)) as img:
                    if img.format != "PNG":
                        raise AssetUploadError(422, f"File '{label}' must be a PNG image.")
                    img.load()
                    width, height = img.size
                    if (
                        width < min_width
                        or height < min_height
                        or width > max_width
                        or height > max_height
                        or width * height > max_pixels
                    ):
                        raise AssetUploadError(
                            422,
                            f"Image '{label}' dimensions {width}x{height} violate upload limits.",
                        )

                    working: Image.Image
                    if require_rgba:
                        if img.mode != "RGBA":
                            raise AssetUploadError(
                                422,
                                f"Character asset '{label}' must use RGBA PNG mode with alpha.",
                            )
                        clean_mode = "RGBA"
                        working = img
                    else:
                        if img.mode in ("RGBA", "RGB"):
                            clean_mode = img.mode
                            working = img
                        elif "A" in img.mode or "transparency" in img.info:
                            clean_mode = "RGBA"
                            working = img.convert("RGBA")
                        else:
                            clean_mode = "RGB"
                            working = img.convert("RGB")

                    lowest_opaque: int | None = None
                    if clean_mode == "RGBA":
                        bbox = working.getchannel("A").getbbox()
                        lowest_opaque = (bbox[3] - 1) if bbox is not None else None

                    # Rebuild from raw pixel buffer so zero metadata/polyglot chunks survive.
                    clean_img = Image.frombytes(clean_mode, working.size, working.tobytes())
                    out_buf = io.BytesIO()
                    clean_img.save(out_buf, format="PNG")
                    return _SanitizedPng(
                        data=out_buf.getvalue(),
                        width=width,
                        height=height,
                        lowest_opaque_row=lowest_opaque,
                    )
        except AssetUploadError:
            raise
        except (Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
            raise AssetUploadError(
                422,
                f"Image '{label}' triggers decompression bomb protection.",
            ) from exc
        except (OSError, UnidentifiedImageError, ValueError, SyntaxError) as exc:
            raise AssetUploadError(422, f"Image '{label}' is corrupt or unreadable PNG.") from exc
        finally:
            Image.MAX_IMAGE_PIXELS = old_max_pixels
            ImageFile.LOAD_TRUNCATED_IMAGES = old_truncated


def _measure_user_custom_usage(user_root: Path) -> tuple[int, int]:
    """Return (file_count, total_bytes) of persisted custom files under user_root."""
    if not user_root.is_dir():
        return 0, 0
    file_count = 0
    total_bytes = 0
    for item in user_root.rglob("*"):
        # Skip transient staging entries so failed cleanup never poisons quotas.
        if any(part.startswith(".") for part in item.relative_to(user_root).parts):
            continue
        if item.is_file() and not item.is_symlink():
            file_count += 1
            total_bytes += item.stat().st_size
    return file_count, total_bytes


def _enforce_user_quota(
    *,
    user_root: Path,
    settings: Settings,
    delta_files: int,
    delta_bytes: int,
) -> None:
    existing_files, existing_bytes = _measure_user_custom_usage(user_root)
    if existing_files + delta_files > settings.user_max_custom_assets_files:
        raise AssetUploadError(
            413,
            "Custom asset upload exceeds per-user file quota "
            f"({settings.user_max_custom_assets_files} files).",
        )
    max_bytes = settings.user_max_custom_assets_mb * 1024 * 1024
    if existing_bytes + delta_bytes > max_bytes:
        raise AssetUploadError(
            413,
            "Custom asset upload exceeds per-user storage quota "
            f"({settings.user_max_custom_assets_mb} MB).",
        )


def _write_file_atomic(target: Path, data: bytes, temp_name: str) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target.parent / temp_name
    try:
        with open(tmp_path, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, target)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def _build_voice_map(
    azure_voice_id: str | None,
    elevenlabs_voice_id: str | None,
) -> dict[LiveTTSProvider, VoiceConfig]:
    voices: dict[LiveTTSProvider, VoiceConfig] = {}
    candidates: tuple[tuple[LiveTTSProvider, str | None], ...] = (
        ("azure", azure_voice_id),
        ("elevenlabs", elevenlabs_voice_id),
    )
    for provider, raw_voice in candidates:
        if raw_voice is None or not raw_voice.strip():
            continue
        cleaned = raw_voice.strip()
        if not VOICE_ID_PATTERN.match(cleaned):
            raise AssetUploadError(
                422,
                f"{provider} voice_id contains unsupported characters.",
            )
        voices[provider] = VoiceConfig(voice_id=cleaned, language="hi")
    return voices


def save_custom_character(
    *,
    user_id: uuid.UUID,
    base_library: AssetLibrary,
    settings: Settings,
    char_id: str,
    display_name: str,
    default_pose: str,
    poses: Mapping[str, UploadFile],
    expressions: Mapping[str, UploadFile],
    mouth_open: UploadFile | None = None,
    mouth_closed: UploadFile | None = None,
    azure_voice_id: str | None = None,
    elevenlabs_voice_id: str | None = None,
) -> CharacterResponse:
    """Validate and atomically store a user-owned custom character under assets/custom/<uuid>/."""
    clean_id = validate_custom_slug(char_id, "id")
    clean_display = display_name.strip()
    if not clean_display or len(clean_display) > 80:
        raise AssetUploadError(422, "display_name must be between 1 and 80 characters.")
    clean_default_pose = validate_custom_slug(default_pose, "default_pose")
    if clean_default_pose not in poses:
        raise AssetUploadError(
            422,
            f"default_pose '{clean_default_pose}' must match one of the uploaded poses.",
        )
    if not poses:
        raise AssetUploadError(422, "At least one pose PNG must be uploaded.")
    if not expressions:
        raise AssetUploadError(422, "At least one expression PNG must be uploaded.")

    voices = _build_voice_map(azure_voice_id, elevenlabs_voice_id)

    pose_sanitized: dict[str, _SanitizedPng] = {}
    pose_metrics: list[tuple[str, int, int, int | None]] = []
    for pose_key, upload in poses.items():
        clean_key = validate_custom_slug(pose_key, "pose key")
        raw = _read_bounded_upload(upload, settings.max_character_upload_bytes, f"pose:{clean_key}")
        sanitized = _decode_and_sanitize_png(
            raw,
            label=f"pose:{clean_key}",
            max_pixels=settings.max_upload_image_pixels,
            require_rgba=True,
        )
        pose_sanitized[clean_key] = sanitized
        pose_metrics.append(
            (clean_key, sanitized.width, sanitized.height, sanitized.lowest_opaque_row)
        )

    try:
        canvas_size = validate_character_pose_metrics(
            char_id=clean_id,
            pose_metrics=pose_metrics,
        )
    except AssetLibraryError as exc:
        raise AssetUploadError(422, str(exc)) from exc

    expr_sanitized: dict[str, _SanitizedPng] = {}
    for expr_key, upload in expressions.items():
        clean_key = validate_custom_slug(expr_key, "expression key")
        raw = _read_bounded_upload(
            upload, settings.max_character_upload_bytes, f"expression:{clean_key}"
        )
        sanitized = _decode_and_sanitize_png(
            raw,
            label=f"expression:{clean_key}",
            max_pixels=settings.max_upload_image_pixels,
            require_rgba=True,
        )
        if (sanitized.width, sanitized.height) != canvas_size:
            raise AssetUploadError(
                422,
                f"Expression '{clean_key}' size {sanitized.width}x{sanitized.height} "
                f"must match pose canvas {canvas_size[0]}x{canvas_size[1]}.",
            )
        expr_sanitized[clean_key] = sanitized

    optional_overlays: dict[str, _SanitizedPng] = {}
    for overlay_name, maybe_upload in (("mouth_open", mouth_open), ("mouth_closed", mouth_closed)):
        if maybe_upload is None:
            continue
        raw = _read_bounded_upload(maybe_upload, settings.max_character_upload_bytes, overlay_name)
        sanitized = _decode_and_sanitize_png(
            raw,
            label=overlay_name,
            max_pixels=settings.max_upload_image_pixels,
            require_rgba=True,
        )
        if (sanitized.width, sanitized.height) != canvas_size:
            raise AssetUploadError(
                422,
                f"Overlay '{overlay_name}' size {sanitized.width}x{sanitized.height} "
                f"must match pose canvas {canvas_size[0]}x{canvas_size[1]}.",
            )
        optional_overlays[overlay_name] = sanitized

    manifest = CharacterManifest(
        id=clean_id,
        display_name=clean_display,
        voices=voices,
        default_pose=clean_default_pose,
        poses={k: f"poses/{k}.png" for k in pose_sanitized},
        expressions={k: f"expressions/{k}.png" for k in expr_sanitized},
        mouth_open="mouth_open.png" if "mouth_open" in optional_overlays else None,
        mouth_closed="mouth_closed.png" if "mouth_closed" in optional_overlays else None,
    )
    manifest_bytes = json.dumps(
        manifest.model_dump(mode="json"),
        indent=2,
        ensure_ascii=False,
    ).encode("utf-8")

    files_to_write: list[tuple[str, bytes]] = [
        ("manifest.json", manifest_bytes),
        *((f"poses/{k}.png", v.data) for k, v in pose_sanitized.items()),
        *((f"expressions/{k}.png", v.data) for k, v in expr_sanitized.items()),
        *((f"{k}.png", v.data) for k, v in optional_overlays.items()),
    ]
    total_new_bytes = sum(len(data) for _, data in files_to_write)

    with _user_lock(user_id):
        if base_library.has_character(clean_id):
            raise AssetUploadError(409, f"Character id '{clean_id}' already exists.")

        user_root = base_library.assets_dir / "custom" / str(user_id)
        custom_chars_dir = user_root / "characters"
        target_dir = custom_chars_dir / clean_id
        if target_dir.exists():
            raise AssetUploadError(409, f"Custom character id '{clean_id}' already exists.")

        _enforce_user_quota(
            user_root=user_root,
            settings=settings,
            delta_files=len(files_to_write),
            delta_bytes=total_new_bytes,
        )

        custom_chars_dir.mkdir(parents=True, exist_ok=True)
        staging_dir = custom_chars_dir / f".staging_{uuid.uuid4().hex}"
        try:
            staging_dir.mkdir(parents=True, exist_ok=False)
            for rel_path, content in files_to_write:
                dest = staging_dir / rel_path
                dest.parent.mkdir(parents=True, exist_ok=True)
                with open(dest, "wb") as fh:
                    fh.write(content)
                    fh.flush()
                    os.fsync(fh.fileno())
            os.replace(staging_dir, target_dir)
        except Exception:
            shutil.rmtree(staging_dir, ignore_errors=True)
            raise

        scoped = base_library.for_user(user_id)
        loaded = scoped.characters.get(clean_id)
        if loaded is None:
            raise AssetUploadError(500, "Failed to reload newly uploaded character.")
        return loaded.response


def save_custom_background(
    *,
    user_id: uuid.UUID,
    base_library: AssetLibrary,
    settings: Settings,
    tag: str,
    description: str,
    time_of_day: Literal["day", "evening", "night", "indoor"],
    indoor_outdoor: Literal["indoor", "outdoor"],
    file: UploadFile,
) -> BackgroundResponse:
    """Validate and atomically store a user-owned custom background under assets/custom/<uuid>/."""
    clean_tag = validate_custom_slug(tag, "tag")
    clean_desc = description.strip()
    if not clean_desc or len(clean_desc) > 300:
        raise AssetUploadError(422, "description must be between 1 and 300 characters.")

    raw = _read_bounded_upload(
        file, settings.max_background_upload_bytes, f"background:{clean_tag}"
    )
    sanitized = _decode_and_sanitize_png(
        raw,
        label=f"background:{clean_tag}",
        max_pixels=settings.max_upload_image_pixels,
        require_rgba=False,
        min_width=MIN_BACKGROUND_WIDTH,
        min_height=MIN_BACKGROUND_HEIGHT,
    )

    new_item = BackgroundManifestItem(
        tag=clean_tag,
        description=clean_desc,
        time_of_day=time_of_day,
        indoor_outdoor=indoor_outdoor,
        file=f"{clean_tag}.png",
    )

    with _user_lock(user_id):
        if base_library.has_background(clean_tag):
            raise AssetUploadError(409, f"Background tag '{clean_tag}' already exists.")

        user_root = base_library.assets_dir / "custom" / str(user_id)
        custom_bgs_dir = user_root / "backgrounds"
        manifest_path = custom_bgs_dir / "manifest.json"
        target_png = custom_bgs_dir / f"{clean_tag}.png"
        if target_png.exists():
            raise AssetUploadError(409, f"Custom background tag '{clean_tag}' already exists.")

        existing_entries: list[dict[str, Any]] = []
        existing_manifest_size = 0
        manifest_existed = manifest_path.is_file()
        if manifest_existed:
            try:
                loaded_raw = json.loads(manifest_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise AssetUploadError(
                    500, "Existing user background manifest is unreadable."
                ) from exc
            if not isinstance(loaded_raw, list):
                raise AssetUploadError(500, "Existing user background manifest is invalid.")
            for entry in loaded_raw:
                validated = BackgroundManifestItem.model_validate(entry)
                if validated.tag == clean_tag:
                    raise AssetUploadError(
                        409, f"Custom background tag '{clean_tag}' already exists."
                    )
                existing_entries.append(validated.model_dump(mode="json"))
            existing_manifest_size = manifest_path.stat().st_size

        updated_entries = [*existing_entries, new_item.model_dump(mode="json")]
        manifest_bytes = json.dumps(updated_entries, indent=2, ensure_ascii=False).encode("utf-8")

        delta_files = 1 + (0 if manifest_existed else 1)
        delta_bytes = len(sanitized.data) + max(0, len(manifest_bytes) - existing_manifest_size)
        _enforce_user_quota(
            user_root=user_root,
            settings=settings,
            delta_files=delta_files,
            delta_bytes=delta_bytes,
        )

        custom_bgs_dir.mkdir(parents=True, exist_ok=True)
        token = uuid.uuid4().hex
        _write_file_atomic(target_png, sanitized.data, f".{clean_tag}.{token}.png.tmp")
        try:
            _write_file_atomic(manifest_path, manifest_bytes, f".manifest.{token}.json.tmp")
        except Exception:
            target_png.unlink(missing_ok=True)
            raise

        scoped = base_library.for_user(user_id)
        loaded = scoped.backgrounds.get(clean_tag)
        if loaded is None:
            raise AssetUploadError(500, "Failed to reload newly uploaded background.")
        return loaded.response
