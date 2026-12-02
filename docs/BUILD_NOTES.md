StoryToon: Build Notes and Prompt Playbook
A complete guide to building a script-to-cartoon automation tool, followed by step-by-step prompts you can paste into Antigravity (or any coding agent).
Part 1: Build Notes
1. Product definition
The user selects characters and pastes a script (Hindi or English). The tool analyses the whole script, decides the scenes, picks backgrounds, poses and expressions, generates a voice for every line, animates the characters and renders an MP4.
Golden rule: the LLM never invents visuals. It only chooses from a fixed asset library (characters, poses, expressions, backgrounds, sound effects). This keeps characters consistent, cost low and output predictable.
2. Architecture
Script + selected characters
  -> Analyzer (Claude API, strict JSON)
  -> Validator (schema + library check, retry/fallback)
  -> TTS per dialogue line (voice per character, returns duration)
  -> Timeline builder (audio duration drives scene length)
  -> Remotion renderer (scene by scene, parallel)
  -> FFmpeg concat + music + watermark
  -> Final MP4
3. Tech stack
• Backend: Python 3.11, FastAPI, Pydantic, SQLAlchemy, Celery, Redis, Postgres
• Renderer: Remotion (React + TypeScript), FFmpeg
• Frontend: Next.js, Tailwind
• LLM: Anthropic Claude API for script analysis
• TTS: provider interface. ElevenLabs first, Azure Neural TTS (hi-IN voices) second
• Storage: local folder in development, S3-compatible bucket in production
• Containers: Docker Compose
4. Repository layout
storytoon/
  backend/
    app/ (main.py, api/, services/, models/, schemas/, workers/)
    tests/
  renderer/
    src/ (Root.tsx, compositions/, components/, lib/)
  frontend/
  assets/
    characters/<id>/ (manifest.json, poses/, expressions/)
    backgrounds/ (manifest.json, *.png)
    sfx/ music/
  storage/ (audio, scenes, output)
  docker-compose.yml
  README.md
  CONTEXT.md
5. Asset library specification
This is the real work of the project. Budget time for it.
Characters. Each character is a folder with a manifest.json:
• id, display_name, voice (provider + voice id), default_pose
• poses: standing, pointing, walking, sitting, back_view, side_view (transparent PNG each, same canvas size and anchor point)
• expressions: neutral, happy, angry, sad, surprised (head or face overlay PNGs)
• Optional layers for talking: mouth_open, mouth_closed
• Same height and foot anchor for every pose so characters do not jump between shots
Backgrounds. One image per scene type at 1920x1080 (or wider for panning), plus a manifest entry with tag, description, time_of_day, indoor_outdoor. Examples: village_road_day, shop_interior, night_street, office, banyan_tree, home_interior_lamp.
Sound. Tagged SFX (door_knock, birds, crowd) and music loops (light_village, tense, sad).
Generate backgrounds once with Midjourney or Flux using one fixed style prefix, then tag them. Draw or generate characters from one character sheet so faces stay consistent.
6. Scene JSON contract
The analyzer outputs exactly this shape. Everything downstream depends on it.
{
  "title": "The Noodle Cart",
  "scenes": [
    {
      "id": 1,
      "background": "village_road_day",
      "time_of_day": "day",
      "camera": "slow_zoom_in",
      "music": "light_village",
      "sfx": ["birds"],
      "characters": [
        {"id": "ramu", "position": "left", "pose": "standing", "expression": "happy"},
        {"id": "sita", "position": "right", "pose": "back_view", "expression": "neutral"}
      ],
      "dialogue": [
        {"speaker": "ramu", "text": "...", "emotion": "happy", "action": "pointing"},
        {"speaker": "narrator", "text": "...", "emotion": "neutral"}
      ]
    }
  ]
}
After TTS, each dialogue item gains audio_path, duration_sec, start_sec. Each scene gains duration_sec.
Allowed values: positions (left, center, right), cameras (static, slow_zoom_in, slow_zoom_out, pan_left, pan_right), time_of_day (day, evening, night, indoor).
7. Script analyzer design
Input to the LLM: the script, the selected character IDs with their available poses and expressions, the list of background tags with descriptions, the SFX and music tags.
Prompt rules:
• Return JSON only, matching the schema
• Use only IDs and tags from the lists provided
• Start a new scene when the location or time changes
• Maximum 3 characters per scene, speaker must be in the scene
• Narration goes to the narrator speaker
• Keep original language of the dialogue text, do not translate
• Choose emotion and pose from what the line says (shouting means angry, a question means neutral or surprised)
• Prefer back_view or side_view when a character is not speaking
Pipeline around the LLM call:
1.  Split long scripts into chunks of about 1500 words at paragraph boundaries
2.  Pass a running story state (current location, time of day, who is present) into each chunk call
3.  Parse JSON, validate with Pydantic, then check every ID and tag exists in the library
4.  On failure, retry up to 2 times with the validation error appended to the prompt
5.  If still invalid, replace bad values with defaults (default pose, neutral expression, closest background by tag)
6.  Merge chunks and renumber scenes
8. Voice generation (TTS)
• One interface: synthesize(text, voice_id, language) -> audio file + duration
• Providers: ElevenLabs (multilingual), Azure Neural TTS (hi-IN-MadhurNeural, hi-IN-SwaraNeural), later an open-source Indic model
• Cache by hash of (text, voice, provider) so re-renders cost nothing
• Normalise loudness with FFmpeg (loudnorm) so all voices sit at the same level
• Measure duration with ffprobe, never estimate it
• Narrator gets its own voice
9. Timeline building
• scene.duration = sum(line durations) + gaps
• Gap between lines 0.3 to 0.5 s, padding at scene start 0.5 s and at end 0.7 s
• Frames = ceil(seconds * fps), fps = 25 or 30
• Each line gets start_frame and end_frame; the renderer only reads frames, never seconds
• Output one timeline.json per project that the renderer consumes
10. Renderer (Remotion)
Components to build:
• SceneComposition: reads a scene from the timeline and lays out everything
• Background: image with optional pan or zoom driven by interpolate
• Character: pose image, expression overlay, position slot, breathing idle (small scale or Y wave), talking animation while their line is active (head bob plus mouth swap), subtle blink
• Subtitle: current line text, optional
• AudioTrack: each line audio in a Sequence at its start frame, plus music at low volume and SFX
• Watermark: corner logo and channel text
• Transition: fade or cut between scenes
Animation approach, simple to advanced:
1.  Level 1: static PNG layers, bobbing, breathing, camera moves (this already matches the reference video style)
2.  Level 2: action tags (pointing, walking) switch pose images or play sprite sequences
3.  Level 3: Spine or Lottie rigs, or image-to-video clips for special shots
Render each scene as its own clip with renderMedia, then concatenate with FFmpeg.
11. Backend API and jobs
Endpoints:
• GET /characters, GET /backgrounds: library listing
• POST /projects: create with script and selected characters
• POST /projects/{id}/analyze: run analyzer, store scene JSON
• PUT /projects/{id}/scenes: save user edits to scene JSON
• POST /projects/{id}/render: queue TTS and render job
• GET /projects/{id}/status: stage and percent
• GET /projects/{id}/download: final MP4
Job stages: analyzing, voicing, rendering_scenes (n of N), concatenating, done, failed. Celery tasks are idempotent and resumable per stage, because a 12-minute video is a long job.
12. Database
• users, projects (script, status, scene_json, timeline_json), characters, backgrounds, jobs (stage, progress, error), renders (output path, duration, created_at)
13. Frontend
• Character picker with preview cards
• Script editor with word count and estimated video length
• Analyze button, then a scene-by-scene review: background dropdown with thumbnails, character pose and expression selectors, editable dialogue text, reorder and delete scenes
• Quick preview of one scene (Remotion Player embedded in the page)
• Render button, progress bar, download
14. Scaling and performance
• Render scenes in parallel across workers (one Remotion render per scene)
• Use concurrency and a headless Chrome pool; start with a small machine, move to a GPU-less 8 vCPU box
• Cache audio and scene clips; only re-render scenes the user edited
• Preview at 480p, final at 1080p
15. Testing, cost and risks
Tests: schema validation, unknown-ID handling, chunk merging, timeline math, one golden render of a 30-second sample compared by duration and frame count.
Cost per 10-minute video (rough): LLM a few cents, TTS the largest cost (depends on provider and characters count), rendering is compute time only. Caching removes repeat cost.
Risks:
• Asset creation takes the most time and decides quality
• Hindi TTS quality differs by provider, so test voices before committing
• Lip-sync is hard, so use back-view and side-view shots, and a simple mouth swap
• Character consistency if you generate art with AI: always use a character sheet or LoRA
• Copyright: use only art you own or generated with rights; do not copy another channel's characters
Part 2: Step-by-Step Prompts
How to use: paste one prompt at a time into the Antigravity agent. Wait for it to finish, run the check listed under it, fix problems, then move on. Always keep CONTEXT.md updated so the agent remembers decisions.
Prompt 0: Project context file
Create CONTEXT.md in the repo root describing the project StoryToon: a tool
that turns a script plus selected characters into an animated 2D cartoon
MP4. Include: the golden rule (LLM only chooses from a fixed asset library),
the architecture pipeline (analyze, validate, TTS, timeline, Remotion render,
FFmpeg concat), the stack (FastAPI, Celery, Redis, Postgres, Remotion,
Next.js, Claude API), and the folder layout. Update this file after every
major step. Do not write any code yet.
Check: file exists and is accurate.
Prompt 1: Monorepo scaffold
Read CONTEXT.md. Scaffold the monorepo: backend (FastAPI with a /health
endpoint), renderer (Remotion TypeScript project with an empty composition),
frontend (Next.js with Tailwind, one home page), assets folders, and a
docker-compose.yml with postgres, redis and the backend. Add .env.example
with ANTHROPIC_API_KEY, ELEVENLABS_API_KEY, AZURE_SPEECH_KEY, DATABASE_URL,
REDIS_URL. Add a README with run instructions. Start each service and show
me that /health returns ok.
Check: docker compose up works, /health returns ok, frontend opens.
Prompt 2: Asset library and manifests
Create the asset library. Define manifest.json formats for characters
(id, display_name, voice, default_pose, poses, expressions) and backgrounds
(tag, description, time_of_day, indoor_outdoor). Create 2 sample characters
with 4 poses and 4 expressions each, and 5 sample backgrounds, using simple
generated placeholder PNGs with clear labels. Write a backend AssetLibrary
service that loads and validates all manifests at startup and exposes
GET /characters and GET /backgrounds. Add tests that fail if a manifest
references a missing file.
Check: endpoints list the sample assets, tests pass.
Prompt 3: Schemas
Create Pydantic models for the Scene JSON contract in CONTEXT.md: Project,
Scene, SceneCharacter, DialogueLine, plus the timeline fields (audio_path,
duration_sec, start_frame, end_frame). Use enums for position, camera,
time_of_day, emotion. Write a validate_against_library(scene_json, library)
function that returns a list of readable errors for any unknown character
id, pose, expression, background tag, sfx or music tag, and for speakers
that are not in the scene. Add unit tests with valid and invalid examples.
Check: tests pass, errors are readable.
Prompt 4: Script analyzer
Build the script analyzer service using the Anthropic API. Input: script
text, selected character ids, the asset library. Output: validated Scene
JSON. Requirements: build the system prompt from the library lists so it
can only use real ids and tags; return JSON only; split scripts over 1500
words into paragraph-aligned chunks and pass a running story state between
chunks; validate with the Pydantic models; on errors retry up to 2 times
appending the validation errors to the prompt; if still invalid, replace bad
values with defaults; merge chunks and renumber scenes. Keep the model name
in an env variable. Expose POST /projects/{id}/analyze. Keep the prompt text
in its own file so I can edit it.
Check: paste a 300-word Hindi story, get valid scenes using only library items.
Prompt 5: Analyzer tests and evaluation
Add tests for the analyzer with the Anthropic client mocked: valid output,
unknown id then successful retry, permanent failure then defaults, chunk
merging. Add a small evaluation script that runs 5 sample scripts in
/samples and prints: scene count, unknown-id count, average lines per scene,
and any scene with more than 3 characters.
Check: tests pass; evaluation script prints a clear report.
Prompt 6: TTS service
Implement a TTS provider interface synthesize(text, voice_id, language) that
returns an audio file path and duration measured with ffprobe. Implement
ElevenLabs and Azure Neural TTS providers. Add a cache keyed by hash of
(text, voice, provider). Normalise loudness with FFmpeg loudnorm. Add a
service that goes through all dialogue lines of a project, generates audio
for each, and writes audio_path and duration_sec back into the scene JSON.
Handle rate limits with retries and exponential backoff. Add tests with a
fake provider.
Check: a project gets audio for every line; a second run uses the cache.
Prompt 7: Timeline builder
Build the timeline builder. From the scene JSON with durations, compute
start_frame and end_frame for every line and every scene using fps from
config (default 30). Rules: 0.5 s pad at scene start, 0.4 s gap between
lines, 0.7 s pad at scene end, frames = ceil(seconds * fps). Write
timeline.json to storage. Add unit tests for the math, including a scene
with one line and a scene with ten lines.
Check: tests pass; frame numbers never overlap.
Prompt 8: Remotion base composition
In /renderer, build a SceneComposition that reads one scene from a props
JSON (timeline format) and renders: the background image full frame, up to
3 characters in left, center and right slots using pose images, and the
dialogue audio as Audio inside Sequence at each start_frame. Add a script
npm run render:scene -- --scene 1 --props path.json --out out.mp4. Use the
placeholder assets and a sample timeline.json from the backend. Render
scene 1 and tell me the output path.
Check: an MP4 plays with the right background, characters and voices in order.
Prompt 9: Character animation
Add animation to the Character component: idle breathing (scale or Y sine
wave), blinking, and a talking animation active only between the speaker's
start_frame and end_frame (head bob plus mouth_open and mouth_closed swap
driven by frame count, or a bob only if no mouth layers exist). Switch
expression overlay from the line's emotion. Switch pose from the line's
action field when present. Keep all animation parameters in one config
file. Render a test scene and describe what moves.
Check: only the speaker moves strongly; others idle.
Prompt 10: Camera, subtitles, music, watermark
Add to the renderer: camera moves (static, slow_zoom_in, slow_zoom_out,
pan_left, pan_right) using interpolate on the background and characters
together; optional subtitle component showing the current line; background
music from the scene music tag at 15 percent volume with fade in and out;
SFX at scene start; a watermark component reading text and logo from
config; fade transition at scene start and end. Add a props flag to turn
subtitles and watermark on or off.
Check: render one scene with each option and confirm they work.
Prompt 11: Render pipeline
Build the render orchestration in the backend: for each scene in
timeline.json call the Remotion render as a subprocess, in parallel with a
configurable worker limit, save scene clips to storage/scenes, skip any
scene whose input hash is unchanged, then concatenate all clips with FFmpeg
concat into the final MP4 in storage/output. Add a draft mode at 480p and a
final mode at 1080p. Return progress as scenes_done of total.
Check: a 5-scene project produces one final MP4; editing one scene re-renders only that scene.
Prompt 12: API, database and job queue
Add the Postgres models (users, projects, jobs, renders) with Alembic
migrations. Wire Celery with Redis: the analyze, voice, render stages as
tasks chained from POST /projects/{id}/render. Each task updates the job
stage and progress and is safe to retry. Add GET /projects/{id}/status,
PUT /projects/{id}/scenes for edits, and GET /projects/{id}/download.
Add simple email-and-password auth with JWT and make all project endpoints
owner-only. Add API tests.
Check: full flow works through curl: create, analyze, render, poll, download.
Prompt 13: Frontend pages
Build the Next.js frontend: login, project list, new project page with
character picker cards (image, name, voice), a script textarea with word
count and estimated length, and an Analyze button. Use TanStack Query for
API calls and Tailwind for styling. Show loading and error states. Keep the
UI clean and mobile friendly.
Check: you can create a project and see analyzed scenes returned.
Prompt 14: Scene review editor
Build the scene review editor page. For each scene show: background
dropdown with thumbnails, character rows with pose and expression
selectors and position, editable dialogue lines with speaker dropdown,
camera select, music select, and delete or reorder scene buttons. Add a
Preview Scene button using the Remotion Player embedded in the page with
the placeholder audio. Save edits with PUT /projects/{id}/scenes. Validate
on the client before saving.
Check: edit a scene, preview it, save, and re-render it.
Prompt 15: Render page and progress
Build the render page: choose draft or final quality, toggle subtitles and
watermark, press Render, then poll status every 3 seconds and show the
stage name, scenes done of total, and a progress bar. When finished, show a
video player and a download button. Show a clear error message and a Retry
button if the job fails.
Check: a full run from script to downloaded MP4 works in the browser.
Prompt 16: Character upload and polish
Add a Character Studio: users upload a pose set (PNG with transparent
background), name the character, assign expressions and pick a voice from
a list with a preview button. Validate image sizes and anchor alignment and
show warnings. Add a background upload with tags. Store files in the asset
folders and update manifests through the API.
Check: a user-added character appears in the picker and renders correctly.
Prompt 17: Hardening and deployment
Harden the project: input size limits on scripts, rate limiting per user,
timeouts on every external call, structured logging with job ids, cleanup of
old temp files, S3-compatible storage as an option, health checks for each
service, and a production docker-compose plus a deployment guide for a
single VPS with 8 vCPU. Add a GitHub Actions workflow that runs backend
tests, frontend lint and a renderer type check.
Check: CI is green and the deployment guide works from a clean machine.
Part 3: Working Tips
• Build in order. Do not start the frontend before the pipeline renders a video from the command line
• After each prompt ask the agent: Run the tests, show me the results, then update CONTEXT.md
• If the agent drifts, paste the Scene JSON contract again and tell it to follow it exactly
• Keep one sample script (about 300 words, Hindi) and re-run it after every step to catch regressions
• Start with 2 characters and 5 backgrounds. Add more assets only after the pipeline is stable
• Use your own original characters and backgrounds so the channel look is yours