import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { ensureBrowser } from "@remotion/renderer";
import {
  resolveOutputTargetPath,
  resolveRenderConcurrency,
  resolveTimelineInputPath,
  UnsafePathError,
} from "../lib/paths.ts";
import { prepareProjectBundle, renderPreparedScene, renderPreparedStill } from "../lib/render.ts";
import {
  TimelineValidationError,
  validateTimelineDocument,
  type CameraType,
  type TimelineDocument,
} from "../lib/timeline.ts";

function countStoryToonTmpDirs(): string[] {
  return fs
    .readdirSync(os.tmpdir())
    .filter(
      (name) =>
        name.startsWith("storytoon-stage-") ||
        name.startsWith("storytoon-bundle-") ||
        name.startsWith("storytoon-job-"),
    );
}

async function main(): Promise<void> {
  const rendererDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..", "..");
  const repoRoot = path.resolve(rendererDir, "..");
  const entryPoint = path.join(rendererDir, "src", "index.ts");

  const timelineArg = process.argv[2] ?? "storage/timelines/hindi_sample.json";
  const timelinePath = resolveTimelineInputPath(repoRoot, timelineArg);
  const timeline = validateTimelineDocument(
    JSON.parse(fs.readFileSync(timelinePath, "utf-8")) as unknown,
  );
  const concurrency = resolveRenderConcurrency(1);
  assert.equal(concurrency, 1);

  console.log("SMOKE: ensuring Remotion Chrome Headless Shell browser is ready...");
  const browserStatus = await ensureBrowser({
    onBrowserDownload: () => {
      console.log("SMOKE: downloading Chrome Headless Shell...");
      return { version: null, onProgress: () => undefined };
    },
  });
  console.log(`SMOKE: browser status=${browserStatus.type}`);

  // 1. Check outside storage/output/ is rejected
  assert.throws(
    () => resolveOutputTargetPath(repoRoot, "storage/evil.mp4", ".mp4"),
    UnsafePathError,
  );

  // 2. Check missing staged file stops cleanly with clear error & cleans up temp dirs
  const beforeTmp = new Set(countStoryToonTmpDirs());
  const scene1 = timeline.scenes[0]!;
  let missingErr = "";
  try {
    await prepareProjectBundle({
      repoRoot,
      entryPoint,
      scenes: [scene1],
      forceMissingKey: scene1.background,
    });
  } catch (err: unknown) {
    missingErr = err instanceof Error ? err.message : String(err);
  }
  assert.ok(missingErr.includes(scene1.background), `Expected key in error: ${missingErr}`);
  console.log(`SMOKE_MISSING_ASSET_ERR: ${missingErr}`);

  // 3. Render scene 1 draft (287 frames) with subtitles & watermark, and dialogue-only
  const bundleHandle = await prepareProjectBundle({
    repoRoot,
    entryPoint,
    scenes: [scene1],
  });
  try {
    const outFull = resolveOutputTargetPath(
      repoRoot,
      "storage/output/smoke_scene1_sub_wm.mp4",
      ".mp4",
    );
    const fullRes = await renderPreparedScene({
      serveUrl: bundleHandle.serveUrl,
      timeline,
      sceneId: scene1.id,
      outputPath: outFull,
      quality: "draft",
      subtitles: true,
      watermark: true,
      noMusic: false,
      noSfx: false,
      concurrency,
    });
    console.log(
      `SMOKE_SCENE_FULL: out=storage/output/smoke_scene1_sub_wm.mp4 ` +
        `size=${fullRes.width}x${fullRes.height} frames=${fullRes.durationInFrames}`,
    );

    const outAudioOnly = resolveOutputTargetPath(
      repoRoot,
      "storage/output/smoke_scene1_dialogue_only.mp4",
      ".mp4",
    );
    const audioOnlyRes = await renderPreparedScene({
      serveUrl: bundleHandle.serveUrl,
      timeline,
      sceneId: scene1.id,
      outputPath: outAudioOnly,
      quality: "draft",
      subtitles: false,
      watermark: false,
      noMusic: true,
      noSfx: true,
      concurrency,
    });
    console.log(
      `SMOKE_SCENE_DIALOGUE_ONLY: out=storage/output/smoke_scene1_dialogue_only.mp4 ` +
        `size=${audioOnlyRes.width}x${audioOnlyRes.height} frames=${audioOnlyRes.durationInFrames}`,
    );

    // 4. Stills for speaker-only animation verification (scene start, narrator, ramu, gap, sita)
    const stillFrames: Array<{ name: string; frame: number }> = [
      { name: "still_scene_start.png", frame: 0 },
      { name: "still_narrator_a.png", frame: 40 },
      { name: "still_narrator_b.png", frame: 44 },
      { name: "still_between_lines.png", frame: 135 },
      { name: "still_ramu_a.png", frame: 150 },
      { name: "still_ramu_b.png", frame: 154 },
      { name: "still_sita_a.png", frame: 236 },
      { name: "still_sita_b.png", frame: 240 },
    ];
    for (const item of stillFrames) {
      const dest = resolveOutputTargetPath(repoRoot, `storage/output/${item.name}`, ".png");
      await renderPreparedStill({
        serveUrl: bundleHandle.serveUrl,
        timeline,
        sceneId: scene1.id,
        frame: item.frame,
        outputPath: dest,
        quality: "draft",
        subtitles: true,
        watermark: true,
      });
      console.log(`SMOKE_STILL: frame=${item.frame} out=storage/output/${item.name}`);
    }
  } finally {
    bundleHandle.cleanup();
  }

  // 5. Mixed Hindi (conjuncts + matras) + Latin + digits still, plus one still per camera type
  const mixedTimeline: TimelineDocument = structuredClone(timeline);
  mixedTimeline.scenes[0]!.lines[1]!.subtitle = "नमस्ते Ramu 123 — प्रस्थान और विज्ञान!";
  const cameras: CameraType[] = [
    "static",
    "slow_zoom_in",
    "slow_zoom_out",
    "pan_left",
    "pan_right",
  ];

  const mixedBundle = await prepareProjectBundle({
    repoRoot,
    entryPoint,
    scenes: [mixedTimeline.scenes[0]!],
  });
  try {
    const devOut = resolveOutputTargetPath(
      repoRoot,
      "storage/output/still_devanagari_mixed.png",
      ".png",
    );
    await renderPreparedStill({
      serveUrl: mixedBundle.serveUrl,
      timeline: mixedTimeline,
      sceneId: 1,
      frame: 150,
      outputPath: devOut,
      quality: "draft",
      subtitles: true,
      watermark: true,
    });
    console.log("SMOKE_STILL_DEVANAGARI: out=storage/output/still_devanagari_mixed.png");

    for (const cam of cameras) {
      const camTimeline: TimelineDocument = structuredClone(timeline);
      camTimeline.scenes[0]!.camera = cam;
      const camOut = resolveOutputTargetPath(
        repoRoot,
        `storage/output/still_cam_${cam}.png`,
        ".png",
      );
      await renderPreparedStill({
        serveUrl: mixedBundle.serveUrl,
        timeline: camTimeline,
        sceneId: 1,
        frame: Math.floor(camTimeline.scenes[0]!.duration_frames / 2),
        outputPath: camOut,
        quality: "draft",
        subtitles: false,
        watermark: false,
      });
      console.log(`SMOKE_STILL_CAM: camera=${cam} out=storage/output/still_cam_${cam}.png`);
    }
  } finally {
    mixedBundle.cleanup();
  }

  const afterTmp = countStoryToonTmpDirs().filter((name) => !beforeTmp.has(name));
  assert.deepEqual(afterTmp, [], `Temp directories left behind: ${afterTmp.join(", ")}`);
  console.log(`SMOKE_TEMP_CHECK: leftover_dirs=${afterTmp.length}`);
}

main().catch((err: unknown) => {
  if (err instanceof TimelineValidationError) {
    console.error(`SMOKE_VALIDATION_ERROR: ${err.message}`);
  } else {
    console.error(`SMOKE_ERROR: ${err instanceof Error ? err.message : String(err)}`);
  }
  process.exit(1);
});
