# Deferred Checks (`NOT VERIFIED`)

All checks requiring external accounts, live APIs, Docker, Redis, or Supabase Postgres remain **NOT VERIFIED** under offline-first local development (`DATABASE_URL=sqlite:///./storage/dev.db`, mocked external providers).

## NOT VERIFIED (needs live service)

### Phase 4 (`script_analyzer` — Live LLM Calls)

1. **Live LLM Diagnostic Ping (`backend/scripts/llm_ping.py`)**
   - **Status:** **NOT VERIFIED (needs live service)** — prior diagnostic calls against `gemini-3.8-flash` and `gemini-3.6-flash` reached Google's API and returned transient HTTP `503 UNAVAILABLE` (server-side high demand).
   - **Command (Gemini or Anthropic when `LLM_PROVIDER` and key are configured in `.env`):**
     ```powershell
     cd backend
     .\.venv\Scripts\python.exe scripts\llm_ping.py
     ```
   - **Expected:** `status=OK`, `response_text='OK'`, `finish_reason='STOP'`, non-zero token counts, no leaked keys.

2. **Live Script Analyzer Evaluation (`backend/scripts/evaluate_analyzer.py`)**
   - **Status:** **NOT VERIFIED (needs live service)** — tested with `--mock` only.
   - **Command:**
     ```powershell
     cd backend
     .\.venv\Scripts\python.exe scripts\evaluate_analyzer.py
     ```
   - **Expected:** `samples/hindi_noodle_cart.txt` and `samples/english_evening_tea.txt` produce valid `SceneDocument` output (`status=analyzed`, `remaining_errors=0`, `scenes_gt_3_chars=0`).

3. **Anthropic Live Provider Path (`LLM_PROVIDER=anthropic`)**
   - **Status:** **NOT VERIFIED (needs live service)** — tested with mocked `anthropic` client/errors only.

### Phase 5 (`tts` — Live ElevenLabs & Azure Neural TTS Calls)

1. **ElevenLabs Live Synthesis (`TTS_PROVIDER=elevenlabs`)**
   - **Status:** **NOT VERIFIED (needs live service)** — tested with mocked `httpx.MockTransport` and FFmpeg normalization only.
   - **Expected:** `ElevenLabsProvider.synthesize(...)` with `ELEVENLABS_API_KEY` set returns real MP3 audio normalized to 44.1 kHz mono WAV with measured `ffprobe` duration `> 0`.

2. **Azure Neural TTS Live Synthesis (`TTS_PROVIDER=azure`)**
   - **Status:** **NOT VERIFIED (needs live service)** — tested with mocked `httpx.MockTransport` and FFmpeg normalization only.
   - **Expected:** `AzureTTSProvider.synthesize(...)` with `AZURE_SPEECH_KEY` and `AZURE_SPEECH_REGION` (`centralindia`) synthesizes `hi-IN-MadhurNeural`, `hi-IN-SwaraNeural`, and narrator voices via SSML into normalized 44.1 kHz mono WAVs.

### Phase 7 (`renderer` — Real Live-Voiced Renders & Character Blink Layers)

1. **Blink Layer Rendering (`manifest.json` optional `blink` layer)**
   - **Status:** **NOT VERIFIED (no blink layer in sample manifests)** — skipped cleanly when character manifests omit blink overlays.
2. **End-to-End Render with Live ElevenLabs / Azure Audio**
   - **Status:** **NOT VERIFIED (needs live service)** — Phase 7 smoke renders used `FakeTTSProvider` audio and placeholder PNG/WAV assets.

### Phase 8 (`render_pipeline` — Heavy Remotion Project Renders & Stress Runs)

1. **Real 2-Scene Project Render, Single-Scene Cache-Hit Re-Render & Staged 12/30/60-Scene Stress Tests**
   - **Status:** **NOT VERIFIED (deferred heavy Remotion renders)** — Phase 8 automated checks verified a 60-scene synthetic FFmpeg sync proof (`2,700` frames, uniform `30 fps` PTS, A/V duration within 1 frame, `silencedetect` start/middle/end alignment), per-scene cache invalidation, and mocked API/worker failure-resume and cancel flows. Full Remotion multi-scene render commands are recorded in [docs/TEST_LATER.md](TEST_LATER.md).
2. **Celery/Redis Queue Runner & Postgres Parity for `0003_add_project_render_fields` / `0004_add_users_and_project_owner`**
   - **Status:** **NOT VERIFIED (needs Docker/Redis & Postgres)** — `LocalThreadJobRunner` verified locally on SQLite, and `CeleryJobRunner` verified in Celery `task_always_eager=True` mode only (see Phase 9 below and [docs/TEST_LATER.md](TEST_LATER.md)).

### Phase 9 (`api_auth_and_jobs` — Live Celery/Redis Worker, Distributed Rate Limit & Custom Upload Render)

1. **`CeleryJobRunner` with Live Redis Broker & Worker (`JOB_RUNNER=celery`)**
   - **Status:** **NOT VERIFIED (needs live Redis service)** — tested in `task_always_eager=True` mode with fake providers/subprocesses only; live worker execution, queue cancellation (`revoke`), and Redis broker reconnection remain unverified locally. Commands are in [docs/TEST_LATER.md](TEST_LATER.md).
2. **Multi-Worker Rate Limiting**
   - **Status:** **NOT VERIFIED (single-node in-memory limiter)** — Phase 9 intentionally uses thread-safe in-memory `SlidingWindowRateLimiter` for single-node local runs; horizontal scaling across multiple API workers requires a Redis-backed limiter in a future deployment step.
3. **End-to-End Remotion Render with Custom Uploaded Character & Background (`assets/custom/<user-uuid>/`)**
   - **Status:** **NOT VERIFIED (live Remotion render deferred)** — custom upload validation, polyglot/bomb neutralization, owner isolation, and `TimelineDocument` generation with `custom/<user-uuid>/...` asset keys are verified offline; live Remotion frame rendering with uploaded PNGs is recorded in [docs/TEST_LATER.md](TEST_LATER.md).
4. **Postgres Parity for Migration `0004_add_users_and_project_owner` & Cascade Ownership**
   - **Status:** **NOT VERIFIED (needs Postgres/Supabase)** — tested up/down/up cleanly on SQLite only.

### Phase 10 (`frontend` — Full-Stack Browser & Playwright E2E)

1. **Live Browser Auth Cookie Flow, `@remotion/player` Audio/Media Playback & Playwright E2E**
   - **Status:** **NOT VERIFIED (live backend + browser deferred)** — frontend builds cleanly (`next build` + `remotion bundle`), verifies OpenAPI TypeScript sync (`openapi:check` + backend `test_openapi_sync.py`), and passes unit/component tests against mocked `fetch`. Live full-stack browser verification (`uvicorn` + `next dev`) and optional Playwright E2E steps are recorded in [docs/TEST_LATER.md](TEST_LATER.md).

## Supabase / Real Postgres Checks (`NOT VERIFIED (needs live service)`)

Run before switching production / final verification to Supabase Postgres:

1. **Migrations via Direct or Session Pooler Connection (`sslmode=require`)**
   - Set `DATABASE_URL` to the Supabase **direct** or **session pooler** URL with `sslmode=require` (do not run DDL migrations through the transaction pooler):
     ```text
     postgresql+psycopg://postgres.<project-ref>:<password>@<host>:5432/postgres?sslmode=require
     ```
   - Run:
     ```powershell
     cd backend
     .\.venv\Scripts\python.exe -m alembic upgrade head
     ```
   - Expected: all migrations apply cleanly against Postgres without SQLite-only assumptions.

2. **Transaction Pooler Prepared-Statement Setting**
   - If the runtime application uses Supabase's **transaction pooler** (port `6543` / PgBouncer transaction mode), disable psycopg server-side prepared statements (`prepare_threshold=None` in `connect_args` / connection options).

3. **Full Test Suite Against Real Postgres**
   - Point test `DATABASE_URL` at a dedicated Supabase/Postgres test database with `sslmode=require` and run:
     ```powershell
     cd backend
     .\.venv\Scripts\python.exe -m pytest -v
     ```
   - Expected: all tests pass cleanly against real Postgres.

4. **Supabase Security Hardening**
   - **Enable Row Level Security (RLS) on all tables** in Supabase (`ALTER TABLE ... ENABLE ROW LEVEL SECURITY;`).
   - **Use no `anon` key** in the backend or frontend; StoryToon accesses Postgres strictly from the backend via `DATABASE_URL` (server-side role), never via browser PostgREST.

---

## Docker Checks (`NOT VERIFIED (needs live service)`)

### Phase 1 (`foundation`)

1. **Docker Compose stack startup (`postgres`, `redis`, `backend`)**
   ```powershell
   Copy-Item .env.example .env -ErrorAction SilentlyContinue
   docker compose up -d --build
   docker compose ps
   ```
   Expected: `postgres` and `redis` report `healthy`; `backend` is `running` on port `8000`.

2. **Containerized backend health check (with Postgres and Redis reachable)**
   ```powershell
   curl.exe -sS http://localhost:8000/health
   ```
   Expected: `{"app":"ok","database":"ok","redis":"ok"}`.

3. **Postgres & Redis connectivity from containers**
   ```powershell
   docker compose exec postgres pg_isready -U storytoon -d storytoon
   docker compose exec redis redis-cli ping
   ```
   Expected: `accepting connections` and `PONG`.

4. **Teardown**
   ```powershell
   docker compose down
   ```

### Phase 2 (`asset_library`)

1. **Containerized asset library endpoints and media serving**
   ```powershell
   docker compose up -d --build backend
   curl.exe -sS http://localhost:8000/characters
   curl.exe -sS http://localhost:8000/backgrounds
   curl.exe -sS -I http://localhost:8000/media/assets/characters/ramu/poses/standing.png
   ```
   Expected: `backend` container loads `assets/` cleanly at startup; `/characters` and `/backgrounds` return relative `/media/assets/...` URLs; `/media/assets/...` returns `200 OK` with `image/png`.
