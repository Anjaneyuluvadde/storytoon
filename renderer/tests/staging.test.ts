import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { test } from "node:test";
import { ANIMATION_CONFIG } from "../src/config/animation.ts";
import { collectSceneAssetKeys, stageScenesAssets } from "../src/lib/staging.ts";
import { TimelineValidationError, type TimelineScene } from "../src/lib/timeline.ts";

function setupFakeRepo(): { repoRoot: string; scenes: TimelineScene[] } {
  const repoRoot = fs.mkdtempSync(path.join(os.tmpdir(), "storytoon-stage-repo-"));
  const writeNonEmpty = (rel: string, data = "ok") => {
    const full = path.join(repoRoot, ...rel.split("/"));
    fs.mkdirSync(path.dirname(full), { recursive: true });
    fs.writeFileSync(full, data, "utf-8");
  };

  writeNonEmpty(".env", "SECRET=DO_NOT_STAGE");
  writeNonEmpty("storage/dev.db", "sqlite-secret");
  writeNonEmpty("assets/backgrounds/bg1.png");
  writeNonEmpty("assets/music/m1.wav");
  writeNonEmpty("assets/sfx/s1.wav");
  writeNonEmpty("assets/characters/ramu/poses/standing.png");
  writeNonEmpty("assets/characters/ramu/poses/pointing.png");
  writeNonEmpty("assets/characters/ramu/expressions/happy.png");
  writeNonEmpty("assets/characters/ramu/expressions/mouth_open.png");
  writeNonEmpty("assets/characters/ramu/expressions/mouth_closed.png");
  writeNonEmpty(`storage/audio/${"1".repeat(64)}.wav`, "RIFF");

  const fontDir = path.join(
    repoRoot,
    "renderer",
    "node_modules",
    "@fontsource",
    "noto-sans-devanagari",
    "files",
  );
  fs.mkdirSync(fontDir, { recursive: true });
  for (const subset of ANIMATION_CONFIG.fonts.subsets) {
    fs.writeFileSync(path.join(fontDir, subset.sourceFileName), "woff2", "utf-8");
  }

  const scene1: TimelineScene = {
    id: 1,
    start_frame: 0,
    end_frame: 108,
    duration_frames: 108,
    background: "backgrounds/bg1.png",
    time_of_day: "day",
    camera: "static",
    music: "music/m1.wav",
    sfx: ["sfx/s1.wav"],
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
        subtitle: "नमस्ते",
        audio_path: `audio/${"1".repeat(64)}.wav`,
        duration_sec: 2.4,
        start_frame: 15,
        end_frame: 87,
        duration_frames: 72,
      },
    ],
  };

  return { repoRoot, scenes: [scene1] };
}

test("stageScenesAssets stages only needed scene assets + fonts and cleans up", () => {
  const { repoRoot, scenes } = setupFakeRepo();
  try {
    const keys = collectSceneAssetKeys(scenes);
    assert.ok(keys.includes("backgrounds/bg1.png"));
    assert.ok(keys.includes(`audio/${"1".repeat(64)}.wav`));

    const handle = stageScenesAssets(scenes, { repoRoot });
    assert.ok(fs.existsSync(handle.stagingDir));
    assert.equal(fs.existsSync(path.join(handle.stagingDir, ".env")), false);
    assert.equal(fs.existsSync(path.join(handle.stagingDir, "dev.db")), false);
    for (const subset of ANIMATION_CONFIG.fonts.subsets) {
      assert.ok(fs.existsSync(path.join(handle.stagingDir, ...subset.stagedKey.split("/"))));
    }

    handle.cleanup();
    assert.equal(fs.existsSync(handle.stagingDir), false);
  } finally {
    fs.rmSync(repoRoot, { recursive: true, force: true });
  }
});

test("stageScenesAssets fails clearly on missing asset and removes staging dir on failure", () => {
  const { repoRoot, scenes } = setupFakeRepo();
  const explicitStageDir = path.join(os.tmpdir(), `storytoon-fail-stage-${Date.now()}`);
  try {
    // Missing source file fails before staging
    fs.rmSync(path.join(repoRoot, "assets", "sfx", "s1.wav"));
    assert.throws(
      () => stageScenesAssets(scenes, { repoRoot, stagingDir: explicitStageDir }),
      (err: unknown) =>
        err instanceof TimelineValidationError && err.message.includes("sfx/s1.wav"),
    );
    assert.equal(fs.existsSync(explicitStageDir), false);

    // Restored source, but forced missing staged file triggers verify failure and cleans up
    fs.writeFileSync(path.join(repoRoot, "assets", "sfx", "s1.wav"), "ok", "utf-8");
    assert.throws(
      () =>
        stageScenesAssets(scenes, {
          repoRoot,
          stagingDir: explicitStageDir,
          forceMissingKey: "backgrounds/bg1.png",
        }),
      (err: unknown) =>
        err instanceof TimelineValidationError &&
        err.message.includes("backgrounds/bg1.png"),
    );
    assert.equal(fs.existsSync(explicitStageDir), false);
  } finally {
    fs.rmSync(explicitStageDir, { recursive: true, force: true });
    fs.rmSync(repoRoot, { recursive: true, force: true });
  }
});
