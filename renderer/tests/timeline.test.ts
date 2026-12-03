import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { test } from "node:test";
import {
  resolveAssetSourcePath,
  resolveOutputTargetPath,
  resolveRenderConcurrency,
  resolveTimelineInputPath,
  UnsafePathError,
} from "../src/lib/paths.ts";
import {
  getTimelineScene,
  TimelineValidationError,
  validateRelativeAssetKey,
  validateTimelineDocument,
  type TimelineDocument,
} from "../src/lib/timeline.ts";

function makeValidTimeline(): TimelineDocument {
  return {
    version: "1.0",
    fps: 30,
    width: 1920,
    height: 1080,
    total_frames: 108,
    source_hash: "a".repeat(64),
    scenes: [
      {
        id: 1,
        start_frame: 0,
        end_frame: 108,
        duration_frames: 108,
        background: "backgrounds/village_road_day.png",
        time_of_day: "day",
        camera: "slow_zoom_in",
        music: "music/light_village.wav",
        sfx: ["sfx/birds.wav"],
        characters: [
          {
            id: "ramu",
            position: "left",
            pose: "standing",
            expression: "happy",
            pose_path: "characters/ramu/poses/standing.png",
            expression_path: "characters/ramu/expressions/happy.png",
            mouth_open_path: "characters/ramu/expressions/mouth_open.png",
            mouth_closed_path: "characters/ramu/expressions/mouth_closed.png",
          },
        ],
        lines: [
          {
            speaker: "ramu",
            emotion: "happy",
            action: "pointing",
            emotion_expression_path: "characters/ramu/expressions/happy.png",
            action_pose_path: "characters/ramu/poses/pointing.png",
            subtitle: "नमस्ते Ramu 123!",
            audio_path: `audio/${"b".repeat(64)}.wav`,
            duration_sec: 2.4,
            start_frame: 15,
            end_frame: 87,
            duration_frames: 72,
          },
        ],
      },
    ],
  };
}

test("validateTimelineDocument accepts valid timeline across all allowed fps values", () => {
  for (const fps of [24, 25, 30, 50, 60] as const) {
    const doc = makeValidTimeline();
    doc.fps = fps;
    const validated = validateTimelineDocument(doc);
    assert.equal(validated.fps, fps);
    assert.equal(getTimelineScene(validated, 1).id, 1);
  }
});

test("validateTimelineDocument rejects invalid version, frames, fps, contiguity, and hostile keys", () => {
  const badVersion = { ...makeValidTimeline(), version: "2.0" };
  assert.throws(() => validateTimelineDocument(badVersion), TimelineValidationError);

  const badFps = { ...makeValidTimeline(), fps: 29.97 };
  assert.throws(() => validateTimelineDocument(badFps), TimelineValidationError);

  const nonIntFrame = makeValidTimeline();
  nonIntFrame.scenes[0]!.lines[0]!.start_frame = 15.5;
  assert.throws(() => validateTimelineDocument(nonIntFrame), TimelineValidationError);

  const nonContiguous = makeValidTimeline();
  nonContiguous.scenes.push({
    ...nonContiguous.scenes[0]!,
    id: 2,
    start_frame: 109,
    end_frame: 217,
  });
  nonContiguous.total_frames = 216;
  assert.throws(() => validateTimelineDocument(nonContiguous), TimelineValidationError);

  for (const hostileKey of [
    "../secret.png",
    "/etc/passwd",
    "C:\\Windows\\win.ini",
    "https://example.com/bg.png",
    "backgrounds\\village_road_day.png",
    "audio/../../.env",
  ]) {
    assert.throws(
      () => validateRelativeAssetKey(hostileKey, "test_key"),
      (err: unknown) =>
        err instanceof TimelineValidationError && err.message.includes(hostileKey),
    );
  }
});

test("path resolvers constrain timelines, outputs, assets, and block escapes", () => {
  const tmpRoot = fs.mkdtempSync(path.join(os.tmpdir(), "storytoon-paths-"));
  try {
    fs.mkdirSync(path.join(tmpRoot, "storage", "timelines"), { recursive: true });
    fs.mkdirSync(path.join(tmpRoot, "storage", "output"), { recursive: true });
    fs.mkdirSync(path.join(tmpRoot, "storage", "audio"), { recursive: true });
    fs.mkdirSync(path.join(tmpRoot, "renderer", "fixtures"), { recursive: true });
    fs.mkdirSync(path.join(tmpRoot, "assets", "backgrounds"), { recursive: true });

    const outsideDir = path.join(tmpRoot, "outside");
    fs.mkdirSync(outsideDir, { recursive: true });
    const outsideJson = path.join(outsideDir, "evil.json");
    fs.writeFileSync(outsideJson, "{}", "utf-8");

    const okTimeline = path.join(tmpRoot, "storage", "timelines", "ok.json");
    fs.writeFileSync(okTimeline, "{}", "utf-8");
    assert.equal(
      resolveTimelineInputPath(tmpRoot, "storage/timelines/ok.json"),
      fs.realpathSync(okTimeline),
    );

    const okFixture = path.join(tmpRoot, "renderer", "fixtures", "sample.json");
    fs.writeFileSync(okFixture, "{}", "utf-8");
    assert.equal(
      resolveTimelineInputPath(tmpRoot, "renderer/fixtures/sample.json"),
      fs.realpathSync(okFixture),
    );

    assert.throws(
      () => resolveTimelineInputPath(tmpRoot, "outside/evil.json"),
      UnsafePathError,
    );
    assert.throws(
      () => resolveTimelineInputPath(tmpRoot, "storage/timelines/../../outside/evil.json"),
      UnsafePathError,
    );

    // Junction escape test (works without admin on Windows)
    const escapeJunction = path.join(tmpRoot, "storage", "output", "escape_dir");
    fs.symlinkSync(outsideDir, escapeJunction, "junction");
    assert.throws(
      () => resolveOutputTargetPath(tmpRoot, "storage/output/escape_dir/out.mp4", ".mp4"),
      UnsafePathError,
    );

    assert.throws(
      () => resolveOutputTargetPath(tmpRoot, "storage/../outside/out.mp4", ".mp4"),
      UnsafePathError,
    );
    assert.throws(
      () => resolveOutputTargetPath(tmpRoot, "storage/output/out.txt", ".mp4"),
      UnsafePathError,
    );
    assert.equal(
      resolveOutputTargetPath(tmpRoot, "storage/output/scene1.mp4", ".mp4"),
      path.join(fs.realpathSync(path.join(tmpRoot, "storage", "output")), "scene1.mp4"),
    );

    // Asset key routing: audio/ -> storage/, others -> assets/
    const bgFile = path.join(tmpRoot, "assets", "backgrounds", "a.png");
    fs.writeFileSync(bgFile, "png", "utf-8");
    const audioKey = `audio/${"a".repeat(64)}.wav`;
    const audioFile = path.join(tmpRoot, "storage", "audio", `${"a".repeat(64)}.wav`);
    fs.writeFileSync(audioFile, "RIFF", "utf-8");
    assert.equal(
      resolveAssetSourcePath(tmpRoot, "backgrounds/a.png"),
      fs.realpathSync(bgFile),
    );
    assert.equal(
      resolveAssetSourcePath(tmpRoot, audioKey),
      fs.realpathSync(audioFile),
    );
  } finally {
    fs.rmSync(tmpRoot, { recursive: true, force: true });
  }
});

test("resolveRenderConcurrency defaults to 1 and hard-caps at 2", () => {
  assert.equal(resolveRenderConcurrency(undefined, undefined), 1);
  assert.equal(resolveRenderConcurrency(undefined, ""), 1);
  assert.equal(resolveRenderConcurrency(undefined, "2"), 2);
  assert.equal(resolveRenderConcurrency(undefined, "8"), 2);
  assert.equal(resolveRenderConcurrency(4, "1"), 2);
  assert.throws(() => resolveRenderConcurrency(0), UnsafePathError);
  assert.throws(() => resolveRenderConcurrency("abc"), UnsafePathError);
});
