# StoryToon Context

## Project Overview
StoryToon turns a Hindi or English script plus selected characters into an animated 2D cartoon MP4.

- **Golden rule:** The LLM never invents visuals. It only chooses from a fixed asset library (`assets/` characters, poses, expressions, backgrounds, SFX, and music).
- **Architecture pipeline:**
  `Script + Selected Characters` -> `Analyzer (Claude API, strict JSON)` -> `Validator (Pydantic + Asset Library)` -> `TTS per Dialogue Line (ElevenLabs / Azure Neural TTS, FFmpeg loudnorm, ffprobe duration)` -> `Timeline Builder (timeline.json in frames)` -> `Remotion Renderer (scene by scene, parallel)` -> `FFmpeg Concat + Music + Watermark` -> `Final MP4`
- **Tech stack:**
  - Backend: Python 3.12 (`3.11+`), FastAPI `0.165.0`, Pydantic `2.14.4`, SQLAlchemy `2.1.9`, Alembic `1.20.1`, Celery `5.7.0`, Redis `7.0.1`, Postgres `16`
  - Renderer: Remotion `4.0.548` (React `19.3.1`, TypeScript `5.9.3`), FFmpeg `8.1`
  - Frontend: Next.js `16.4.6`, Tailwind CSS `4.3.5`, TanStack Query `5.108.4`
  - LLM: Anthropic Claude API
  - Storage: local `storage/` in development, optional S3-compatible bucket in production

## Repository Layout
```text
StoryToon/
  AGENTS.md
  CONTEXT.md
  README.md
  package.json
  .env.example
  .gitignore
  .prettierrc.json
  .prettierignore
  docker-compose.yml
  scripts/
    check.ps1
  docs/
    BUILD_NOTES.md
    DEFERRED_CHECKS.md
  backend/
    app/ (main.py, config.py, health.py, api/, services/, models/, schemas/, workers/)
    tests/
    Dockerfile
    pyproject.toml
    requirements.txt
    requirements.lock
  renderer/
    src/ (index.ts, Root.tsx, compositions/, components/, lib/)
    package.json
    package-lock.json
    tsconfig.json
    eslint.config.mjs
    remotion.config.ts
  frontend/
    src/app/ (layout.tsx, page.tsx, globals.css)
    package.json
    package-lock.json
    tsconfig.json
    next.config.ts
    postcss.config.mjs
    eslint.config.mjs
  assets/
    characters/
    backgrounds/
    sfx/
    music/
  storage/
    audio/
    scenes/
    output/
```

## Phase Log

### Phase 1: Foundation (Completed in no-Docker mode)
- **Built:**
  - Root `AGENTS.md`, `CONTEXT.md`, `README.md`, `package.json`, `.gitignore`, `.env.example`, `.prettierrc.json`, `.prettierignore`, `docker-compose.yml`, `scripts/check.ps1`, `docs/DEFERRED_CHECKS.md`.
  - `backend/`: Python 3.12.10 virtualenv (`.venv`), `pyproject.toml`, exact pins (`requirements.txt`, `requirements.lock`), `app/config.py` (`Settings` with required `DATABASE_URL`, `ConfigurationError` fail-fast loader, `SecretStr` redaction), `app/health.py` (non-crashing TCP/PING probes returning `"ok"`, `"unavailable"`, or `"not_configured"`), `app/main.py` (`GET /health` -> `{"app": "ok", "database": ..., "redis": ...}`), and `tests/test_health.py`.
  - `renderer/`: Remotion `4.0.548` TypeScript (`5.9.3`) project with `EmptyComposition`, ESLint (`9.39.5`) + Prettier (`3.10.1`), and `package-lock.json`.
  - `frontend/`: Next.js `16.4.6` + Tailwind CSS `4.3.5` + TanStack Query `5.108.4` home page, ESLint (`9.39.5`) + Prettier (`3.10.1`), and `package-lock.json`.
  - Empty `assets/` and `storage/` directory structures preserved with `.gitkeep`.
- **Decisions made:**
  - **No-Docker mode (Phases 1–3):** Docker Compose and Dockerfile are written, not executed yet; all Docker checks are recorded in `docs/DEFERRED_CHECKS.md`.
  - **Postgres from Phase 4:** Projects will persist in Postgres starting in Phase 4 (`analyzer`), with JWT auth added in Phase 9 (`API and jobs`); `assets/` manifests remain the source of truth on disk.
  - **Dependency pins & TypeScript 5.x:** Exact package versions pinned with committed lockfiles; `typescript@5.9.3` chosen over 7.x; `redis==7.0.1` pinned for `celery==5.7.0` / `kombu` `<7.1` compatibility; `eslint@9.39.5` pinned to eliminate `eslint-config-next` transitive peer-dependency (`eslint-plugin-react`, `eslint-plugin-jsx-a11y`, `eslint-plugin-import`) `ERESOLVE` overrides cleanly.
  - **Fail-fast config & resilient `/health`:** `DATABASE_URL` is required at startup (`ConfigurationError` if missing); `/health` never crashes when Postgres or Redis are unreachable and reports `"ok"`, `"unavailable"`, or `"not_configured"`.
  - **Python interpreter:** Default `python` on Windows PATH is `3.10.0`; `py -3.12` (`3.12.10`) is used to create `backend/.venv`.
- **How to run:** See `README.md` or run `npm run check` (`scripts/check.ps1`) from the repo root.
- **Known issues / deferred checks:**
  - Docker Desktop is not yet installed locally (`docker` CLI not present). All Docker checks (`docker compose up`, Postgres/Redis containers, containerized `/health` with reachable DB/Redis) are deferred to `docs/DEFERRED_CHECKS.md`.
  - `eslint@9.39.5` prints a deprecation warning during `npm install`/`npm ci` because ESLint 9 reached EOL; pinned intentionally until `eslint-config-next`'s transitive plugins (`eslint-plugin-react`, `eslint-plugin-jsx-a11y`, `eslint-plugin-import`) support ESLint 10.
  - `starlette.testclient` logs a deprecation notice (`Using httpx with starlette.testclient is deprecated; install httpx2 instead`) during `pytest`; non-blocking in Phase 1.
