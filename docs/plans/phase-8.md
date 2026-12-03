# Phase 8 Completion Plan: Render Pipeline (Offline-First)

## Context
Phase 8 Sub-step 1 (`5022680`), Sub-step 2 (`0cb465a`), and the `concat.ts` audio-stripping fix (`a3520ac`) are committed. Following an unexpected laptop shutdown and crash audit, the remaining Phase 8 work completes under the updated standing rules (no heavy Remotion renders or long stress tests now; record them in `docs/TEST_LATER.md`).

## Remaining Sub-Steps

### Sub-Step 3: Repo-Root Path Resolution, `RENDER_COOLDOWN_SEC=5`, Startup & Failure Unit Tests
- **Files:**
  - `backend/app/config.py`: Resolve `assets_dir` and `storage_dir` relative paths against `REPO_ROOT` instead of `Path.cwd()`; load `REPO_ROOT / ".env"` cleanly regardless of working directory; change `render_cooldown_sec` default to `5.0`.
  - `backend/alembic.ini` & `backend/alembic/env.py`: Use `%(here)s/alembic` and `%(here)s` in `alembic.ini` so `alembic -c backend/alembic.ini` works from repo root; resolve relative `storytoon.storage_dir` against `REPO_ROOT` in `alembic/env.py`.
  - `.env.example` (and local `.env`): Set `ASSETS_DIR=./assets`, `STORAGE_DIR=./storage`, and `RENDER_COOLDOWN_SEC=5`.
  - `backend/tests/test_health.py` & `backend/tests/test_render_api.py`:
    - Update `test_settings_resolve_relative_paths` to verify `REPO_ROOT`-relative resolution even when `cwd` changes to `tmp_path`, plus default `render_cooldown_sec == 5.0`.
    - Add subprocess startup tests starting `app.main` (full `lifespan`) from both `REPO_ROOT` and `backend/` against a temporary SQLite DB after `alembic upgrade head`.
    - Add/verify unit tests for failed scene render error naming the scene, no final output left behind, and resumable retry + orphan process checks.
- **Verify:** `ruff check .`, `mypy app tests scripts`, `pytest -q`, then commit.

### Sub-Step 4: Renderer `RENDER_COOLDOWN_SEC=5` & 60-Scene Synthetic FFmpeg Sync Proof
- **Files:**
  - `renderer/src/config/animation.ts`: Change `defaultCooldownSec` to `5`.
  - `renderer/tests/render_pipeline.test.ts`:
    - Verify default `resolveRenderCooldownSec(undefined, undefined) === 5`.
    - Add cheap unit verification of broken-asset failure naming the scene + resume hitting cached scene 1.
    - Add 60-scene synthetic FFmpeg sync proof test (`64x64`, `30 fps`, 1–2s per scene, AAC tone audio with real AAC padding -> `concatSceneClips` -> verify `nbReadFrames == sum(scene frames)`, constant frame rate via uniform packet PTS spacing, `|audioDuration - videoDuration| <= 1/30`, and `silencedetect` tone start times at start, middle, and end within 1 frame). Fix `renderer/src/lib/concat.ts` if any invariant fails.
- **Verify:** `npm --prefix renderer test`, `typecheck`, `lint`, `format:check`, then commit.

### Sub-Step 5: Documentation, Deferred Heavy Checks & Full Verification
- Clean up leftover synthetic Check (e) artifacts (`storage/timelines/hindi_check_e.json`, broken `eeee...wav`) and confirm zero leftover temp dirs/processes.
- Create `docs/TEST_LATER.md` with exact copy-paste commands for real 2-scene render, edit-one-scene re-render, 12-scene stress test, and 30/60-scene stress tests plus verification criteria.
- Update `CONTEXT.md` (Phase 8 summary, music restarts per scene limitation, double AAC encoding note, `192k` final audio bitrate, `RENDER_COOLDOWN_SEC=5`), `README.md`, and `docs/DEFERRED_CHECKS.md`.
- Run `npm run check` once at the end and commit.
