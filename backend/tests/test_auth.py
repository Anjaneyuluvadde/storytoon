import secrets
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal

import jwt
import pytest
from alembic.config import Config
from fastapi.testclient import TestClient

from alembic import command
from app.config import REPO_ROOT, ConfigurationError, Settings, load_settings
from app.main import create_app


def _make_settings(
    tmp_path: Path,
    *,
    app_env: Literal["development", "staging", "production", "test"] = "test",
    auth_cookie_secure: bool = False,
    rate_limit_max: int = 10,
    jwt_secret: str | None = None,
) -> Settings:
    resolved_jwt = jwt_secret if jwt_secret is not None else secrets.token_urlsafe(48)
    storage_dir = tmp_path / "storage"
    for sub in ("audio", "timelines", "scenes", "output"):
        (storage_dir / sub).mkdir(parents=True, exist_ok=True)
    db_path = storage_dir / "auth_test.db"
    return Settings(
        app_env=app_env,
        database_url=f"sqlite:///{db_path.as_posix()}",
        assets_dir=REPO_ROOT / "assets",
        storage_dir=storage_dir,
        jwt_secret_key=resolved_jwt,
        auth_cookie_secure=auth_cookie_secure,
        auth_rate_limit_max_attempts=rate_limit_max,
        auth_rate_limit_window_sec=60,
        _env_file=None,
    )


def _init_db(settings: Settings) -> None:
    backend_dir = Path(__file__).resolve().parents[1]
    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    cfg.set_main_option("sqlalchemy.url", settings.database_url)
    cfg.set_main_option("storytoon.storage_dir", str(settings.storage_dir))
    command.upgrade(cfg, "head")


def test_auth_register_login_me_logout_and_cookie_flags(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path, auth_cookie_secure=True)
    _init_db(settings)
    app = create_app(settings)

    with TestClient(app, base_url="https://testserver") as client:
        # Unauthenticated /auth/me -> 401 structured error.
        me_unauth = client.get("/auth/me")
        assert me_unauth.status_code == 401
        assert me_unauth.json()["error"]["code"] == "unauthenticated"

        # Register normalizes email to lowercase and sets httpOnly SameSite=Lax Secure cookie.
        reg = client.post(
            "/auth/register",
            json={"email": "  Alice@Example.COM ", "password": "strong-password-123"},
            headers={"X-Requested-With": "StoryToon"},
        )
        assert reg.status_code == 201
        assert reg.json()["email"] == "alice@example.com"
        assert "password_hash" not in reg.json()

        set_cookie = reg.headers.get("set-cookie", "")
        assert "storytoon_session=" in set_cookie
        assert "httponly" in set_cookie.lower()
        assert "samesite=lax" in set_cookie.lower()
        assert "secure" in set_cookie.lower()

        # Token has 30-min expiration and valid sub.
        token_cookie = client.cookies.get("storytoon_session")
        assert token_cookie is not None
        decoded = jwt.decode(
            token_cookie,
            settings.get_jwt_secret(),
            algorithms=["HS256"],
        )
        assert decoded["sub"] == reg.json()["id"]
        assert 25 * 60 <= int(decoded["exp"]) - int(decoded["iat"]) <= 30 * 60

        # /auth/me returns authenticated user.
        me = client.get("/auth/me")
        assert me.status_code == 200
        assert me.json()["email"] == "alice@example.com"

        # Duplicate email -> 409.
        dup = client.post(
            "/auth/register",
            json={"email": "alice@example.com", "password": "another-password-123"},
            headers={"X-Requested-With": "StoryToon"},
        )
        assert dup.status_code == 409
        assert dup.json()["error"]["code"] == "email_already_registered"

        # Logout clears session.
        out = client.post("/auth/logout", headers={"X-Requested-With": "StoryToon"})
        assert out.status_code == 200
        assert client.get("/auth/me").status_code == 401

        # Generic login error for both wrong password and unknown email.
        bad_pw = client.post(
            "/auth/login",
            json={"email": "alice@example.com", "password": "wrong-password"},
            headers={"X-Requested-With": "StoryToon"},
        )
        bad_email = client.post(
            "/auth/login",
            json={"email": "nobody@example.com", "password": "wrong-password"},
            headers={"X-Requested-With": "StoryToon"},
        )
        assert bad_pw.status_code == 401
        assert bad_email.status_code == 401
        assert bad_pw.json() == bad_email.json()
        assert bad_pw.json()["error"]["code"] == "invalid_credentials"

        # Successful login restores session.
        ok_login = client.post(
            "/auth/login",
            json={"email": "ALICE@example.com", "password": "strong-password-123"},
            headers={"X-Requested-With": "StoryToon"},
        )
        assert ok_login.status_code == 200
        assert client.get("/auth/me").status_code == 200

        # Expired JWT cookie is rejected with 401 session_expired.
        expired_payload = {
            "sub": reg.json()["id"],
            "type": "access",
            "iat": int((datetime.now(UTC) - timedelta(minutes=60)).timestamp()),
            "exp": int((datetime.now(UTC) - timedelta(minutes=1)).timestamp()),
        }
        expired_tok = jwt.encode(expired_payload, settings.get_jwt_secret(), algorithm="HS256")
        client.cookies.clear()
        client.cookies.set("storytoon_session", expired_tok)
        exp_resp = client.get("/auth/me")
        assert exp_resp.status_code == 401
        assert exp_resp.json()["error"]["code"] == "session_expired"


def test_login_constant_time_dummy_verify_runs_for_missing_user(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _make_settings(tmp_path)
    _init_db(settings)
    app = create_app(settings)

    calls: list[str | None] = []
    from app.services import auth as auth_svc

    orig = auth_svc.verify_password_with_dummy

    def spy_verify(password: str, stored_hash: str | None) -> tuple[bool, str | None]:
        calls.append(stored_hash)
        return orig(password, stored_hash)

    monkeypatch.setattr("app.api.auth.verify_password_with_dummy", spy_verify)

    with TestClient(app, base_url="https://testserver") as client:
        resp = client.post(
            "/auth/login",
            json={"email": "missing@example.com", "password": "some-password"},
            headers={"X-Requested-With": "StoryToon"},
        )
        assert resp.status_code == 401
        assert calls == [None]


def test_csrf_header_required_and_cors_configured(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    _init_db(settings)
    app = create_app(settings)

    with TestClient(app, base_url="https://testserver") as client:
        # Missing X-Requested-With on POST -> 403 CSRF error.
        missing_csrf = client.post(
            "/auth/register",
            json={"email": "bob@example.com", "password": "strong-password-123"},
        )
        assert missing_csrf.status_code == 403
        assert missing_csrf.json()["error"]["code"] == "csrf_header_required"

        # CORS allows configured origin with credentials, rejects untrusted origin.
        allowed = client.options(
            "/auth/login",
            headers={
                "Origin": "http://localhost:3000",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "Content-Type, X-Requested-With",
            },
        )
        assert allowed.headers.get("access-control-allow-origin") == "http://localhost:3000"
        assert allowed.headers.get("access-control-allow-credentials") == "true"

        denied = client.options(
            "/auth/login",
            headers={
                "Origin": "https://evil.example",
                "Access-Control-Request-Method": "POST",
            },
        )
        assert "access-control-allow-origin" not in denied.headers


def test_auth_rate_limit_enforced_on_register_and_login(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path, rate_limit_max=2)
    _init_db(settings)
    app = create_app(settings)

    with TestClient(app, base_url="https://testserver") as client:
        for idx in range(2):
            r = client.post(
                "/auth/register",
                json={"email": f"u{idx}@example.com", "password": "strong-password-123"},
                headers={"X-Requested-With": "StoryToon"},
            )
            assert r.status_code == 201

        limited_reg = client.post(
            "/auth/register",
            json={"email": "u2@example.com", "password": "strong-password-123"},
            headers={"X-Requested-With": "StoryToon"},
        )
        assert limited_reg.status_code == 429
        assert limited_reg.json()["error"]["code"] == "rate_limited"
        assert "Retry-After" in limited_reg.headers

        for _ in range(2):
            r = client.post(
                "/auth/login",
                json={"email": "u0@example.com", "password": "wrong"},
                headers={"X-Requested-With": "StoryToon"},
            )
            assert r.status_code == 401

        limited_login = client.post(
            "/auth/login",
            json={"email": "u0@example.com", "password": "wrong"},
            headers={"X-Requested-With": "StoryToon"},
        )
        assert limited_login.status_code == 429


def test_non_dev_rejects_missing_or_weak_jwt_secret_and_disables_openapi(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:p@localhost:5432/db")
    monkeypatch.setenv("APP_ENV", "production")

    for bad_secret in ("", "short", "storytoon-dev-secret-change-me-please-12345"):
        monkeypatch.setenv("JWT_SECRET_KEY", bad_secret)
        with pytest.raises(ConfigurationError, match="JWT_SECRET_KEY"):
            load_settings(env_file=tmp_path / "missing.env")

    strong_settings = _make_settings(tmp_path, app_env="production")
    _init_db(strong_settings)
    prod_app = create_app(strong_settings)
    with TestClient(prod_app) as prod_client:
        assert prod_client.get("/openapi.json").status_code == 404
        assert prod_client.get("/docs").status_code == 404
        assert prod_client.get("/redoc").status_code == 404

    dev_settings = _make_settings(tmp_path, app_env="development", auth_cookie_secure=False)
    dev_app = create_app(dev_settings)
    with TestClient(dev_app) as dev_client:
        assert dev_client.get("/openapi.json").status_code == 200
        assert dev_client.get("/docs").status_code == 200
        reg_dev = dev_client.post(
            "/auth/register",
            json={"email": "dev@example.com", "password": "strong-password-123"},
            headers={"X-Requested-With": "StoryToon"},
        )
        assert reg_dev.status_code == 201
        assert "secure" not in reg_dev.headers.get("set-cookie", "").lower()
