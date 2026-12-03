# StoryToon

Turn a Hindi or English script plus selected characters into an animated 2D cartoon MP4.

## Architecture Pipeline

`Script + Selected Characters` -> `Analyzer (Claude API, strict JSON)` -> `Validator (Pydantic + Asset Library)` -> `TTS per Dialogue Line` -> `Timeline Builder` -> `Remotion Scene Renders` -> `FFmpeg Concat + Music + Watermark` -> `Final MP4`

**Golden rule:** The LLM never invents visuals—it only selects from the fixed asset library (`assets/`).

## Repository Layout

```text
storytoon/
  backend/        # FastAPI app, Pydantic schemas, services, workers, tests
  renderer/       # Remotion (React + TypeScript) scene compositions
  frontend/       # Next.js + Tailwind UI
  assets/         # Characters, backgrounds, SFX, music manifests & media
  storage/        # Generated audio, per-scene clips, final MP4 outputs
  scripts/        # Monorepo verification script (check.ps1)
  docs/           # Specification (BUILD_NOTES.md) & deferred checks
  docker-compose.yml
  .env.example
  CONTEXT.md
```

## Prerequisites

- **Python 3.11+** (verified locally with `py -3.12` / Python `3.12.10`)
- **Node.js 22+** and **npm 10+**
- **FFmpeg** on `PATH`
- **Docker Desktop** (optional; deferred; local development uses SQLite via `DATABASE_URL=sqlite:///./storage/dev.db` and later switches to Supabase Postgres via `DATABASE_URL`)

## Quick Start (Local Development, Phases 1–10)

### 1. Environment Configuration
`DATABASE_URL` is required on backend startup (the backend fails fast with a clear `ConfigurationError` if it is missing or empty). Relative `ASSETS_DIR` (`./assets`), `STORAGE_DIR` (`./storage`), and SQLite paths resolve against the repository root regardless of current working directory. For local development without Docker or Postgres, set `DATABASE_URL=sqlite:///./storage/dev.db` in `.env` (never commit `.env`):

```powershell
Copy-Item .env.example .env
# Edit .env and set: DATABASE_URL=sqlite:///./storage/dev.db
# Optional laptop-safety default: RENDER_COOLDOWN_SEC=5
# Non-development environments (staging/production) also require a strong random JWT_SECRET_KEY (>= 32 chars).
```

### 2. Backend (`backend/`)
```powershell
cd backend
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python --version
pip install -r requirements.lock
.\.venv\Scripts\python.exe -m alembic upgrade head
uvicorn app.main:app --host 127.0.0.1 --port 8000
```
*(Optional background worker when `JOB_RUNNER=celery` and Redis is running; see [docs/TEST_LATER.md](docs/TEST_LATER.md)):*
```powershell
.\.venv\Scripts\celery.exe -A app.workers.celery_app:celery_app worker --loglevel=info
```
Verify `/health`, register/login (all state-changing requests require an `X-Requested-With` header, and `/characters` + `/backgrounds` + project endpoints require the auth cookie):
```powershell
curl.exe -sS http://127.0.0.1:8000/health
# {"app":"ok","database":"ok","redis":"unavailable"}  (or "not_configured" when REDIS_URL is unset)

curl.exe -sS -c cookies.txt -H "X-Requested-With: StoryToon" -H "Content-Type: application/json" `
  -d '{"email":"dev@example.com","password":"strong-password-123"}' http://127.0.0.1:8000/auth/register
curl.exe -sS -b cookies.txt http://127.0.0.1:8000/characters
curl.exe -sS -b cookies.txt http://127.0.0.1:8000/backgrounds
Remove-Item cookies.txt
```
Run the LLM diagnostic ping, script analyzer evaluation, offline Hindi voicing check, or timeline build across `samples/` (use `--mock` / `FakeTTSProvider` offline without live API calls, or configure keys in `.env` for live services):
```powershell
.\.venv\Scripts\python.exe scripts\llm_ping.py --mock
.\.venv\Scripts\python.exe scripts\evaluate_analyzer.py --mock
.\.venv\Scripts\python.exe scripts\voice_sample.py
.\.venv\Scripts\python.exe scripts\timeline_sample.py
```
Regenerate placeholder sample assets if needed:
```powershell
.\.venv\Scripts\python.exe scripts\generate_sample_assets.py
```
Regenerate the Scene, Timeline, and OpenAPI schemas (`docs/scene.schema.json`, `docs/timeline.schema.json`, `docs/openapi.json`) after model or route changes:
```powershell
.\.venv\Scripts\python.exe scripts\export_scene_schema.py
.\.venv\Scripts\python.exe scripts\export_timeline_schema.py
.\.venv\Scripts\python.exe scripts\export_openapi.py
```

### 3. Renderer (`renderer/`)
```powershell
cd renderer
npm ci
npm test
npm run typecheck
npm run lint
npm run format:check
npm run build
```
Render a scene MP4, a full project MP4 (cached per scene + sample-exact FFmpeg concat), a single still PNG, or the offline smoke suite (first render downloads Remotion's Chrome Headless Shell ~131 MiB; outputs must target `storage/output/`):
```powershell
npm run render:scene -- --timeline storage/timelines/hindi_sample.json --scene 1 --out storage/output/scene_1.mp4 --quality draft --subtitles --watermark
npm run render:project -- --timeline storage/timelines/hindi_sample.json --out storage/output/hindi_sample_draft.mp4 --project-id hindi_sample --quality draft --subtitles --watermark
npm run render:still -- --timeline storage/timelines/hindi_sample.json --scene 1 --frame 150 --out storage/output/scene_1_f150.png --subtitles --watermark
npm run render:smoke
```
> Heavy Remotion project renders and staged 12/30/60-scene stress tests are listed in [docs/TEST_LATER.md](docs/TEST_LATER.md).

### 4. Frontend (`frontend/`)
Set `NEXT_PUBLIC_API_URL` (default `http://localhost:8000`) and `NEXT_PUBLIC_MAX_SCRIPT_WORDS` (default `20000`). If backend routes changed, run `npm run openapi:generate` after `export_openapi.py`.
```powershell
cd frontend
npm ci
npm run openapi:check
npm test
npm run typecheck
npm run lint
npm run format:check
npm run build
npm run dev
```
Open `http://localhost:3000` (routes: `/login`, `/register`, `/`, `/projects/new`, `/projects/[id]/editor`, `/projects/[id]/generate`, `/studio`).

### 5. Run All Checks Together
From the repository root:
```powershell
npm run check
# or directly:
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/check.ps1
```

## Quick Start (Docker Compose — Postgres, Redis, Backend)
> See [docs/DEFERRED_CHECKS.md](docs/DEFERRED_CHECKS.md) for verification commands once Docker Desktop is installed.

```powershell
Copy-Item .env.example .env
docker compose up --build
```
