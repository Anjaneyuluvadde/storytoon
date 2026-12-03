# StoryToon Context

## Project Overview
StoryToon turns a Hindi or English script plus selected characters into an animated 2D cartoon MP4.

- **Golden rule:** The LLM never invents visuals. It only chooses from a fixed asset library (`assets/` characters, poses, expressions, backgrounds, SFX, and music).
- **Security boundary:** **Remotion Studio and renderer processes must never be exposed publicly** (they run strictly as internal/local worker tooling).
- **Architecture pipeline:**
  `Script + Selected Characters` -> `Analyzer (LLMProvider: Gemini / Anthropic, strict JSON)` -> `Validator (Pydantic + Asset Library)` -> `TTS per Dialogue Line (ElevenLabs / Azure Neural TTS, FFmpeg loudnorm, ffprobe duration)` -> `Timeline Builder (timeline.json in frames)` -> `Remotion Renderer (scene by scene, parallel)` -> `FFmpeg Concat + Music + Watermark` -> `Final MP4`
- **Tech stack:**
  - Backend: Python 3.12 (`3.11+`), FastAPI `0.165.0`, Pydantic `2.14.4`, Pillow `13.0.0`, SQLAlchemy `2.1.9`, Alembic `1.20.1`, `psycopg[binary]` `3.3.9`, `google-genai` `3.6.1`, `anthropic` `2.16.0`, Celery `5.7.0` (Phase 9+), Redis `7.0.1` (Phase 9+), SQLite local dev (`storage/dev.db`) -> Supabase Postgres (final)
  - Renderer: Remotion `4.0.548` (React `19.3.1`, TypeScript `5.9.3`), FFmpeg `8.1`
  - Frontend: Next.js `16.4.6`, Tailwind CSS `4.3.5`, TanStack Query `5.108.4`
  - LLM: Google Gemini (`google-genai`, default) / Anthropic Claude (`anthropic`) behind `LLMProvider`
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
    TEST_LATER.md
    plans/
    scene.schema.json
    timeline.schema.json
  backend/
    app/ (main.py, config.py, db.py, health.py, api/, services/, models/, schemas/, prompts/, workers/)
    alembic/ (env.py, script.py.mako, versions/)
    scripts/ (generate_sample_assets.py, export_scene_schema.py, export_timeline_schema.py, evaluate_analyzer.py, llm_ping.py, voice_sample.py, timeline_sample.py)
    tests/
    alembic.ini
    Dockerfile
    pyproject.toml
    requirements.txt
    requirements.lock
  samples/
    hindi_noodle_cart.txt
    english_evening_tea.txt
  renderer/
    src/ (index.ts, Root.tsx, config/animation.ts, compositions/, components/, lib/, cli/)
    tests/ (timeline.test.ts, animation.test.ts, staging.test.ts, process.test.ts, render_pipeline.test.ts)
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
    characters/<id>/ (manifest.json, poses/, expressions/)
    backgrounds/ (manifest.json, *.png)
    sfx/ (manifest.json, *.wav)
    music/ (manifest.json, *.wav)
  storage/
    audio/
    timelines/
    scenes/
    output/
```

## Phase Log

### Phase 1: Foundation (Completed in no-Docker mode)
- **Built:** Root docs/configs (`AGENTS.md`, `CONTEXT.md`, `README.md`, `.gitignore`, `.env.example`, `.prettierrc.json`, `docker-compose.yml`, `scripts/check.ps1`, `docs/DEFERRED_CHECKS.md`), `backend/` (`Settings`, `ConfigurationError` fail-fast, `/health` reporting `app`/`database`/`redis`), `renderer/` (`EmptyComposition`), and `frontend/` (home page).
- **Decisions made:** No-Docker mode for Phases 1–3; Postgres from Phase 4 and JWT auth in Phase 9; exact pins with committed lockfiles; `typescript@5.9.3`, `redis==7.0.1`, `eslint@9.39.5`.
- **Renderer `ws` audit fix:** Added `"overrides": { "ws": "8.23.1" }` in `renderer/package.json` while keeping all `@remotion/*` packages at `4.0.548`, resolving `GHSA-37g9-w4hg-h9qr` (`npm audit` -> 0 vulnerabilities).

### Phase 2: Asset Library (Completed in no-Docker mode)
- **Built:**
  - `backend/scripts/generate_sample_assets.py` (deterministic Pillow + stdlib `wave` generator) creating 2 sample characters (`ramu`, `sita`) with 6 poses (`256x384` RGBA PNGs, aligned foot anchor row `350`), 5 expressions (`neutral`, `happy`, `angry`, `sad`, `surprised`), and `mouth_open`/`mouth_closed` overlays; 5 sample `1920x1080` backgrounds (`village_road_day`, `shop_interior`, `night_street`, `banyan_tree`, `home_interior_lamp`); 2 SFX (`birds`, `door_knock`); and 3 music loops (`light_village`, `tense`, `sad`).
  - `backend/app/schemas/assets.py`: Pydantic manifest and public response models (`CharacterManifest`, `VoiceConfig`, `BackgroundManifestItem`, `SfxManifestItem`, `MusicManifestItem`, `CharacterResponse`, `BackgroundResponse`).
  - `backend/app/services/asset_library.py`: `AssetLibrary` startup loader & validator enforcing slug IDs, duplicate ID/tag rejection, traversal/symlink-escape rejection (`resolve_safe_asset_path`), file existence, RGBA PNG & canvas size matching across poses/expressions/mouths, `<=2px` foot-anchor row alignment, and `>=1920x1080` backgrounds.
  - `backend/app/api/assets.py`: `GET /characters`, `GET /backgrounds` (returning relative `/media/assets/...` forward-slash URLs only), and `GET /media/assets/{path:path}` (strictly scoped to `assets/`, returning 400 on traversal/`%2e%2e`/symlinks and 404 on missing files).
  - `backend/app/config.py` & `.env.example`: Added per-provider, per-language narrator voice settings (`NARRATOR_VOICE_{ELEVENLABS,AZURE}_{HI,EN}`) and `Settings.get_narrator_voice()`.
  - `backend/tests/test_asset_library.py`: Tests covering missing files, duplicate IDs/tags, foot-anchor & overlay size mismatch, relative forward-slash URLs, `/media/assets` serving, `%2e%2e` traversal, and symlink escape rejection.
- **Decisions made:**
  - Narrator voices live in backend config (`Settings`) rather than `assets/characters/`, keeping `assets/characters/` strictly for visible characters.
  - Added `pillow==13.0.0` to `backend/requirements.txt` and refreshed `backend/requirements.lock` (UTF-8 without BOM via Python `pip freeze`).
  - Updated `.gitignore` with `!assets/**/*.wav` so sample SFX and music `.wav` files under `assets/` are tracked while generated audio elsewhere remains ignored.
- **How to run:** See `README.md` or run `npm run check` (`scripts/check.ps1`) from the repo root.
- **Known issues / deferred checks:**
  - Docker Desktop is not yet installed locally (`docker` CLI not present). All Docker checks (`docker compose up`, Postgres/Redis containers, containerized `/health` with reachable DB/Redis) remain deferred in `docs/DEFERRED_CHECKS.md`.
  - `eslint@9.39.5` prints an EOL deprecation warning during `npm ci`; pinned intentionally until `eslint-config-next`'s transitive plugins support ESLint 10.
  - `starlette.testclient` logs a deprecation notice (`Using httpx with starlette.testclient is deprecated; install httpx2 instead`) during `pytest`; non-blocking.

### Phase 3: Schemas (Completed in no-Docker mode)
- **Built:**
  - `backend/app/schemas/scene.py`: Strict Pydantic v2 models (`SceneDocument`, `Scene`, `SceneCharacter`, `DialogueLine`) and `StrEnum` types (`Position`, `Camera`, `TimeOfDay`, `Emotion`) matching the Scene JSON contract with `extra="forbid"`, `allow_inf_nan=False`, `Scene.id >= 1`, non-empty `title`/`speaker`/`id`/`background`, optional TTS/timeline fields (`audio_path`, `duration_sec`, `start_sec`, `start_frame`, `end_frame`) with `>= 0` and `end_frame >= start_frame` checks.
  - `backend/app/services/asset_library.py`: Added public accessors (`list_sfx`, `list_music`, `get_character`, `has_character`, `get_background`, `has_background`, `has_sfx`, `has_music`).
  - `backend/app/services/scene_validator.py`: Added `parse_scene_document` (handles malformed JSON and formats Pydantic errors with field paths), `validate_against_library` (checks max 3 chars/scene, duplicate chars/scenes, unknown IDs/tags/poses/expressions, narrator-exempt speaker presence & `DialogueLine.action` pose check, empty text/dialogue), and `apply_scene_defaults` (non-mutating, idempotent asset fallback repair + dropping unknown characters, leaving structural/content errors for re-validation).
  - `backend/scripts/export_scene_schema.py` & `docs/scene.schema.json`: Deterministic JSON Schema export (UTF-8 without BOM, LF endings, sorted keys, `ensure_ascii=False`).
  - `backend/tests/test_scene_schema.py` & `backend/tests/test_asset_library.py`: 25 new schema/validator tests (including Hindi Devanagari JSON round-trip and schema freshness) plus public accessor tests.
- **Decisions made:**
  - Empty dialogue `text` and empty `Scene.dialogue` are allowed structurally at Pydantic parse time so `validate_against_library` reports them as readable errors without raising; enum values, extra fields, `Scene.id >= 1`, timing ranges, and required non-empty identifiers remain strict at parse time.
  - `apply_scene_defaults` drops unknown characters and repairs invalid asset references deterministically (tie-breaking backgrounds alphabetically by tag) while never inventing characters or auto-fixing structural/dialogue-content errors.

### Database Layer Prep (SQLite Local Mode for Phases 4–8 -> Supabase Postgres)
- **Built:**
  - `backend/app/db.py`: Portable SQLAlchemy `Base`, safe `resolve_database_url` (constraining local SQLite DB files inside `storage/`), `create_db_engine` (SQLite `PRAGMA foreign_keys=ON` / `busy_timeout=5000` and Postgres `connect_timeout`), `get_engine`, `get_session_factory`, `get_db_session`, and `ping_database` (`SELECT 1`).
  - `backend/app/health.py`: Replaced raw TCP socket database check with real SQLAlchemy `SELECT 1` via `ping_database`.
  - `.env` (local, gitignored) configured with `DATABASE_URL=sqlite:///./storage/dev.db`; `.gitignore` updated with `*.db*` patterns.
  - Installed and pinned `sqlalchemy==2.1.9`, `alembic==1.20.1`, `psycopg[binary]==3.3.9`, and `anthropic==2.16.0` in `backend/requirements.txt` and `backend/requirements.lock` (UTF-8 without BOM).
- **Decisions made:**
  - Local development uses `sqlite:///./storage/dev.db` through Phase 8, using strictly portable SQLAlchemy column types (`String`, `Text`, `JSON`, `DateTime(timezone=True)`, `Uuid`) and Alembic batch mode so switching to Supabase Postgres is only a `DATABASE_URL` change.
  - Redis and Celery remain optional / not required until Phase 9.
  - Docker and Supabase Postgres checks (`sslmode=require`, `alembic upgrade head`, RLS, `prepare_threshold=None` for transaction pooler) are tracked as `NOT VERIFIED` in `docs/DEFERRED_CHECKS.md`.

### Phase 4: Script Analyzer & Projects Persistence (Completed in SQLite local mode)
- **Built:**
  - `backend/app/config.py`, `.env.example`, `.env`: Updated `ANTHROPIC_MODEL` to `claude-sonnet-5-5` (verified against Anthropic docs and `anthropic==2.16.0` `Model` types) and added `MAX_SCRIPT_WORDS` (default `20000`), `ANALYZER_TIMEOUT_SEC` (`60`), and `ANALYZING_STALE_TIMEOUT_SEC` (`300`).
  - `backend/app/models/project.py`, `backend/alembic.ini`, `backend/alembic/env.py`, `backend/alembic/versions/0001_create_projects_table.py`: Portable `Project` model (`id`, `title`, `script`, `language`, `selected_characters`, `status`, `scene_json`, `timeline_json`, `warnings`, `error_message`, `created_at`, `updated_at`) with `UTCDateTime` normalizing timestamps to UTC and batch-mode Alembic migrations.
  - `backend/app/prompts/analyze_script.txt` & `backend/app/services/analyzer.py`: Editable prompt template with `<script_text>` untrusted-input delimiters; paragraph-aligned chunking above 1,500 words with running story state; up to 2 retries on parse/library errors; fallback `apply_scene_defaults`; sequential scene renumbering; and strict validation gate (`status="analyzed"` only when `validate_against_library` returns `[]`, `"needs_review"` with `warnings` if errors remain, `"failed"` only on API errors, bad JSON after retries, or unusable output).
  - `backend/app/schemas/projects.py` & `backend/app/api/projects.py`: Plain `def` endpoints `POST /projects`, `GET /projects/{id}`, and `POST /projects/{id}/analyze` (threadpool, atomic `analyzing` claim returning `409` on active run and allowing re-analysis past stale timeout, redacted API errors).
  - `samples/` (`hindi_noodle_cart.txt`, `english_evening_tea.txt`) & `backend/scripts/evaluate_analyzer.py` (`--mock` and live modes).
  - `backend/tests/test_migrations.py` & `backend/tests/test_analyzer.py`: Migration upgrade/downgrade + UTC round-trip tests and mocked analyzer/API/prompt-injection/secret-redaction tests.
- **Decisions made:**
  - Plain `def` endpoints keep synchronous DB and LLM SDK calls off the FastAPI async event loop.
  - Added provider-agnostic LLM layer (`backend/app/services/llm/`: `LLMProvider` protocol, `AnthropicProvider`, `GeminiProvider` via `google-genai==3.6.1`, `create_llm_provider`), configured via `LLM_PROVIDER` (`gemini` default, `anthropic` supported), `LLM_MODEL` (`gemini-3.8-flash` default for Gemini, `claude-sonnet-5-5` for Anthropic), `LLM_MAX_OUTPUT_TOKENS` (`16000`), `LLM_THINKING_LEVEL` (`low`), and `LLM_TRANSIENT_MAX_ATTEMPTS` (`3`).
  - Added bounded transient retry (`429`, `500`, `503`, `504`, timeouts, connection errors) with jittered `~2s`/`~5s` backoff and `Retry-After` (capped at `30s`), strict `MAX_TOKENS`/`max_tokens` truncation errors (never sent to JSON parser), empty/thinking-only errors, and `sk-ant-*`/`AIza*` secret redaction.
  - Added `backend/scripts/llm_ping.py` (`--mock` and live modes).
  - **Offline-first mode:** Live LLM calls (`llm_ping.py`, `evaluate_analyzer.py`), Docker, Redis, and Supabase Postgres remain **NOT VERIFIED** and are tracked in `docs/DEFERRED_CHECKS.md`. All automated verification runs against fakes/mocks (`75`+ backend unit tests).

### Phase 5: TTS & Voicing Service (Completed in offline-first SQLite mode)
- **Built:**
  - `backend/app/services/http_retry.py`: Shared bounded transient retry (`429`, `500`, `503`, `504`, timeouts/transport errors, `Retry-After` capped at `30s`), `redact_secret` (`sk-ant-*`, `AIza*`, `sk_*`, plus configured keys), and truncated error formatting (`<= 300` chars).
  - `backend/app/services/tts/`: `TTSProvider` (`synthesize(text, voice, language) -> TTSResult`), `FakeTTSProvider` (proportional soft-tone WAV via stdlib `wave` + FFmpeg `loudnorm` + `ffprobe`), `ElevenLabsProvider` (plain `httpx` REST `/v1/text-to-speech/{voice_id}?output_format=mp3_44100_128`, omitting `language_code` for `eleven_multilingual_v2` and sending it only for models supporting explicit enforcement such as `eleven_turbo_v2_5` / `eleven_flash_v2_5`), `AzureTTSProvider` (plain `httpx` REST `/cognitiveservices/v1` with `riff-44100hz-16bit-mono-pcm`, region validation `^[a-z0-9-]+$`, voice ID validation, XML-escaped SSML), `audio_processing.py` (FFmpeg `loudnorm` to 44.1 kHz mono PCM WAV via atomic temp files, `ffprobe` duration `> 0`, SHA-256 content-hash cache under `storage/audio/`), and `factory.py`.
  - `backend/app/services/voicer.py`: Cost guard (`MAX_TTS_CHARACTERS_PER_PROJECT`, default `20000`), per-line Devanagari detection for `language="auto"`, single `TTS_PROVIDER` per project for all lines (narrator from config, characters from `voices` map in `manifest.json`, `"fake"` needing no voice), pre-synthesis check failing clearly if any character lacks a voice for the selected live provider, storage-relative forward-slash `audio_path` (`"audio/<sha256>.wav"`), `needs_review` opt-in gate, partial failure saving progress & `voice_status="voice_failed"` for cache-resumable retries, no dialogue text logged at `INFO`.
  - `backend/alembic/versions/0002_add_project_voice_status.py` & `backend/app/models/project.py`: Added nullable `voice_status` (`draft`, `voicing`, `voiced`, `voice_failed`) keeping `status` for analysis; successful re-analysis replaces `scene_json` (stripped of audio/timeline fields) and clears `voice_status` together, while failed re-analysis leaves prior `scene_json` and `voice_status` untouched.
  - `backend/app/api/projects.py` & `backend/app/api/assets.py`: Added `POST /projects/{id}/voice` (plain `def`, 409 lock + stale timeout) and `GET /media/storage/audio/{filename}` (strictly `[0-9a-f]{64}.wav`, rejecting traversal/symlinks); `ProjectResponse.audio_urls` builds relative `/media/storage/audio/...` URLs in API responses only.
  - `backend/scripts/voice_sample.py` & `backend/tests/test_tts.py`: Offline Hindi sample voicing script and comprehensive unit/API tests (`92` total backend tests passing).
- **Decisions made:**
  - Plain `httpx` REST calls chosen over heavy TTS SDKs (`elevenlabs`, `azure-cognitiveservices-speech`).
  - `TTS_PROVIDER` defaults to `"fake"`; live ElevenLabs and Azure Neural TTS providers require explicit configuration and keys and remain **NOT VERIFIED (needs live service)** in `docs/DEFERRED_CHECKS.md`.

### Phase 6: Timeline Builder (Completed in offline-first SQLite mode)
- **Built:**
  - `backend/app/config.py`, `.env.example`, `.gitignore`, `storage/timelines/.gitkeep`: Restricted `VIDEO_FPS` to `{24, 25, 30, 50, 60}` (default `30`), added `VIDEO_WIDTH` (`1920`), `VIDEO_HEIGHT` (`1080`), `SCENE_START_PAD_SEC` (`0.5`), `LINE_GAP_SEC` (`0.4`), `SCENE_END_PAD_SEC` (`0.7`), `MAX_VIDEO_MINUTES` (`30`), `MAX_SCENES` (`200`), and `MAX_LINES_PER_SCENE` (`100`).
  - `backend/app/schemas/timeline.py`, `backend/scripts/export_timeline_schema.py`, `docs/timeline.schema.json`: Strict `TimelineDocument` (`version="1.0"`, `fps`, `width`, `height`, `total_frames`, `source_hash`, `scenes[]`, `characters[]`, `lines[]` with `subtitle` only for text and pre-resolved assets-relative/storage-relative forward-slash keys).
  - **Frame conventions:** Dialogue line `start_frame`/`end_frame` are **scene-local** (`end_frame` exclusive); scene `start_frame`/`end_frame` are **global** contiguous positions in the final video (`duration_frames = end_frame - start_frame`; fades occur inside pads with zero scene overlap). Start pad, line gap, end pad, and every line duration are converted ONCE to whole integer frames via millisecond-rounded `seconds_to_frames` and summed as integers.
  - `backend/app/services/timeline.py` & `backend/app/services/asset_library.py`: Pure `build_timeline`, `compute_timeline_source_hash` (canonical sorted-key UTF-8 JSON over scene inputs, resolved asset paths, fps, width, height, pads/gaps, schema version), strict `audio/<64-hex>.wav` validation inside `storage/audio/` (no symlinks, size > 0, duration > 0), limit enforcement before any write, and atomic `write_timeline_atomic` to `storage/timelines/<uuid>.json`.
  - **Authoritative copy & invariant (`backend/app/api/projects.py`, `backend/app/schemas/projects.py`):** Database `projects.timeline_json` is the authoritative record and `storage/timelines/<uuid>.json` is the renderer snapshot; `POST /projects/{id}/timeline` builds and snapshots both; `GET /projects/{id}/timeline` returns `is_stale` and compares DB vs disk hashes (reporting any mismatch in `error`). Invariant `timeline_json is not None => voice_status == "voiced"` is maintained across re-analysis, voicing, and failure paths.
  - `backend/scripts/timeline_sample.py` & `backend/tests/test_timeline.py`: Hindi sample timeline CLI plus unit, seeded 200-scene randomized, API, and lifecycle invariant tests (`103` total backend tests passing).

### Phase 7: Remotion Renderer (Completed in offline-first mode)
- **Built:**
  - `renderer/package.json` & `renderer/tsconfig.json`: Pinned `@remotion/media@4.0.548` (Remotion `4.0.548` deprecated `remotion`'s `<Audio>` in favor of `@remotion/media`'s `<Audio>`) and `@fontsource/noto-sans-devanagari@5.3.0` (`OFL-1.1` license), enabled `allowImportingTsExtensions` for Node 22 `--experimental-strip-types`, and added `test` (`node --test`), `render:scene`, `render:still`, and `render:smoke`.
  - `renderer/src/config/animation.ts` & `renderer/src/lib/` (`timeline.ts`, `animation.ts`, `paths.ts`, `staging.ts`, `process.ts`, `render.ts`, `assets.ts`, `fonts.ts`):
    - Strict runtime validator (`validateTimelineDocument`) enforcing `version === "1.0"`, integer frames, `fps` in `{24,25,30,50,60}`, contiguous scenes, and relative forward-slash asset keys (`audio/...` -> `storage/`, all others -> `assets/`).
    - Safe path guards constraining `--timeline` to `storage/timelines/` or `renderer/fixtures/` and `--out` to `storage/output/` (realpath + symlink/junction escape rejection).
    - Asset staging (`stageScenesAssets`) accepting a scene list (reusable `prepareProjectBundle` across scenes), hard-linking with copy fallback (never symlinks), staging only needed files + 6 Noto Sans Devanagari `.woff2` subsets (Devanagari, Latin-ext, Latin at 400 & 700), verifying non-empty files before render, and deleting temp dirs in `finally`.
    - Laptop-safety controls: `RENDER_CONCURRENCY` defaults to `1` (hard max `2`), default quality `draft` (`854x480` even H.264/yuv420p dimensions set in `calculateMetadata`), child-process render worker with timeout killing the entire process tree (`taskkill /T /F` on Windows).
    - Pure per-frame animation math (`getCameraTransform` via `interpolate` with `scale >= 1.08`, deterministic seeded `getBreathingTransform`, speaker-only `getCharacterFrameState`, deterministic `getMouthStateForFrame`, `getFadeBlackOpacity`, `getMusicVolumeAtFrame`). Blink is skipped when manifests lack blink layers.
  - `renderer/src/components/` (`Background.tsx`, `Character.tsx`, `AudioTrack.tsx`, `Subtitle.tsx`, `Watermark.tsx`, `FadeOverlay.tsx`), `renderer/src/compositions/SceneComposition.tsx`, and `renderer/src/Root.tsx`:
    - Pure browser/Remotion components (zero Node imports) resolving all assets via `resolveAsset(key)` (`staticFile` default, swappable in Phase 10).
    - `Subtitle` (off by default) loads staged Noto Sans Devanagari `.woff2` subsets with `unicodeRange` via `FontFace` + `useDelayRender` (`delayRender`/`continueRender`), shaping mixed Devanagari conjuncts/matras + Latin + digits offline.
  - `renderer/src/cli/` (`render-scene.ts`, `render-still.ts`, `render-worker.ts`, `smoke.ts`), `renderer/tests/` (`11` unit tests), and `scripts/check.ps1` (runs renderer unit tests without running real renders in `npm run check`).
- **Decisions made:**
  - `publicDir` is passed to `@remotion/bundler`'s `bundle()` (not `renderMedia()`), and both temp staging and bundle output dirs are cleaned up on success and failure.
  - Draft `854x480` dimensions are set directly in `calculateMetadata` rather than fractional `scale` (`1920 * 480 / 1080 = 853`, odd width rejected by `h264`/`yuv420p`).
  - Video renders capture PNG frames (`imageFormat: "png"`) with `pixelFormat: "yuv420p"` and `colorSpace: "bt709"` (both in `renderMedia()` and `remotion.config.ts`) so Remotion writes limited-range (`tv`) BT.709 H.264 instead of full-range `yuvj420p` (`jpeg` default). `render-scene` reports `bundle_sec` and `render_sec` timing (`287` draft frames: `102.87s` total = `56.27s` bundle + `43.94s` render).

### Phase 8: Render Pipeline (Completed in offline-first SQLite mode)
- **Built:**
  - `renderer/src/lib/project_render.ts`, `renderer/src/cli/render-project.ts`, `renderer/package.json` (`npm run render:project`): Stages project assets and creates a single Remotion `bundle()` reused across all uncached scenes; renders scenes sequentially by default (`MAX_RENDER_WORKERS=1`, hard max `2`; `RENDER_CONCURRENCY=1`, hard max `2`; `RENDER_COOLDOWN_SEC=5` default pause between scenes); performs 1 automatic retry per failed scene before failing cleanly with the scene ID and preserving cached clips; supports cancellation (`SIGINT`/`SIGTERM` or API cancel) killing the process tree while keeping finished clips.
  - `renderer/src/lib/cache.ts`: Per-scene SHA-256 clip cache under `storage/scenes/<project-uuid>/<cache_key>.mp4` keyed on scene intrinsic timeline content (excluding global offsets so earlier edits keep downstream scenes cached), render options (`quality`, `subtitles`, `watermark`, `noMusic`, `noSfx`), renderer source hash, and memoized SHA-256 of every referenced asset file's raw bytes (`hashFileSha256Memoized`); verifies clip size `> 0` and `ffprobe -count_frames` (`yuv420p`, `bt709`, expected dimensions/fps/frames, `aac@48000Hz`) before reuse; enforces `SCENE_CACHE_MAX_MB` (`2048 MB`) via LRU pruning.
  - `renderer/src/lib/concat.ts` & `renderer/src/lib/paths.ts`: Exact A/V sync concatenation using batched multi-output `ffmpeg -an -c:v copy -avoid_negative_ts make_zero` (stripping per-scene AAC priming timestamps before `-f concat -c:v copy` for uniform `0.000s` `start_time` and constant FPS) plus a `filter_complex_script` that resamples/trims/pads each clip's audio to exact `round(duration_frames * 48000 / fps)` samples (`48 kHz`, stereo) and encodes AAC once at **`192 kbps`** (`-movflags +faststart`). Enforces `MIN_FREE_DISK_MB` (`1024 MB`), writes to a temp file inside `storage/output/`, verifies with `ffprobe`, atomically renames to `<projectId>_<optionsHash16>.mp4`, and applies per-project retention (`OUTPUT_RETENTION_PER_PROJECT`, default `5`).
  - `renderer/src/config/animation.ts`: Measured `1080p` final benchmark (`105` frames = `42.66s`, **`0.406 s/frame`**) recorded in `RENDER_SAFETY_LIMITS`; final renders estimated `> 60 min` are rejected unless `--allow-long` / `allow_long=true` is set.
  - `backend/alembic/versions/0003_add_project_render_fields.py`, `backend/app/models/project.py`, `backend/app/services/render_jobs.py`, `backend/app/api/projects.py`, `backend/app/api/assets.py`, `backend/app/schemas/projects.py`, `backend/app/main.py`: Added portable render columns (`render_status`, `render_quality`, `render_scenes_done`, `render_scenes_total`, `render_output_key`, `render_timeline_hash`, `render_error`, `render_pid`), `RenderJobRunner` interface with `LocalThreadJobRunner`, `POST /projects/{id}/render` (`202`, `409` active lock, `422` unvoiced/stale/missing timeline or `>60m` final guard), `POST /projects/{id}/render/cancel`, `GET /projects/{id}/render` (stale-render invariant against `timeline.source_hash` and file existence), startup stale-DB + orphan-process recovery (`safe_recover_stale_renders` in `lifespan`), and `GET /media/storage/output/{filename}` (`<uuid>_<16-hex>.mp4` + traversal/symlink checks).
  - **Repo-root path resolution fix (`backend/app/config.py`, `backend/alembic/env.py`, `backend/alembic.ini`, `.env.example`):** All relative paths (`ASSETS_DIR=./assets`, `STORAGE_DIR=./storage`, `.env`, and `alembic` `%(here)s` config) now resolve against `REPO_ROOT` rather than `Path.cwd()`, verified by starting `app.main` lifespan from both `REPO_ROOT` and `backend/` after `alembic upgrade head`.
  - **Sync proof & tests (`backend/tests/test_health.py`, `backend/tests/test_render_api.py`, `backend/tests/test_migrations.py`, `renderer/tests/render_pipeline.test.ts`):** Added migration, API lifecycle/cancel/orphan/failure-resume, repo-root startup, and a **60-scene synthetic FFmpeg sync proof** (`64x64`, `30 fps`, 1–2s clips with real AAC padding -> `concatSceneClips` -> `2700` frames exact, uniform `0.033333s` packet PTS spacing, `|audio - video| <= 1/30s`, and `silencedetect` tone onsets at start, middle, and end within 1 frame).
- **Known limitations & decisions:**
  - **Music restarts per scene:** Background `music` loops currently start at `0s` inside each scene's rendered clip rather than playing continuously across scene transitions.
  - **Double AAC encoding:** Remotion encodes per-scene AAC during `renderMedia`, and FFmpeg concat decodes scene audio to PCM for sample-exact `atrim`/`apad` alignment and re-encodes AAC once across the final timeline at **`192 kbps` (`48 kHz`, stereo)** (reported as `audio_kbps=192` by `render:project`).
  - Heavy multi-scene Remotion renders and staged 12/30/60-scene stress tests are deferred to `docs/TEST_LATER.md`.

### Phase 9: API, Auth & Jobs (Completed in offline-first SQLite mode)
- **Built:**
  - **Auth & Sessions (`backend/app/models/user.py`, `backend/app/services/auth.py`, `backend/app/schemas/auth.py`, `backend/app/api/auth.py`):** Added `users` table (UUID `id`, unique lowercase `email`, Argon2 `password_hash` via `pwdlib==0.4.2`, `created_at`), `POST /auth/register`, `POST /auth/login` (constant-time `_DUMMY_ARGON2_HASH` verification + generic `401` errors), `POST /auth/logout`, and `GET /auth/me`. Sessions use 30-minute `HS256` JWTs (`PyJWT==2.15.1`) stored in `httpOnly`, `SameSite=Lax` cookies (`AUTH_COOKIE_SECURE`), failing fast on startup if `JWT_SECRET_KEY` is missing, `< 32` chars, or placeholder in non-dev mode.
  - **CSRF, CORS, Rate Limiting, Error Envelope & DEV-only OpenAPI (`backend/app/main.py`, `backend/app/services/rate_limit.py`):** State-changing HTTP methods (`POST`, `PUT`, `PATCH`, `DELETE`) require a custom `X-Requested-With` header (`403` otherwise); CORS restricts origins to `BACKEND_CORS_ORIGINS` with credentials; `SlidingWindowRateLimiter` protects `/auth/register` and `/auth/login` (`429` + `Retry-After`); uniform `{error: {code, message}}` JSON errors hide stack traces and secrets; `/docs`, `/redoc`, and `/openapi.json` are enabled only when `APP_ENV == "development"`.
  - **Migration `0004` & Ownership Isolation (`backend/alembic/versions/0004_add_users_and_project_owner.py`, `backend/app/models/project.py`, `backend/app/api/projects.py`, `backend/app/api/assets.py`):** Portable SQLite/Postgres migration deleting pre-auth unowned dev project rows and adding indexed `projects.user_id` FK (`ondelete="CASCADE"`) plus `job_type`, `job_stage`, `job_percent`, `job_error`, `celery_task_id`. Every project, media, job, and render endpoint verifies `project.user_id == current_user.id` and returns `404` otherwise. Audio and final MP4 downloads move to `/projects/{id}/media/audio/{hash}.wav` and `/projects/{id}/render/download` (`/projects/{id}/download`), while legacy `/media/storage/...` routes return `404` unless `ENABLE_DEV_PUBLIC_MEDIA=true` in dev.
  - **Full Project/Scene CRUD & Job Runners (`backend/app/schemas/projects.py`, `backend/app/services/render_jobs.py`, `backend/app/workers/celery_app.py`):** Added paginated `GET /projects`, `PATCH /projects/{id}`, `DELETE /projects/{id}` (cascading timeline/scenes/output files), and `PUT /projects/{id}/scenes` (full `validate_against_library` check + invalidating voice/timeline/render). Unified `ProjectJobRunner` extends `LocalThreadJobRunner` with resumable `POST /projects/{id}/generate` (`analyze -> voice -> build_timeline -> render`), `POST /projects/{id}/cancel`, `GET /projects/{id}/status`, and startup stuck-job recovery, plus `CeleryJobRunner` (`JOB_RUNNER=local|celery`, `celery==5.7.0`, `redis==8.2.0`) tested in eager mode.
  - **Character Studio Custom Uploads (`backend/app/services/asset_uploads.py`, `backend/app/services/asset_library.py`, `backend/app/api/assets.py`):** Added `POST /characters/upload` and `POST /backgrounds/upload` enforcing `^[a-z0-9_]{2,40}$` slugs, byte caps, PNG magic bytes + chunk-end checks + `MAX_UPLOAD_IMAGE_PIXELS` bomb limits + clean pixel re-encoding (stripping polyglot payloads/metadata), RGBA & `<=2px` foot-anchor rules, `>=1920x1080` background bounds, `409` no-overwrite, per-user file/MB quotas, atomic staging/manifests under `assets/custom/<user-uuid>/`, and `AssetLibrary.for_user(user_id)` isolation across API/timeline/render routes.
- **Tests added (`backend/tests/`):** `test_auth.py`, `test_ownership_and_jobs.py` (including parametrised OpenAPI `/projects/{project_id}...` ownership coverage check, pipeline resume/recovery, and Celery eager mode), `test_uploads.py` (isolation + hostile polyglots/bombs/quotas/traversal), and `0004` upgrade/downgrade/upgrade checks in `test_migrations.py`.
- **Known issues / deferred checks:**
  - `SlidingWindowRateLimiter` is in-memory for single-worker local deployments; multi-worker Redis rate limiting is deferred.
  - `CeleryJobRunner` with a live Redis broker/worker, Postgres parity for migration `0004`, and live Remotion rendering using custom uploaded assets remain **NOT VERIFIED** in `docs/DEFERRED_CHECKS.md` / `docs/TEST_LATER.md`.

### Phase 10: Frontend (Completed in offline mocked-API mode)
- **Built:**
  - **OpenAPI Sync & Typed Client (`backend/app/api/assets.py`, `backend/app/schemas/assets.py`, `backend/scripts/export_openapi.py`, `docs/openapi.json`, `frontend/scripts/check_openapi.mjs`, `frontend/src/lib/api/`):** Added authenticated `GET /music` and `GET /sfx` endpoints (`MusicResponse`, `SfxResponse`) and deterministic `docs/openapi.json` export verified by `backend/tests/test_openapi_sync.py`. Generated `frontend/src/lib/api/schema.d.ts` via `openapi-typescript@7.13.0` and enforced drift failure via `npm run openapi:check` in `scripts/check.ps1`. Implemented typed `apiClient` (`apiRequest`) sending `credentials: "include"`, `X-Requested-With: XMLHttpRequest` on state-changing requests (`POST`, `PUT`, `PATCH`, `DELETE`), `{error: {code, message}}` friendly error mapping (`ApiError`), and `401` redirects to `/login`.
  - **Shared Renderer Components Without Node APIs (`renderer/src/shared.ts`, `renderer/src/components/AudioTrack.tsx`, `renderer/src/lib/fonts.ts`, `frontend/next.config.ts`, `frontend/tsconfig.json`):** Extracted pure browser exports (`SceneComposition`, `ANIMATION_CONFIG`, `validateTimelineDocument`, `AssetResolver`) into `renderer/src/shared.ts` consumed via `@renderer-shared/*` path alias + `experimental.externalDir` + `turbopack.root` alias pointing `react`/`react-dom`/`remotion`/`@remotion/media` cleanly. Updated `AudioTrack.tsx` and `fonts.ts` to skip empty (`""`) resolved audio/font URLs cleanly for unvoiced silent preview. Verified both `renderer` (`remotion bundle`) and `frontend` (`next build`).
  - **App Router Pages & Preview (`frontend/src/app/`, `frontend/src/components/`, `frontend/src/lib/validators/`):**
    - `/login` and `/register` (`AuthForm.tsx`), `/` project list with delete confirmation dialog, and `/projects/new` (character picker cards, Devanagari textarea, word count, runtime estimate, `MAX_SCRIPT_WORDS` guard, Create + Analyze).
    - `/projects/[id]/editor` (`SceneEditor.tsx` + `ScenePreviewPlayer.tsx` using `@remotion/player@4.0.548`): background dropdown + thumbnails, `camera`/`time_of_day`/`music`/`sfx` controls, character rows (max 3 enforced), dialogue lines (narrator & scene-speaker rules), add/delete/reorder scenes & lines, `validateSceneDocumentClient`, `beforeunload` unsaved guard, `PUT /projects/{id}/scenes` save, and embedded `@remotion/player` preview (authorized project audio URLs or silent estimated duration when unvoiced).
    - `/projects/[id]/generate` (`GeneratePanel.tsx`): quality (`draft` | `final`), subtitles, watermark, music toggle, `allow_long` guard, Generate, `3s` status polling with exponential backoff on transient errors, Cancel, Retry, and `<video>` player + download link.
    - `/studio` (`src/app/studio/page.tsx`, `src/lib/validators/png_browser.ts`): Character & Background Studio with live HTML5 canvas PNG dimension + `<= 2 px` foot-anchor preview checks (`validateCharacterUploadMetrics`) and voice preset selection.
  - **Tests & Quality (`frontend/tests/`, `@fontsource/noto-sans-devanagari@5.3.0`):** Bundled Noto Sans Devanagari offline CSS (`400`/`700`), labeled accessible controls, zero `any`, zero `dangerouslySetInnerHTML`, strict CSP headers in `next.config.ts`, and `10` Vitest + Testing Library tests (`api_and_validators.test.ts`, `editor_and_generate.test.tsx`) wired into `scripts/check.ps1`.
- **Known issues / deferred checks:**
  - Live full-stack browser auth cookie flow, `@remotion/player` playback against running `uvicorn`, and optional Playwright E2E steps are recorded in `docs/TEST_LATER.md` and marked **NOT VERIFIED** in `docs/DEFERRED_CHECKS.md`.
