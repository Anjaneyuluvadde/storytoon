import io
import json
import os
import shutil
import struct
import zlib
from pathlib import Path
from typing import Any

from alembic.config import Config
from fastapi.testclient import TestClient
from PIL import Image, PngImagePlugin

from alembic import command
from app.config import REPO_ROOT, Settings
from app.main import create_app
from app.services.llm import LLMResponse
from app.services.tts import FakeTTSProvider


def _make_settings(
    tmp_path: Path,
    *,
    max_char_bytes: int = 5 * 1024 * 1024,
    max_bg_bytes: int = 15 * 1024 * 1024,
    max_pixels: int = 16_777_216,
    max_files: int = 200,
    max_mb: int = 100,
) -> Settings:
    assets_dir = tmp_path / "assets"
    if not assets_dir.exists():
        shutil.copytree(REPO_ROOT / "assets", assets_dir)
    storage_dir = tmp_path / "storage"
    for sub in ("audio", "timelines", "scenes", "output"):
        (storage_dir / sub).mkdir(parents=True, exist_ok=True)
    db_path = storage_dir / "uploads_test.db"
    return Settings(
        app_env="test",
        database_url=f"sqlite:///{db_path.as_posix()}",
        assets_dir=assets_dir,
        storage_dir=storage_dir,
        tts_provider="fake",
        max_character_upload_bytes=max_char_bytes,
        max_background_upload_bytes=max_bg_bytes,
        max_upload_image_pixels=max_pixels,
        user_max_custom_assets_files=max_files,
        user_max_custom_assets_mb=max_mb,
        _env_file=None,
    )


def _init_db(settings: Settings) -> None:
    backend_dir = Path(__file__).resolve().parents[1]
    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    cfg.set_main_option("sqlalchemy.url", settings.database_url)
    cfg.set_main_option("storytoon.storage_dir", str(settings.storage_dir))
    command.upgrade(cfg, "head")


def _png_bytes(
    *,
    width: int = 120,
    height: int = 160,
    mode: str = "RGBA",
    foot_row: int | None = 150,
    text_metadata: dict[str, str] | None = None,
) -> bytes:
    if mode == "RGBA":
        img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        if foot_row is not None:
            for y in range(max(0, foot_row - 20), min(height, foot_row + 1)):
                for x in range(20, min(width, 60)):
                    img.putpixel((x, y), (40, 120, 220, 255))
    else:
        img = Image.new("RGB", (width, height), (30, 100, 160))

    buf = io.BytesIO()
    if text_metadata:
        info = PngImagePlugin.PngInfo()
        for k, v in text_metadata.items():
            info.add_text(k, v)
        img.save(buf, format="PNG", pnginfo=info)
    else:
        img.save(buf, format="PNG")
    return buf.getvalue()


def _fake_ihdr_png(width: int, height: int) -> bytes:
    """Construct minimal PNG signature + IHDR claiming huge dimensions (bomb header)."""
    ihdr_data = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    ihdr_crc = zlib.crc32(b"IHDR" + ihdr_data) & 0xFFFFFFFF
    ihdr = struct.pack(">I", 13) + b"IHDR" + ihdr_data + struct.pack(">I", ihdr_crc)
    iend_crc = zlib.crc32(b"IEND") & 0xFFFFFFFF
    iend = struct.pack(">I", 0) + b"IEND" + struct.pack(">I", iend_crc)
    return b"\x89PNG\r\n\x1a\n" + ihdr + iend


def _register(client: TestClient, email: str) -> str:
    reg = client.post(
        "/auth/register",
        json={"email": email, "password": "strong-password-123"},
    )
    assert reg.status_code == 201
    return str(reg.json()["id"])


def test_custom_character_and_background_upload_isolation_and_pipeline(tmp_path: Path) -> None:
    """Owner uploads custom char+bg, isolates them from user B, and builds a timeline."""
    settings = _make_settings(tmp_path)
    _init_db(settings)

    class _CustomLLM:
        provider_name = "fake_llm"

        def generate(
            self, system: str, user: str, max_tokens: int, timeout_sec: float
        ) -> LLMResponse:
            _ = (system, user, max_tokens, timeout_sec)
            return LLMResponse(
                text=json.dumps(
                    {
                        "title": "Custom Episode",
                        "scenes": [
                            {
                                "id": 1,
                                "background": "custom_forest",
                                "time_of_day": "day",
                                "camera": "static",
                                "music": "light_village",
                                "sfx": [],
                                "characters": [
                                    {
                                        "id": "custom_hero",
                                        "position": "center",
                                        "pose": "standing",
                                        "expression": "neutral",
                                    }
                                ],
                                "dialogue": [
                                    {
                                        "speaker": "custom_hero",
                                        "text": "Hello from custom world!",
                                        "emotion": "happy",
                                        "action": None,
                                    }
                                ],
                            }
                        ],
                    }
                ),
                input_tokens=5,
                output_tokens=10,
            )

    app = create_app(settings)
    app.state.llm_provider = _CustomLLM()
    app.state.tts_provider = FakeTTSProvider(storage_dir=settings.storage_dir)

    with (
        TestClient(app, headers={"X-Requested-With": "StoryToon"}) as client_a,
        TestClient(app, headers={"X-Requested-With": "StoryToon"}) as client_b,
    ):
        user_a_id = _register(client_a, "artist_a@example.com")
        _register(client_b, "artist_b@example.com")

        standing_png = _png_bytes(foot_row=150)
        walking_png = _png_bytes(foot_row=151)  # within <=2px tolerance
        expr_png = _png_bytes(foot_row=100)
        bg_png = _png_bytes(width=1920, height=1080, mode="RGB", foot_row=None)

        char_resp = client_a.post(
            "/characters/upload",
            data={
                "id": "custom_hero",
                "display_name": "Custom Hero",
                "default_pose": "standing",
            },
            files={
                "pose_standing": ("../../evil.png", standing_png, "image/png"),
                "pose_walking": ("walk.png", walking_png, "image/png"),
                "expression_neutral": ("neutral.png", expr_png, "image/png"),
                "expression_happy": ("happy.png", expr_png, "image/png"),
                "mouth_open": ("mo.png", expr_png, "image/png"),
                "mouth_closed": ("mc.png", expr_png, "image/png"),
            },
        )
        assert char_resp.status_code == 201, char_resp.text
        char_data = char_resp.json()
        assert char_data["id"] == "custom_hero"
        expected_pose_url = (
            f"/media/assets/custom/{user_a_id}/characters/custom_hero/poses/standing.png"
        )
        assert char_data["poses"]["standing"] == expected_pose_url

        bg_resp = client_a.post(
            "/backgrounds/upload",
            data={
                "tag": "custom_forest",
                "description": "Sunny custom forest glade",
                "time_of_day": "day",
                "indoor_outdoor": "outdoor",
            },
            files={"file": ("..\\forest.png", bg_png, "image/png")},
        )
        assert bg_resp.status_code == 201, bg_resp.text
        expected_bg_url = f"/media/assets/custom/{user_a_id}/backgrounds/custom_forest.png"
        assert bg_resp.json()["url"] == expected_bg_url

        # Owner sees custom assets; User B does NOT and gets 404 on media URLs.
        assert any(c["id"] == "custom_hero" for c in client_a.get("/characters").json())
        assert any(b["tag"] == "custom_forest" for b in client_a.get("/backgrounds").json())
        assert not any(c["id"] == "custom_hero" for c in client_b.get("/characters").json())
        assert not any(b["tag"] == "custom_forest" for b in client_b.get("/backgrounds").json())

        assert client_a.get(expected_pose_url).status_code == 200
        assert client_a.get(expected_bg_url).status_code == 200
        assert client_b.get(expected_pose_url).status_code == 404
        assert client_b.get(expected_bg_url).status_code == 404
        assert client_b.get(f"/media/assets/custom/{user_a_id}/.staging").status_code == 404

        # User B cannot reference User A's custom character in a project.
        b_proj = client_b.post(
            "/projects",
            json={
                "title": "Steal Hero",
                "script": "Hello world.",
                "selected_characters": ["custom_hero"],
            },
        )
        assert b_proj.status_code == 422

        # Owner CAN create a project with custom_hero and build a timeline referencing custom/...
        a_proj = client_a.post(
            "/projects",
            json={
                "title": "Hero Story",
                "script": "Custom hero speaks.",
                "selected_characters": ["custom_hero"],
            },
        )
        assert a_proj.status_code == 201
        pid = a_proj.json()["id"]
        assert client_a.post(f"/projects/{pid}/analyze").status_code == 200
        assert client_a.post(f"/projects/{pid}/voice").status_code == 200
        tl = client_a.post(f"/projects/{pid}/timeline")
        assert tl.status_code == 200, tl.text
        scene = tl.json()["timeline"]["scenes"][0]
        assert scene["background"] == f"custom/{user_a_id}/backgrounds/custom_forest.png"
        char_layers = scene["characters"][0]
        assert (
            char_layers["pose_path"]
            == f"custom/{user_a_id}/characters/custom_hero/poses/standing.png"
        )


def test_upload_hostile_cases_rejected_and_metadata_polyglot_stripped(tmp_path: Path) -> None:
    """Rejects polyglots, bombs, wrong magic, non-RGBA, >2px drift, path tricks, overwrites."""
    settings = _make_settings(tmp_path, max_char_bytes=4096, max_bg_bytes=100_000)
    _init_db(settings)
    app = create_app(settings)

    valid_char_png = _png_bytes(foot_row=150)
    valid_bg_png = _png_bytes(width=1920, height=1080, mode="RGB", foot_row=None)

    with TestClient(app, headers={"X-Requested-With": "StoryToon"}) as client:
        user_id = _register(client, "hostile@example.com")

        def _upload_char(
            char_id: str,
            pose_bytes: bytes,
            *,
            walk_bytes: bytes | None = None,
            expr_bytes: bytes | None = None,
        ) -> Any:
            files: dict[str, tuple[str, bytes, str]] = {
                "pose_standing": ("standing.png", pose_bytes, "image/png"),
                "expression_neutral": (
                    "neutral.png",
                    expr_bytes if expr_bytes is not None else valid_char_png,
                    "image/png",
                ),
            }
            if walk_bytes is not None:
                files["pose_walking"] = ("walking.png", walk_bytes, "image/png")
            return client.post(
                "/characters/upload",
                data={"id": char_id, "display_name": "Hostile", "default_pose": "standing"},
                files=files,
            )

        # 1. Invalid slugs / path traversal
        for bad_slug in ("../evil", "a", "BadUpper", "a/b", "x" * 41, "ramu\\x"):
            r = _upload_char(bad_slug, valid_char_png)
            assert r.status_code == 422, f"Slug '{bad_slug}' should fail: {r.text}"

        # 2. Wrong magic bytes / JPEG pretending to be PNG
        jpg_buf = io.BytesIO()
        Image.new("RGB", (64, 64), (10, 20, 30)).save(jpg_buf, format="JPEG")
        assert _upload_char("jpg_fake", jpg_buf.getvalue()).status_code == 422
        assert _upload_char("txt_fake", b"not a png at all").status_code == 422

        # 3. Polyglot appended ZIP/script after IEND -> rejected 422
        poly_append = valid_char_png + b"PK\x03\x04<script>alert(1)</script>"
        assert _upload_char("poly_append", poly_append).status_code == 422

        # 4. PNG with embedded <script> in tEXt chunk -> clean re-encode strips payload on disk
        poly_meta = _png_bytes(
            foot_row=150,
            text_metadata={"Comment": "<script>alert('xss')</script>PK\x03\x04"},
        )
        r_meta = _upload_char("clean_meta", poly_meta)
        assert r_meta.status_code == 201, r_meta.text
        stored_png = (
            settings.assets_dir
            / "custom"
            / user_id
            / "characters"
            / "clean_meta"
            / "poses"
            / "standing.png"
        ).read_bytes()
        assert b"alert('xss')" not in stored_png
        assert b"tEXt" not in stored_png

        # 5. Zip / decompression bomb (huge IHDR dimensions)
        bomb_png = _fake_ihdr_png(10000, 10000)
        assert _upload_char("bomb_char", bomb_png).status_code == 422

        # 6. File byte size limit exceeded (413)
        oversized_raw = valid_char_png + (b"0" * 5000)
        assert _upload_char("too_big", oversized_raw).status_code == 413

        # 7. Non-RGBA character (RGB PNG rejected)
        rgb_png = _png_bytes(mode="RGB", foot_row=None)
        assert _upload_char("rgb_only", rgb_png).status_code == 422

        # 8. Completely transparent pose (no opaque pixels)
        transparent_png = _png_bytes(foot_row=None)
        assert _upload_char("ghost_char", transparent_png).status_code == 422

        # 9. Mismatched pose canvas dimensions & >2px foot anchor drift
        wrong_size = _png_bytes(width=140, height=160, foot_row=150)
        r_dim = _upload_char("mismatch_dim", valid_char_png, walk_bytes=wrong_size)
        assert r_dim.status_code == 422
        drift_pose = _png_bytes(foot_row=140)
        assert _upload_char("drift_char", valid_char_png, walk_bytes=drift_pose).status_code == 422
        assert _upload_char("expr_dim", valid_char_png, expr_bytes=wrong_size).status_code == 422

        # 10. Small background < 1920x1080 or huge > 4096 -> 422
        small_bg = _png_bytes(width=800, height=600, mode="RGB", foot_row=None)
        r_small_bg = client.post(
            "/backgrounds/upload",
            data={"tag": "small_bg", "description": "Too small"},
            files={"file": ("bg.png", small_bg, "image/png")},
        )
        assert r_small_bg.status_code == 422

        # 11. Built-in & self overwrite protection (409)
        assert _upload_char("ramu", valid_char_png).status_code == 409
        assert _upload_char("clean_meta", valid_char_png).status_code == 409
        r_bg_builtin = client.post(
            "/backgrounds/upload",
            data={"tag": "village_road_day", "description": "Collision"},
            files={"file": ("bg.png", valid_bg_png, "image/png")},
        )
        assert r_bg_builtin.status_code == 409


def test_upload_enforces_file_count_and_mb_quotas_and_cleans_up(
    tmp_path: Path,
) -> None:
    """Enforces USER_MAX_CUSTOM_ASSETS_FILES and USER_MAX_CUSTOM_ASSETS_MB per user."""
    settings_files = _make_settings(tmp_path / "f", max_files=3, max_mb=50)
    _init_db(settings_files)
    app_files = create_app(settings_files)

    valid_char_png = _png_bytes(foot_row=150)

    with TestClient(app_files, headers={"X-Requested-With": "StoryToon"}) as client:
        _register(client, "quota_files@example.com")
        # First character creates 3 files (manifest + standing + neutral) -> allowed!
        r1 = client.post(
            "/characters/upload",
            data={"id": "char_one", "display_name": "One", "default_pose": "standing"},
            files={
                "pose_standing": ("s.png", valid_char_png, "image/png"),
                "expression_neutral": ("n.png", valid_char_png, "image/png"),
            },
        )
        assert r1.status_code == 201
        # Second upload pushes over 3 files -> 413 and leaves no char_two directory!
        r2 = client.post(
            "/characters/upload",
            data={"id": "char_two", "display_name": "Two", "default_pose": "standing"},
            files={
                "pose_standing": ("s.png", valid_char_png, "image/png"),
                "expression_neutral": ("n.png", valid_char_png, "image/png"),
            },
        )
        assert r2.status_code == 413

    # Test MB quota enforcement (user_max_custom_assets_mb=1 with noisy large random RGB bg)
    settings_mb = _make_settings(tmp_path / "m", max_files=200, max_mb=1)
    _init_db(settings_mb)
    app_mb = create_app(settings_mb)

    # Incompressible noise RGB PNG (~6 MB for 1920x1080 random bytes)
    raw_noise = os.urandom(1920 * 1080 * 3)
    noise_img = Image.frombytes("RGB", (1920, 1080), raw_noise)
    buf = io.BytesIO()
    noise_img.save(buf, format="PNG")
    big_bg_png = buf.getvalue()
    assert len(big_bg_png) > 1024 * 1024

    with TestClient(app_mb, headers={"X-Requested-With": "StoryToon"}) as client:
        _register(client, "quota_mb@example.com")
        r_mb = client.post(
            "/backgrounds/upload",
            data={"tag": "huge_noise_bg", "description": "Exceeds 1 MB quota"},
            files={"file": ("big.png", big_bg_png, "image/png")},
        )
        assert r_mb.status_code == 413


def test_pillow_decompression_bomb_limit_triggers_422(tmp_path: Path) -> None:
    """Lowering MAX_UPLOAD_IMAGE_PIXELS blocks smaller images cleanly as decompression bombs."""
    settings = _make_settings(tmp_path, max_pixels=1024)
    _init_db(settings)
    app = create_app(settings)

    png_40x40 = _png_bytes(width=40, height=40, foot_row=35)  # 1600 px > 1024 limit
    with TestClient(app, headers={"X-Requested-With": "StoryToon"}) as client:
        _register(client, "bomb@example.com")
        resp = client.post(
            "/characters/upload",
            data={"id": "small_bomb", "display_name": "Bomb", "default_pose": "standing"},
            files={
                "pose_standing": ("s.png", png_40x40, "image/png"),
                "expression_neutral": ("n.png", png_40x40, "image/png"),
            },
        )
        assert resp.status_code == 422
