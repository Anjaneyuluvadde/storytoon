import json
import shutil
from pathlib import Path

import pytest
from alembic.config import Config
from fastapi.testclient import TestClient
from PIL import Image

from alembic import command
from app.config import REPO_ROOT, Settings
from app.main import create_app
from app.services.asset_library import (
    FOOT_ANCHOR_TOLERANCE_PX,
    AssetLibrary,
    AssetLibraryError,
    UnsafeAssetPathError,
    resolve_safe_asset_path,
)


def _copy_sample_assets(tmp_path: Path) -> Path:
    dest = tmp_path / "assets"
    shutil.copytree(REPO_ROOT / "assets", dest)
    return dest


def _lowest_opaque_row(png_path: Path) -> int:
    with Image.open(png_path) as img:
        rgba = img.convert("RGBA")
        bbox = rgba.getchannel("A").getbbox()
        assert bbox is not None, f"Image {png_path} is completely transparent"
        return int(bbox[3] - 1)


def _test_app(assets_dir: Path, tmp_path: Path) -> TestClient:
    storage_dir = tmp_path / "storage"
    storage_dir.mkdir(parents=True, exist_ok=True)
    db_url = f"sqlite:///{(storage_dir / 'assets_test.db').as_posix()}"
    backend_dir = Path(__file__).resolve().parents[1]
    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    cfg.set_main_option("storytoon.storage_dir", str(storage_dir))
    command.upgrade(cfg, "head")

    settings = Settings(
        app_env="test",
        database_url=db_url,
        assets_dir=assets_dir,
        storage_dir=storage_dir,
        _env_file=None,
    )
    return TestClient(create_app(settings), headers={"X-Requested-With": "StoryToon"})


def _auth_client(client: TestClient) -> TestClient:
    reg = client.post(
        "/auth/register",
        json={"email": "assets@example.com", "password": "strong-password-123"},
    )
    assert reg.status_code == 201
    return client


def test_sample_library_loads_and_matches_foot_anchor_and_canvas() -> None:
    """Sample assets load cleanly with aligned foot anchors and matching overlay sizes."""
    library = AssetLibrary.load(REPO_ROOT / "assets")
    assert set(library.characters.keys()) == {"ramu", "sita"}
    assert len(library.backgrounds) == 5
    assert {"birds", "door_knock"} <= set(library.sfx.keys())
    assert {"light_village", "tense", "sad"} <= set(library.music.keys())

    for char_id, loaded in library.characters.items():
        char_dir = REPO_ROOT / "assets" / "characters" / char_id
        pose_sizes: set[tuple[int, int]] = set()
        foot_rows: list[int] = []

        for rel_file in loaded.manifest.poses.values():
            pose_path = char_dir / rel_file
            with Image.open(pose_path) as img:
                pose_sizes.add(img.size)
            foot_rows.append(_lowest_opaque_row(pose_path))

        assert len(pose_sizes) == 1
        canvas_size = next(iter(pose_sizes))
        assert max(foot_rows) - min(foot_rows) <= FOOT_ANCHOR_TOLERANCE_PX

        for rel_file in loaded.manifest.expressions.values():
            with Image.open(char_dir / rel_file) as img:
                assert img.size == canvas_size

        for layer in (loaded.manifest.mouth_open, loaded.manifest.mouth_closed):
            assert layer is not None
            with Image.open(char_dir / layer) as img:
                assert img.size == canvas_size


def test_missing_asset_files_fail_validation(tmp_path: Path) -> None:
    """Missing pose, expression, mouth, background, sfx, or music file raises AssetLibraryError."""
    # Missing pose PNG
    assets = _copy_sample_assets(tmp_path / "case_pose")
    (assets / "characters" / "ramu" / "poses" / "standing.png").unlink()
    with pytest.raises(AssetLibraryError, match="Missing asset file"):
        AssetLibrary.load(assets)

    # Missing expression PNG
    assets = _copy_sample_assets(tmp_path / "case_expr")
    (assets / "characters" / "ramu" / "expressions" / "happy.png").unlink()
    with pytest.raises(AssetLibraryError, match="Missing asset file"):
        AssetLibrary.load(assets)

    # Missing mouth layer PNG
    assets = _copy_sample_assets(tmp_path / "case_mouth")
    (assets / "characters" / "ramu" / "expressions" / "mouth_open.png").unlink()
    with pytest.raises(AssetLibraryError, match="Missing asset file"):
        AssetLibrary.load(assets)

    # Missing background PNG
    assets = _copy_sample_assets(tmp_path / "case_bg")
    (assets / "backgrounds" / "village_road_day.png").unlink()
    with pytest.raises(AssetLibraryError, match="Missing asset file"):
        AssetLibrary.load(assets)

    # Missing sfx file
    assets = _copy_sample_assets(tmp_path / "case_sfx")
    (assets / "sfx" / "birds.wav").unlink()
    with pytest.raises(AssetLibraryError, match="Missing asset file"):
        AssetLibrary.load(assets)

    # Missing music file
    assets = _copy_sample_assets(tmp_path / "case_music")
    (assets / "music" / "light_village.wav").unlink()
    with pytest.raises(AssetLibraryError, match="Missing asset file"):
        AssetLibrary.load(assets)


def test_duplicate_ids_and_tags_fail_validation(tmp_path: Path) -> None:
    """Duplicate character IDs, background tags, sfx tags, and music tags fail cleanly."""
    # Duplicate character ID
    assets = _copy_sample_assets(tmp_path / "dup_char")
    dup_dir = assets / "characters" / "ramu_clone"
    shutil.copytree(assets / "characters" / "ramu", dup_dir)
    with pytest.raises(AssetLibraryError, match="Duplicate character id"):
        AssetLibrary.load(assets)

    # Duplicate background tag
    assets = _copy_sample_assets(tmp_path / "dup_bg")
    bg_manifest_path = assets / "backgrounds" / "manifest.json"
    bg_items = json.loads(bg_manifest_path.read_text(encoding="utf-8"))
    bg_items.append(bg_items[0])
    bg_manifest_path.write_text(json.dumps(bg_items), encoding="utf-8")
    with pytest.raises(AssetLibraryError, match="Duplicate background tag"):
        AssetLibrary.load(assets)

    # Duplicate sfx tag
    assets = _copy_sample_assets(tmp_path / "dup_sfx")
    sfx_manifest_path = assets / "sfx" / "manifest.json"
    sfx_items = json.loads(sfx_manifest_path.read_text(encoding="utf-8"))
    sfx_items.append(sfx_items[0])
    sfx_manifest_path.write_text(json.dumps(sfx_items), encoding="utf-8")
    with pytest.raises(AssetLibraryError, match="Duplicate sfx tag"):
        AssetLibrary.load(assets)

    # Duplicate music tag
    assets = _copy_sample_assets(tmp_path / "dup_music")
    music_manifest_path = assets / "music" / "manifest.json"
    music_items = json.loads(music_manifest_path.read_text(encoding="utf-8"))
    music_items.append(music_items[0])
    music_manifest_path.write_text(json.dumps(music_items), encoding="utf-8")
    with pytest.raises(AssetLibraryError, match="Duplicate music tag"):
        AssetLibrary.load(assets)


def test_foot_anchor_and_overlay_size_mismatch_fail(tmp_path: Path) -> None:
    """Shifted foot anchor or mismatched overlay canvas size raises AssetLibraryError."""
    assets = _copy_sample_assets(tmp_path / "bad_anchor")
    pose_path = assets / "characters" / "ramu" / "poses" / "walking.png"
    shifted = Image.new("RGBA", (256, 384), (0, 0, 0, 0))
    shifted.paste((0, 0, 0, 255), (100, 100, 120, 320))
    shifted.save(pose_path, format="PNG")
    with pytest.raises(AssetLibraryError, match="foot anchor"):
        AssetLibrary.load(assets)

    assets = _copy_sample_assets(tmp_path / "bad_expr_size")
    expr_path = assets / "characters" / "ramu" / "expressions" / "happy.png"
    wrong_size = Image.new("RGBA", (128, 128), (0, 0, 0, 255))
    wrong_size.save(expr_path, format="PNG")
    with pytest.raises(AssetLibraryError, match="does not match pose canvas size"):
        AssetLibrary.load(assets)


def test_endpoints_return_relative_forward_slash_urls_only(tmp_path: Path) -> None:
    """GET /characters and GET /backgrounds return relative /media/assets/... URLs only."""
    with _test_app(REPO_ROOT / "assets", tmp_path) as client:
        _auth_client(client)
        chars_resp = client.get("/characters")
        assert chars_resp.status_code == 200
        characters = chars_resp.json()
        assert len(characters) == 2

        for char in characters:
            assert isinstance(char["voices"], dict)
            urls = (
                list(char["poses"].values())
                + list(char["expressions"].values())
                + [char["mouth_open"], char["mouth_closed"]]
            )
            for url in urls:
                assert isinstance(url, str)
                assert url.startswith("/media/assets/")
                assert "\\" not in url
                assert ":" not in url
                assert str(REPO_ROOT) not in url

        bgs_resp = client.get("/backgrounds")
        assert bgs_resp.status_code == 200
        backgrounds = bgs_resp.json()
        assert len(backgrounds) == 5
        for bg in backgrounds:
            assert bg["url"].startswith("/media/assets/backgrounds/")
            assert "\\" not in bg["url"]
            assert ":" not in bg["url"]
            assert str(REPO_ROOT) not in bg["url"]


def test_media_assets_endpoint_serves_files_and_blocks_traversal(
    tmp_path: Path,
) -> None:
    """GET /media/assets serves valid files, 404s missing, and rejects traversal/escapes."""
    with _test_app(REPO_ROOT / "assets", tmp_path / "media_app") as client:
        _auth_client(client)
        ok_resp = client.get("/media/assets/characters/ramu/poses/standing.png")
        assert ok_resp.status_code == 200
        assert ok_resp.headers["content-type"].startswith("image/png")

        missing_resp = client.get("/media/assets/characters/ramu/poses/does_not_exist.png")
        assert missing_resp.status_code == 404

        for bad_path in (
            "/media/assets/%2e%2e/.env",
            "/media/assets/%252e%252e/.env",
            "/media/assets/characters/%2e%2e/%2e%2e/README.md",
            "/media/assets/C:/Windows/win.ini",
            "/media/assets/characters/..\\..\\README.md",
        ):
            resp = client.get(bad_path)
            assert resp.status_code == 400, f"Expected 400 for {bad_path}, got {resp.status_code}"

        # Standard HTTP clients normalize /../ before sending, which still never exposes files.
        normalized_resp = client.get("/media/assets/../.env")
        assert normalized_resp.status_code in (400, 404)

    # Verify symlink / escape detection directly at path resolution layer.
    assets_root = tmp_path / "assets_root"
    assets_root.mkdir()
    outside = tmp_path / "secret.txt"
    outside.write_text("secret", encoding="utf-8")

    with pytest.raises(UnsafeAssetPathError):
        resolve_safe_asset_path(assets_root, "../secret.txt")
    with pytest.raises(UnsafeAssetPathError):
        resolve_safe_asset_path(assets_root, "%2e%2e/secret.txt")
    with pytest.raises(UnsafeAssetPathError):
        resolve_safe_asset_path(assets_root, "/etc/passwd")
    with pytest.raises(UnsafeAssetPathError):
        resolve_safe_asset_path(assets_root, "C:\\Windows\\win.ini")


def test_media_assets_rejects_symlink_escape(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Symlinks inside assets/ that resolve outside assets/ are rejected."""
    assets_root = _copy_sample_assets(tmp_path / "sym")
    outside_file = tmp_path / "outside.txt"
    outside_file.write_text("secret", encoding="utf-8")

    link_path = assets_root / "escape.txt"
    try:
        link_path.symlink_to(outside_file)
    except OSError:
        # Fallback if Windows user lacks symlink privilege: simulate resolve() escaping assets_root.
        link_path.write_text("stub", encoding="utf-8")
        orig_resolve = Path.resolve

        def _fake_resolve(self: Path, strict: bool = False) -> Path:
            if self.name == "escape.txt":
                return outside_file
            return orig_resolve(self, strict=strict)

        monkeypatch.setattr(Path, "resolve", _fake_resolve)

    with pytest.raises(UnsafeAssetPathError, match="escapes assets"):
        resolve_safe_asset_path(assets_root, "escape.txt")

    with _test_app(assets_root, tmp_path / "sym_app") as client:
        _auth_client(client)
        resp = client.get("/media/assets/escape.txt")
        assert resp.status_code == 400


def test_asset_library_public_accessors() -> None:
    """Public AssetLibrary accessors expose sorted metadata and existence lookups."""
    library = AssetLibrary.load(REPO_ROOT / "assets")

    assert library.has_character("ramu") is True
    assert library.has_character("unknown_char") is False
    ramu = library.get_character("ramu")
    assert ramu is not None
    assert ramu.default_pose == "standing"
    assert library.get_character("unknown_char") is None

    assert library.has_background("village_road_day") is True
    assert library.has_background("unknown_bg") is False
    bg = library.get_background("village_road_day")
    assert bg is not None
    assert bg.time_of_day == "day"
    assert library.get_background("unknown_bg") is None

    sfx_tags = [item.tag for item in library.list_sfx()]
    assert sfx_tags == sorted(sfx_tags)
    assert library.has_sfx("birds") is True
    assert library.has_sfx("missing_sfx") is False

    music_tags = [item.tag for item in library.list_music()]
    assert music_tags == sorted(music_tags)
    assert library.has_music("light_village") is True
    assert library.has_music("missing_music") is False


def test_character_voices_map_validation(tmp_path: Path) -> None:
    """Character manifest accepts voices map (empty OK for fake) and rejects bad providers."""
    assets_empty = _copy_sample_assets(tmp_path / "empty_voices")
    ramu_manifest = assets_empty / "characters" / "ramu" / "manifest.json"
    data = json.loads(ramu_manifest.read_text(encoding="utf-8"))
    data["voices"] = {}
    ramu_manifest.write_text(json.dumps(data), encoding="utf-8")

    lib = AssetLibrary.load(assets_empty)
    ramu = lib.get_character("ramu")
    assert ramu is not None
    assert ramu.voices == {}

    assets_bad = _copy_sample_assets(tmp_path / "bad_provider")
    bad_manifest = assets_bad / "characters" / "ramu" / "manifest.json"
    bad_data = json.loads(bad_manifest.read_text(encoding="utf-8"))
    bad_data["voices"] = {"fake": {"voice_id": "v1", "language": "hi"}}
    bad_manifest.write_text(json.dumps(bad_data), encoding="utf-8")

    with pytest.raises(AssetLibraryError, match="Invalid character manifest"):
        AssetLibrary.load(assets_bad)
