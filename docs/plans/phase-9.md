# Phase 9 Plan: API, Auth & Jobs (Offline-First)

## Scope
Implement user authentication, project & media ownership isolation, consistent error envelopes, full project/scene CRUD, unified `ProjectJobRunner` (`LocalThreadJobRunner` pipeline + `CeleryJobRunner`), DEV-only OpenAPI docs, and Character Studio asset uploads under per-user isolation and quotas.

## Key Technical Decisions
- **Passwords & Tokens:** `pwdlib==0.4.2` (`Argon2Hasher`) with constant-time dummy verification on unknown email and generic `401` errors; `PyJWT==2.15.1` (`HS256`, 30-min expiry) stored in `httpOnly`, `SameSite=Lax` cookie (`Secure` via `AUTH_COOKIE_SECURE`). Non-dev (`production`, `staging`) fails fast if `JWT_SECRET_KEY` is missing, `< 32` chars, or a known placeholder.
- **CSRF & CORS:** All state-changing methods (`POST`, `PUT`, `PATCH`, `DELETE`) require a non-empty `X-Requested-With` header (`403` if missing). CORS restricts `allow_origins` to `BACKEND_CORS_ORIGINS` with `allow_credentials=True`.
- **Rate Limiter Justification:** A small thread-safe in-memory sliding-window limiter (`backend/app/services/rate_limit.py`) with bounded bucket eviction is used for `/auth/register` and `/auth/login` (`429` + `Retry-After`) instead of `slowapi`, avoiding extra dependency/middleware coupling in single-node Phase 9 (Redis-backed multi-worker rate limiting deferred to Phase 10+ in `docs/DEFERRED_CHECKS.md`).
- **Ownership & Media:** `users` table + non-null indexed `projects.user_id` FK (`0004_add_users_and_project_owner.py`, purging pre-auth unowned dev rows). All project/media/render/job endpoints enforce `project.user_id == current_user.id` and return `404` otherwise. Audio and output MP4s are served only via `/projects/{id}/media/audio/{filename}` and `/projects/{id}/render/download` (plus `/projects/{id}/download`), while legacy `/media/storage/...` routes are disabled (`404`) unless `ENABLE_DEV_PUBLIC_MEDIA=true` in dev.
- **Jobs:** `ProjectJobRunner` interface implemented by `LocalThreadJobRunner` (extended with resumable `analyze -> voice -> timeline -> render` pipeline via `POST /projects/{id}/generate`, `POST /projects/{id}/cancel`, `GET /projects/{id}/status`, and startup stale-job recovery) and `CeleryJobRunner` (`JOB_RUNNER=local|celery`, `celery==5.7.0`, `redis==8.2.0`), tested in `task_always_eager=True` mode with fakes.
- **Uploads:** `POST /characters/upload` and `POST /backgrounds/upload` validate slugs (`^[a-z0-9_]{2,40}$`), byte size caps, PNG magic bytes, `MAX_IMAGE_PIXELS` bomb limits, Pillow decode + clean PNG re-encoding (neutralizing polyglots), RGBA/size/foot-anchor alignment, no overwrite (`409`), per-user quotas, and atomic writes under `assets/custom/<user-uuid>/`.

## Sub-Steps
1. **Sub-step 1:** Pin deps & lockfile (`pip check`), `Settings` & error envelope, `User` model & Alembic `0004`, auth/CSRF/rate-limit/DEV-OpenAPI + auth/migration tests.
2. **Sub-step 2:** Ownership across all project/media routes, project CRUD (`list`, `PATCH`, `DELETE` cascade, `PUT /scenes`), pipeline `LocalThreadJobRunner` + `CeleryJobRunner`, OpenAPI parametrised ownership walker + lifecycle tests.
3. **Sub-step 3:** Character & background upload validation/quotas/atomic manifests, per-user `AssetLibrary` isolation, hostile upload tests.
4. **Sub-step 4:** Update `CONTEXT.md`, `README.md`, `docs/DEFERRED_CHECKS.md`, `docs/TEST_LATER.md`, run full `npm run check` once, and commit.
