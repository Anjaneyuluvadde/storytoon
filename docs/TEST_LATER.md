# Heavy Renders & Stress Tests (`TEST_LATER`)

These real Remotion renders and long multi-scene stress tests are deferred so sub-step verification stays fast and thermal/laptop-safe. Run them from the repository root when ready, one heavy job at a time (`MAX_RENDER_WORKERS=1`, `RENDER_CONCURRENCY=1`, `RENDER_COOLDOWN_SEC=5`).

---

## 1. Real 2-Scene Hindi Sample Render (Draft)

Generate `storage/timelines/hindi_sample.json` from the offline sample pipeline, render it end-to-end, and inspect the output:

```powershell
backend\.venv\Scripts\python.exe -c "import subprocess, pathlib; out = subprocess.check_output(['backend/.venv/Scripts/python.exe', 'backend/scripts/timeline_sample.py'], text=True, encoding='utf-8'); pathlib.Path('storage/timelines/hindi_sample.json').write_text(out.split('TIMELINE_JSON:\n', 1)[1], encoding='utf-8')"

npm --prefix renderer run render:project -- --timeline storage/timelines/hindi_sample.json --out storage/output/hindi_sample_draft.mp4 --project-id hindi_sample --quality draft --subtitles --watermark

ffprobe -v error -show_format -show_streams -count_frames storage/output/hindi_sample_draft.mp4
```

**What to look for:**
- `PROJECT_RENDER_OK ... size=854x480 fps=30 frames=<timeline.total_frames> scenes=2 ... audio_kbps=192`
- Two clips created in `storage/scenes/hindi_sample/<sha256>.mp4`
- `ffprobe`:
  - Video stream: `codec_name=h264`, `pix_fmt=yuv420p`, `color_range=tv`, `color_space=bt709`, `r_frame_rate=30/1`, `avg_frame_rate=30/1`, `nb_read_frames == timeline.total_frames`, `start_time=0.000000`
  - Audio stream: `codec_name=aac`, `sample_rate=48000`, `channels=2`, `|audio_duration - video_duration| <= 0.0333s` (within 1 frame)

---

## 2. Edit-One-Scene Re-Render (Cache Hit Verification)

Edit Scene 2's dialogue text, re-voice with `FakeTTSProvider`, rebuild `storage/timelines/hindi_sample_edited.json`, and re-render with the same `--project-id hindi_sample`:

```powershell
$env:PYTHONPATH="backend"; @'
import json, pathlib, sys
sys.path.insert(0, "backend")
from app.config import REPO_ROOT, Settings
from app.services.analyzer import analyze_script
from app.services.asset_library import AssetLibrary
from app.services.timeline import build_timeline
from app.services.tts import FakeTTSProvider
from app.services.voicer import voice_project_scenes
from scripts.evaluate_analyzer import _MockLLMProvider

library = AssetLibrary.load(REPO_ROOT / "assets")
settings = Settings(app_env="test", database_url="sqlite:///./storage/dev.db", tts_provider="fake", _env_file=None)
script_text = (REPO_ROOT / "samples" / "hindi_noodle_cart.txt").read_text(encoding="utf-8")
analyzed = analyze_script(script=script_text, selected_characters=["ramu", "sita"], language="hi", library=library, settings=settings, provider=_MockLLMProvider())
doc_dict = analyzed.document.model_dump(mode="json")
doc_dict["scenes"][1]["dialogue"][0]["text"] = "सीता ने मुस्कुराकर गरम चाय का कप आगे बढ़ाया।"
voiced = voice_project_scenes(scene_json=doc_dict, project_language="hi", library=library, settings=settings, provider=FakeTTSProvider(storage_dir=settings.storage_dir), project_id="sample_edited")
tl = build_timeline(voiced.document, library, settings, voice_status="voiced")
pathlib.Path("storage/timelines/hindi_sample_edited.json").write_text(json.dumps(tl.model_dump(mode="json"), ensure_ascii=False, indent=2), encoding="utf-8")
'@ | backend\.venv\Scripts\python.exe -

npm --prefix renderer run render:project -- --timeline storage/timelines/hindi_sample_edited.json --out storage/output/hindi_sample_edited_draft.mp4 --project-id hindi_sample --quality draft --subtitles --watermark
```

**What to look for:**
- Log prints `CACHE_HIT scene=1` and `CACHE_MISS scene=2`
- `BUNDLE_READY scenes=1` (only Scene 2 re-rendered)
- Summary line ends with `cached=1 rendered=1`

---

## 3. Staged Stress Tests (12, 30, and 60 Scenes at ~2 s/scene)

Run **12 scenes first** and inspect laptop thermals/timings before running **30** and **60** scenes. Set `$env:STRESS_SCENES` to `12`, then `30`, then `60`:

```powershell
$env:STRESS_SCENES="12"
$env:PYTHONPATH="backend"; @'
import json, os, pathlib, sys
sys.path.insert(0, "backend")
from app.config import REPO_ROOT, Settings
from app.schemas.scene import SceneDocument
from app.services.asset_library import AssetLibrary
from app.services.timeline import build_timeline
from app.services.tts import FakeTTSProvider
from app.services.voicer import voice_project_scenes

n = int(os.environ["STRESS_SCENES"])
library = AssetLibrary.load(REPO_ROOT / "assets")
settings = Settings(app_env="test", database_url="sqlite:///./storage/dev.db", tts_provider="fake", _env_file=None)
scenes = []
for i in range(1, n + 1):
    speaker = "ramu" if i % 2 == 1 else "sita"
    scenes.append({
        "id": i,
        "background": "village_road_day" if i % 2 == 1 else "shop_interior",
        "time_of_day": "day" if i % 2 == 1 else "indoor",
        "camera": "static",
        "music": "light_village",
        "sfx": [],
        "characters": [
            {"id": "ramu", "position": "left", "pose": "standing", "expression": "happy"},
            {"id": "sita", "position": "right", "pose": "standing", "expression": "neutral"},
        ],
        "dialogue": [{"speaker": speaker, "text": f"Scene {i} line check.", "emotion": "neutral", "action": None}],
    })
doc = SceneDocument.model_validate({"title": f"Stress {n}", "scenes": scenes})
voiced = voice_project_scenes(scene_json=doc.model_dump(mode="json"), project_language="en", library=library, settings=settings, provider=FakeTTSProvider(storage_dir=settings.storage_dir), project_id=f"stress_{n}")
tl = build_timeline(voiced.document, library, settings, voice_status="voiced")
out_tl = pathlib.Path(f"storage/timelines/stress_{n}.json")
out_tl.write_text(json.dumps(tl.model_dump(mode="json"), ensure_ascii=False, indent=2), encoding="utf-8")
print(f"Wrote {out_tl} scenes={len(tl.scenes)} total_frames={tl.total_frames}")
'@ | backend\.venv\Scripts\python.exe -

npm --prefix renderer run render:project -- --timeline "storage/timelines/stress_$env:STRESS_SCENES.json" --out "storage/output/stress_$($env:STRESS_SCENES)_draft.mp4" --project-id "stress_$env:STRESS_SCENES" --quality draft --concurrency 1 --cooldown-sec 5
```

Then run sync & leak verification on `storage/output/stress_<N>_draft.mp4`:

```powershell
$N = $env:STRESS_SCENES
$OUT = "storage/output/stress_$($N)_draft.mp4"

# 1) Frame count, pixel format, color space, A/V duration, audio bitrate
ffprobe -v error -show_format -show_streams -count_frames $OUT

# 2) Constant frame rate (uniform packet PTS spacing)
backend\.venv\Scripts\python.exe -c "import json, subprocess; pkts=json.loads(subprocess.check_output(['ffprobe','-v','error','-select_streams','v:0','-show_entries','packet=pts_time','-of','json','$OUT'], text=True))['packets']; pts=[float(p['pts_time']) for p in pkts]; diffs={round(pts[i]-pts[i-1],6) for i in range(1,len(pts))}; print('count=',len(pts),'first=',pts[0],'unique_diffs=',sorted(diffs))"

# 3) Silence/line-onset alignment (start, middle, end vs timeline start_frame + 15)
ffmpeg -v info -i $OUT -af silencedetect=noise=-35dB:d=0.3 -f null -

# 4) Leftover temp/process check
Get-ChildItem $env:TEMP -Force | Where-Object { $_.Name -like 'storytoon-*' -or $_.Name -like 'remotion*' }
Get-Process -Name python,ffmpeg,ffprobe,chrome-headless-shell -ErrorAction SilentlyContinue
```

**What to look for in 12 / 30 / 60-scene runs:**
- Record total elapsed seconds, seconds per scene, and effective fps at each stage (`12`, `30`, `60`)
- `nb_read_frames == timeline.total_frames`, `unique_diffs` strictly around `0.033333`–`0.033334` (`30 fps`, zero dropped/duplicated frames)
- `|audio_duration - video_duration| <= 0.0333s`
- `silencedetect` line onsets near scene 1 (start), scene `N/2` (middle), and scene `N` (end) match `(scene.start_frame + line.start_frame) / 30` within `<= 1 frame` (`0.0333s`)
- Zero leftover `%TEMP%\storytoon-*` / `remotion*` directories and zero orphaned `chrome-headless-shell` / `ffmpeg` / `node` render processes

---

## 4. Live Celery + Redis Worker Pipeline (`JOB_RUNNER=celery`)

Once Redis is running locally (`redis://127.0.0.1:6379/0` or via `docker compose up -d redis`), verify `CeleryJobRunner` out-of-process with the real worker:

```powershell
# Terminal 1 — Start backend configured for Celery
$env:JOB_RUNNER = "celery"
$env:REDIS_URL = "redis://127.0.0.1:6379/0"
cd backend
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8000

# Terminal 2 — Start Celery worker (solo pool recommended on Windows)
$env:JOB_RUNNER = "celery"
$env:REDIS_URL = "redis://127.0.0.1:6379/0"
cd backend
.\.venv\Scripts\celery.exe -A app.workers.celery_app:celery_app worker --pool=solo --loglevel=info
```

**What to look for:**
- Trigger `POST /projects/{id}/generate` (with auth cookie + `X-Requested-With: StoryToon`) -> `202 Accepted`
- Worker logs `storytoon.generate_project` receiving and advancing `analyzing` -> `voicing` -> `building_timeline` -> `rendering` -> `done`
- `GET /projects/{id}/status` reflects live stage and `percent == 100`
- `POST /projects/{id}/cancel` revokes queued/active tasks and marks `stage="cancelled"` cleanly

---

## 5. Live Render with Custom Uploaded Character & Background (`assets/custom/<user-uuid>/`)

Upload a custom RGBA character PNG set + `1920x1080` background PNG via `POST /characters/upload` and `POST /backgrounds/upload`, generate a timeline referencing `custom/<user-uuid>/...`, and run a draft render:

```powershell
# Replace <USER_UUID> and <PROJECT_UUID> after running upload + /projects/{id}/timeline via API
npm --prefix renderer run render:project -- --timeline "storage/timelines/<PROJECT_UUID>.json" --out "storage/output/<PROJECT_UUID>_custom_draft.mp4" --project-id "<PROJECT_UUID>" --quality draft --subtitles --watermark
```

**What to look for:**
- Staging copies PNGs cleanly from `assets/custom/<USER_UUID>/...` without traversal errors
- Final MP4 renders the uploaded custom character pose/expression and custom background frame-accurately at `854x480` `30 fps` (`yuv420p`, `bt709`)

---

## 6. Full-Stack Browser & Playwright End-to-End Flow

Start the backend (`uvicorn`) and frontend (`npm run dev` / `npm start`) together cleanly on localhost, then run through the browser workflow (manually or with Playwright):

```powershell
# Terminal 1 — Backend API (SQLite + FakeTTS / configured LLM)
cd backend
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8000

# Terminal 2 — Frontend Next.js app
cd frontend
npm run dev
```

**End-to-end checks in browser (`http://localhost:3000`):**
1. Visit `/register`, create an account, and confirm redirect to `/` with `httpOnly` cookie auth active.
2. Open `/studio`, upload a custom transparent PNG character (`pose_standing` + `expression_neutral` matching canvas dimensions & `<= 2 px` foot anchor) and a `>= 1920x1080` PNG background, and verify the live composite preview displays clean metrics and saves cleanly.
3. Visit `/projects/new`, select characters (including custom), paste a Hindi story script, verify live word count & runtime estimate, and click **Analyze Script & Create Project**.
4. In `/projects/[id]/editor`, edit background/pose/expression/dialogue/camera/music/sfx, add & reorder lines/scenes, verify client validation errors block invalid saves (e.g. speaker not in scene, `> 3` characters), click **Preview Scene** to play `@remotion/player` (silent before voicing, voiced `/projects/{id}/media/audio/...` once voiced), and click **Save Edits**.
5. Open `/projects/[id]/generate`, choose **Draft (480p)** with subtitles enabled, click **Generate Video**, confirm `3 s` polling advances stages (`Analyzing` -> `Synthesizing voices` -> `Building timeline` -> `Rendering scenes` -> `Completed`), test **Cancel** on a separate run, and play/download the final MP4 cleanly.
6. Verify Devanagari script glyphs render with **Noto Sans Devanagari** without missing tofu boxes (`[]`), and verify browser DevTools Console has zero CSP violations.
