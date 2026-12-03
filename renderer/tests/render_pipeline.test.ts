import assert from "node:assert/strict";
import { execFileSync, spawnSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import test from "node:test";
import {
  computeOptionsHash,
  computeSceneCacheKey,
  hashFileSha256Memoized,
  pruneSceneCache,
  verifyCachedSceneClip,
  type ClipMetadata,
  type SceneRenderOptions,
} from "../src/lib/cache.ts";
import {
  applyOutputRetention,
  assertSufficientDiskSpace,
  buildAudioConcatFilterScript,
  concatSceneClips,
  DiskSpaceError,
  estimateRequiredDiskBytes,
  type SceneClipInput,
} from "../src/lib/concat.ts";
import {
  deriveProjectOutputPath,
  normalizeSafeProjectId,
  resolveMaxRenderWorkers,
  resolveRenderCooldownSec,
} from "../src/lib/paths.ts";
import { ChildProcessCancelledError } from "../src/lib/process.ts";
import {
  estimateProjectRenderSeconds,
  RenderEstimatedTooLongError,
  renderProject,
  SceneRenderError,
} from "../src/lib/project_render.ts";
import type { TimelineDocument, TimelineScene } from "../src/lib/timeline.ts";

const DEFAULT_OPTIONS: SceneRenderOptions = {
  quality: "draft",
  subtitles: false,
  watermark: false,
  noMusic: false,
  noSfx: false,
};

const DUMMY_META: ClipMetadata = {
  sizeBytes: 1024,
  durationSec: 2,
  videoDurationSec: 2,
  audioDurationSec: 2,
  width: 854,
  height: 480,
  pixFmt: "yuv420p",
  colorSpace: "bt709",
  colorRange: "tv",
  rFrameRate: "30/1",
  avgFrameRate: "30/1",
  nbFrames: 60,
  nbReadFrames: 60,
  audioCodec: "aac",
  sampleRate: 48000,
  audioBitRate: 192000,
};

function makeFakeRepo(): {
  repoRoot: string;
  timeline: TimelineDocument;
  timelinePath: string;
  cleanup: () => void;
} {
  const repoRoot = fs.mkdtempSync(path.join(os.tmpdir(), "storytoon-pipeline-test-"));
  const assetsDir = path.join(repoRoot, "assets");
  const storageDir = path.join(repoRoot, "storage");
  fs.mkdirSync(path.join(assetsDir, "backgrounds"), { recursive: true });
  fs.mkdirSync(path.join(assetsDir, "characters", "hero", "poses"), { recursive: true });
  fs.mkdirSync(path.join(assetsDir, "characters", "hero", "expressions"), { recursive: true });
  fs.mkdirSync(path.join(assetsDir, "music"), { recursive: true });
  fs.mkdirSync(path.join(storageDir, "audio"), { recursive: true });
  fs.mkdirSync(path.join(storageDir, "timelines"), { recursive: true });
  fs.mkdirSync(path.join(storageDir, "scenes"), { recursive: true });
  fs.mkdirSync(path.join(storageDir, "output"), { recursive: true });

  fs.writeFileSync(path.join(assetsDir, "backgrounds", "bg1.png"), Buffer.from("BG1_V1"));
  fs.writeFileSync(path.join(assetsDir, "backgrounds", "bg2.png"), Buffer.from("BG2_V1"));
  fs.writeFileSync(
    path.join(assetsDir, "characters", "hero", "poses", "standing.png"),
    Buffer.from("POSE_STANDING"),
  );
  fs.writeFileSync(
    path.join(assetsDir, "characters", "hero", "expressions", "neutral.png"),
    Buffer.from("EXPR_NEUTRAL"),
  );
  fs.writeFileSync(path.join(assetsDir, "music", "theme.wav"), Buffer.from("MUSIC_THEME"));

  const wavHash1 = "a".repeat(64);
  const wavHash2 = "b".repeat(64);
  fs.writeFileSync(path.join(storageDir, "audio", `${wavHash1}.wav`), Buffer.from("WAV1"));
  fs.writeFileSync(path.join(storageDir, "audio", `${wavHash2}.wav`), Buffer.from("WAV2"));

  const scene1: TimelineScene = {
    id: 1,
    start_frame: 0,
    end_frame: 60,
    duration_frames: 60,
    background: "backgrounds/bg1.png",
    time_of_day: "day",
    camera: "static",
    music: "music/theme.wav",
    sfx: [],
    characters: [
      {
        id: "hero",
        position: "left",
        pose: "standing",
        expression: "neutral",
        pose_path: "characters/hero/poses/standing.png",
        expression_path: "characters/hero/expressions/neutral.png",
        mouth_open_path: null,
        mouth_closed_path: null,
      },
    ],
    lines: [
      {
        speaker: "hero",
        emotion: "neutral",
        action: null,
        emotion_expression_path: "characters/hero/expressions/neutral.png",
        action_pose_path: null,
        subtitle: "Line one",
        audio_path: `audio/${wavHash1}.wav`,
        duration_sec: 1.0,
        start_frame: 15,
        end_frame: 45,
        duration_frames: 30,
      },
    ],
  };

  const scene2: TimelineScene = {
    ...scene1,
    id: 2,
    start_frame: 60,
    end_frame: 120,
    duration_frames: 60,
    background: "backgrounds/bg2.png",
    lines: [
      {
        ...scene1.lines[0]!,
        subtitle: "Line two",
        audio_path: `audio/${wavHash2}.wav`,
      },
    ],
  };

  const timeline: TimelineDocument = {
    version: "1.0",
    fps: 30,
    width: 1920,
    height: 1080,
    total_frames: 120,
    source_hash: "c".repeat(64),
    scenes: [scene1, scene2],
  };

  const timelinePath = path.join(storageDir, "timelines", "proj1.json");
  fs.writeFileSync(timelinePath, JSON.stringify(timeline), "utf-8");

  return {
    repoRoot,
    timeline,
    timelinePath,
    cleanup: () => fs.rmSync(repoRoot, { recursive: true, force: true }),
  };
}

test("cache key invalidates on asset byte change, options change, and own scene change only", () => {
  const { repoRoot, timeline, cleanup } = makeFakeRepo();
  try {
    const memo1 = new Map<string, string>();
    const s1KeyInitial = computeSceneCacheKey({
      repoRoot,
      timeline,
      scene: timeline.scenes[0]!,
      options: DEFAULT_OPTIONS,
      rendererCodeHash: "renderer_v1",
      assetHashMemo: memo1,
    });
    const s2KeyInitial = computeSceneCacheKey({
      repoRoot,
      timeline,
      scene: timeline.scenes[1]!,
      options: DEFAULT_OPTIONS,
      rendererCodeHash: "renderer_v1",
      assetHashMemo: memo1,
    });

    // Editing scene 1 subtitle + shifting scene 2 global start_frame must NOT invalidate scene 2.
    const editedTimeline: TimelineDocument = {
      ...timeline,
      total_frames: 150,
      scenes: [
        {
          ...timeline.scenes[0]!,
          end_frame: 90,
          duration_frames: 90,
          lines: [{ ...timeline.scenes[0]!.lines[0]!, subtitle: "Edited line one" }],
        },
        {
          ...timeline.scenes[1]!,
          start_frame: 90,
          end_frame: 150,
        },
      ],
    };

    const s1KeyEdited = computeSceneCacheKey({
      repoRoot,
      timeline: editedTimeline,
      scene: editedTimeline.scenes[0]!,
      options: DEFAULT_OPTIONS,
      rendererCodeHash: "renderer_v1",
      assetHashMemo: new Map(),
    });
    const s2KeyShifted = computeSceneCacheKey({
      repoRoot,
      timeline: editedTimeline,
      scene: editedTimeline.scenes[1]!,
      options: DEFAULT_OPTIONS,
      rendererCodeHash: "renderer_v1",
      assetHashMemo: new Map(),
    });
    assert.notEqual(s1KeyEdited, s1KeyInitial);
    assert.equal(s2KeyShifted, s2KeyInitial);

    // Changing option invalidates cache key.
    const s1SubtitlesKey = computeSceneCacheKey({
      repoRoot,
      timeline,
      scene: timeline.scenes[0]!,
      options: { ...DEFAULT_OPTIONS, subtitles: true },
      rendererCodeHash: "renderer_v1",
      assetHashMemo: new Map(),
    });
    assert.notEqual(s1SubtitlesKey, s1KeyInitial);

    // Replacing an asset PNG's bytes at the same filename invalidates only scenes using it.
    fs.writeFileSync(
      path.join(repoRoot, "assets", "backgrounds", "bg1.png"),
      Buffer.from("BG1_V2"),
    );
    const s1AssetChanged = computeSceneCacheKey({
      repoRoot,
      timeline,
      scene: timeline.scenes[0]!,
      options: DEFAULT_OPTIONS,
      rendererCodeHash: "renderer_v1",
      assetHashMemo: new Map(),
    });
    assert.notEqual(s1AssetChanged, s1KeyInitial);
  } finally {
    cleanup();
  }
});

test("hashFileSha256Memoized caches digest within a run even if queried multiple times", () => {
  const { repoRoot, cleanup } = makeFakeRepo();
  try {
    const filePath = path.join(repoRoot, "assets", "music", "theme.wav");
    const memo = new Map<string, string>();
    const first = hashFileSha256Memoized(filePath, memo);
    assert.equal(memo.size, 1);

    // Overwrite file on disk; memoized lookup must return the memoized value without re-reading.
    fs.writeFileSync(filePath, Buffer.from("CHANGED_ON_DISK"));
    const second = hashFileSha256Memoized(filePath, memo);
    assert.equal(second, first);
  } finally {
    cleanup();
  }
});

test("verifyCachedSceneClip rejects zero-byte or corrupt clips and pruneSceneCache removes oldest", () => {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "storytoon-cache-test-"));
  try {
    const zeroFile = path.join(tmpDir, "zero.mp4");
    fs.writeFileSync(zeroFile, Buffer.alloc(0));
    const resZero = verifyCachedSceneClip(zeroFile, {
      width: 854,
      height: 480,
      fps: 30,
      frames: 60,
    });
    assert.equal(resZero.valid, false);

    const corruptFile = path.join(tmpDir, "corrupt.mp4");
    fs.writeFileSync(corruptFile, Buffer.from("NOT_A_VALID_MP4"));
    const resCorrupt = verifyCachedSceneClip(corruptFile, {
      width: 854,
      height: 480,
      fps: 30,
      frames: 60,
    });
    assert.equal(resCorrupt.valid, false);

    // Prune oldest-first while preserving active file.
    const projA = path.join(tmpDir, "projA");
    fs.mkdirSync(projA, { recursive: true });
    const oldClip = path.join(projA, "old.mp4");
    const midClip = path.join(projA, "mid.mp4");
    const newClip = path.join(projA, "new.mp4");
    fs.writeFileSync(oldClip, Buffer.alloc(400));
    fs.writeFileSync(midClip, Buffer.alloc(400));
    fs.writeFileSync(newClip, Buffer.alloc(400));
    fs.utimesSync(oldClip, new Date(1000), new Date(1000));
    fs.utimesSync(midClip, new Date(2000), new Date(2000));
    fs.utimesSync(newClip, new Date(3000), new Date(3000));

    const pruned = pruneSceneCache(tmpDir, 700, new Set([oldClip]));
    assert.equal(fs.existsSync(oldClip), true);
    assert.equal(fs.existsSync(midClip), false);
    assert.equal(pruned.removedFiles.length, 2);
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});

test("output path derivation, retention, disk guard, and audio filter math work cleanly", () => {
  const { repoRoot, cleanup } = makeFakeRepo();
  try {
    const validOut = deriveProjectOutputPath(
      repoRoot,
      "123e4567-e89b-12d3-a456-426614174000",
      "0123456789abcdef",
    );
    assert.equal(
      path.basename(validOut),
      "123e4567-e89b-12d3-a456-426614174000_0123456789abcdef.mp4",
    );

    assert.throws(() => normalizeSafeProjectId("../escape"));
    assert.throws(() => normalizeSafeProjectId("bad/slash"));
    assert.throws(() => deriveProjectOutputPath(repoRoot, "proj1", "not-hex"));

    const outputDir = path.join(repoRoot, "storage", "output");
    const f1 = path.join(outputDir, "projA_1111111111111111.mp4");
    const f2 = path.join(outputDir, "projA_2222222222222222.mp4");
    const f3 = path.join(outputDir, "projA_3333333333333333.mp4");
    const other = path.join(outputDir, "projB_1111111111111111.mp4");
    fs.writeFileSync(f1, "1");
    fs.writeFileSync(f2, "2");
    fs.writeFileSync(f3, "3");
    fs.writeFileSync(other, "4");
    fs.utimesSync(f1, new Date(1000), new Date(1000));
    fs.utimesSync(f2, new Date(2000), new Date(2000));
    fs.utimesSync(f3, new Date(3000), new Date(3000));

    const deleted = applyOutputRetention(outputDir, "projA", 2, f3);
    assert.deepEqual(deleted, [path.resolve(f1)]);
    assert.equal(fs.existsSync(f1), false);
    assert.equal(fs.existsSync(f2), true);
    assert.equal(fs.existsSync(f3), true);
    assert.equal(fs.existsSync(other), true);

    assert.throws(
      () => assertSufficientDiskSpace(outputDir, 500_000_000, 500_000_000, () => 100_000_000),
      DiskSpaceError,
    );

    const reqBytes = estimateRequiredDiskBytes(18000, 30, "draft");
    assert.equal(reqBytes > 100_000_000, true);

    const filter = buildAudioConcatFilterScript(
      [{ durationFrames: 287 }, { durationFrames: 105 }],
      30,
    );
    assert.equal(filter.totalSamples, (287 + 105) * 1600);
    assert.match(filter.filterScript, /end_sample=459200,apad=whole_len=459200/);
    assert.match(filter.filterScript, /end_sample=168000,apad=whole_len=168000/);
    assert.match(filter.filterScript, /\[a0\]\[a1\]concat=n=2:v=0:a=1\[aout\]/);

    assert.equal(resolveMaxRenderWorkers(5, undefined), 2);
    assert.equal(resolveRenderCooldownSec(undefined, undefined), 5);
    assert.equal(resolveRenderCooldownSec(undefined, "1.5"), 1.5);
    assert.throws(() => resolveRenderCooldownSec(-1, undefined));
  } finally {
    cleanup();
  }
});

test("renderProject handles retries, single bundle, allow-long guard, and cancel preserving cache", async () => {
  const { repoRoot, timeline, timelinePath, cleanup } = makeFakeRepo();
  try {
    const rendererDir = path.resolve(repoRoot, "renderer");
    const outputPath = deriveProjectOutputPath(
      repoRoot,
      "proj1",
      computeOptionsHash(DEFAULT_OPTIONS).slice(0, 16),
    );

    // 1. Refuse > 60 min final render without allowLong.
    const longTimeline: TimelineDocument = {
      ...timeline,
      total_frames: 18_000, // ~122 min at 0.406 s/frame
    };
    await assert.rejects(
      () =>
        renderProject({
          repoRoot,
          rendererDir,
          timelinePath,
          timeline: longTimeline,
          projectId: "proj1",
          outputPath,
          quality: "final",
          subtitles: false,
          watermark: false,
          noMusic: false,
          noSfx: false,
          allowLong: false,
        }),
      RenderEstimatedTooLongError,
    );
    const est = estimateProjectRenderSeconds(longTimeline, "final");
    assert.equal(est.estimatedSec > 3600, true);

    // 2. Scene retry (attempt 1 fails on scene 1, attempt 2 succeeds) + 1 bundle across 2 scenes.
    let bundleCalls = 0;
    const validClips = new Set<string>();
    let scene1Attempts = 0;

    const result1 = await renderProject({
      repoRoot,
      rendererDir,
      timelinePath,
      timeline,
      projectId: "proj1",
      outputPath,
      quality: "draft",
      subtitles: false,
      watermark: false,
      noMusic: false,
      noSfx: false,
      cooldownSec: 0,
      rendererCodeHashOverride: "v1",
      prepareBundleFn: async () => {
        bundleCalls += 1;
        return {
          serveUrl: "memory://bundle",
          stagingDir: path.join(repoRoot, "tmp-stage"),
          bundleOutDir: path.join(repoRoot, "tmp-bundle"),
          cleanup: () => {},
        };
      },
      renderSceneWorkerFn: async ({ scene, tempOutputPath }) => {
        if (scene.id === 1 && scene1Attempts === 0) {
          scene1Attempts += 1;
          throw new Error("Transient Chrome crash");
        }
        fs.writeFileSync(tempOutputPath, `CLIP_${scene.id}`);
        validClips.add(path.resolve(tempOutputPath));
      },
      verifyClipFn: (clipPath) => {
        const resolved = path.resolve(clipPath);
        if (validClips.has(resolved) && fs.existsSync(resolved)) {
          return { valid: true, metadata: DUMMY_META };
        }
        const dirName = path.basename(resolved);
        // After renameSync, temp file moved to final <cacheKey>.mp4.
        if (fs.existsSync(resolved) && fs.statSync(resolved).size > 0 && !dirName.startsWith(".")) {
          return { valid: true, metadata: DUMMY_META };
        }
        return { valid: false, reason: "missing" };
      },
      concatClipsFn: async ({ outputPath: out }) => {
        fs.writeFileSync(out, "FINAL_MP4");
        return {
          ...DUMMY_META,
          nbFrames: timeline.total_frames,
          nbReadFrames: timeline.total_frames,
        };
      },
      getFreeDiskBytesFn: () => 50 * 1024 * 1024 * 1024,
    });

    assert.equal(bundleCalls, 1);
    assert.equal(result1.renderedCount, 2);
    assert.equal(result1.cachedHits, 0);
    assert.equal(fs.existsSync(outputPath), true);

    // 3. Failure test: break scene 2 by failing twice -> fails naming Scene 2, keeps scene 1 cached, no final file.
    const outputFailPath = deriveProjectOutputPath(repoRoot, "projfail", "1".repeat(16));
    const abortCtrl = new AbortController();

    // Test cancellation after scene 1 completes and during scene 2.
    await assert.rejects(
      () =>
        renderProject({
          repoRoot,
          rendererDir,
          timelinePath,
          timeline,
          projectId: "projcancel",
          outputPath: outputFailPath,
          quality: "draft",
          subtitles: false,
          watermark: false,
          noMusic: false,
          noSfx: false,
          rendererCodeHashOverride: "v1",
          signal: abortCtrl.signal,
          prepareBundleFn: async () => ({
            serveUrl: "memory://bundle",
            stagingDir: "",
            bundleOutDir: "",
            cleanup: () => {},
          }),
          renderSceneWorkerFn: async ({ scene, tempOutputPath }) => {
            if (scene.id === 1) {
              fs.writeFileSync(tempOutputPath, "CLIP_1_DONE");
              return;
            }
            abortCtrl.abort();
            throw new ChildProcessCancelledError();
          },
          verifyClipFn: (clipPath) =>
            fs.existsSync(clipPath) && fs.statSync(clipPath).size > 0
              ? { valid: true, metadata: DUMMY_META }
              : { valid: false, reason: "missing" },
          concatClipsFn: async () => {
            throw new Error("Should not concatenate cancelled run");
          },
          getFreeDiskBytesFn: () => 50 * 1024 * 1024 * 1024,
        }),
      ChildProcessCancelledError,
    );

    assert.equal(fs.existsSync(outputFailPath), false);
    const cancelCacheFiles = fs.readdirSync(path.join(repoRoot, "storage", "scenes", "projcancel"));
    assert.equal(cancelCacheFiles.length, 1);

    // 4. Retry-exhausted failure keeps existing finished clips and names failing scene.
    await assert.rejects(
      () =>
        renderProject({
          repoRoot,
          rendererDir,
          timelinePath,
          timeline,
          projectId: "projcancel",
          outputPath: outputFailPath,
          quality: "draft",
          subtitles: false,
          watermark: false,
          noMusic: false,
          noSfx: false,
          rendererCodeHashOverride: "v1",
          prepareBundleFn: async () => ({
            serveUrl: "memory://bundle",
            stagingDir: "",
            bundleOutDir: "",
            cleanup: () => {},
          }),
          renderSceneWorkerFn: async ({ scene }) => {
            throw new Error(`Boom on ${scene.id}`);
          },
          verifyClipFn: (clipPath) =>
            fs.existsSync(clipPath) && fs.statSync(clipPath).size > 0
              ? { valid: true, metadata: DUMMY_META }
              : { valid: false, reason: "missing" },
          concatClipsFn: async () => {
            throw new Error("Should not concatenate failed run");
          },
          getFreeDiskBytesFn: () => 50 * 1024 * 1024 * 1024,
        }),
      (err: unknown) =>
        err instanceof SceneRenderError && err.sceneId === 2 && /Scene 2/.test(err.message),
    );
    assert.equal(fs.existsSync(outputFailPath), false);

    // 5. Fixing scene 2 resumes from cached scene 1 and renders only scene 2.
    let resumedAttempts = 0;
    const resumed = await renderProject({
      repoRoot,
      rendererDir,
      timelinePath,
      timeline,
      projectId: "projcancel",
      outputPath: outputFailPath,
      quality: "draft",
      subtitles: false,
      watermark: false,
      noMusic: false,
      noSfx: false,
      cooldownSec: 0,
      rendererCodeHashOverride: "v1",
      prepareBundleFn: async () => ({
        serveUrl: "memory://bundle",
        stagingDir: "",
        bundleOutDir: "",
        cleanup: () => {},
      }),
      renderSceneWorkerFn: async ({ scene, tempOutputPath }) => {
        resumedAttempts += 1;
        assert.equal(scene.id, 2);
        fs.writeFileSync(tempOutputPath, "CLIP_2_FIXED");
      },
      verifyClipFn: (clipPath) =>
        fs.existsSync(clipPath) && fs.statSync(clipPath).size > 0
          ? { valid: true, metadata: DUMMY_META }
          : { valid: false, reason: "missing" },
      concatClipsFn: async ({ outputPath: out }) => {
        fs.writeFileSync(out, "FINAL_RESUMED_MP4");
        return {
          ...DUMMY_META,
          nbFrames: timeline.total_frames,
          nbReadFrames: timeline.total_frames,
        };
      },
      getFreeDiskBytesFn: () => 50 * 1024 * 1024 * 1024,
    });
    assert.equal(resumedAttempts, 1);
    assert.equal(resumed.cachedHits, 1);
    assert.equal(resumed.renderedCount, 1);
    assert.equal(fs.existsSync(outputFailPath), true);
  } finally {
    cleanup();
  }
});

test("60-scene synthetic FFmpeg sync proof maintains exact frames, CFR, A/V duration, and tone onset", async () => {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "storytoon-sync-proof-"));
  try {
    const fps = 30;
    const templateSpecs = [
      { frames: 30, durSec: "1.0", tailSilenceSec: "0.3" },
      { frames: 45, durSec: "1.5", tailSilenceSec: "0.8" },
      { frames: 60, durSec: "2.0", tailSilenceSec: "1.3" },
    ] as const;

    const templatePaths: string[] = [];
    for (const spec of templateSpecs) {
      const tplPath = path.join(tmpDir, `tpl_${spec.frames}.mp4`);
      execFileSync(
        "ffmpeg",
        [
          "-y",
          "-v",
          "error",
          "-f",
          "lavfi",
          "-i",
          `color=c=black:s=64x64:r=${fps}:d=${spec.durSec}`,
          "-f",
          "lavfi",
          "-i",
          "anullsrc=r=48000:cl=stereo:d=0.3",
          "-f",
          "lavfi",
          "-i",
          "sine=f=440:r=48000:d=0.4",
          "-f",
          "lavfi",
          "-i",
          `anullsrc=r=48000:cl=stereo:d=${spec.tailSilenceSec}`,
          "-filter_complex",
          "[2:a]aformat=channel_layouts=stereo[tone];[1:a][tone][3:a]concat=n=3:v=0:a=1[aout]",
          "-map",
          "0:v:0",
          "-map",
          "[aout]",
          "-c:v",
          "libx264",
          "-preset",
          "ultrafast",
          "-pix_fmt",
          "yuv420p",
          "-colorspace",
          "bt709",
          "-color_primaries",
          "bt709",
          "-color_trc",
          "bt709",
          "-color_range",
          "tv",
          "-c:a",
          "aac",
          "-ar",
          "48000",
          "-ac",
          "2",
          "-b:a",
          "128k",
          tplPath,
        ],
        { windowsHide: true },
      );
      templatePaths.push(tplPath);
    }

    const sceneInputs: SceneClipInput[] = [];
    const timelineScenes: TimelineScene[] = [];
    const expectedToneStartSec: number[] = [];
    let cursorFrame = 0;

    for (let i = 0; i < 60; i += 1) {
      const tplIdx = i % templateSpecs.length;
      const spec = templateSpecs[tplIdx]!;
      const clipPath = path.join(tmpDir, `scene_${String(i + 1).padStart(2, "0")}.mp4`);
      fs.copyFileSync(templatePaths[tplIdx]!, clipPath);

      const startFrame = cursorFrame;
      const endFrame = startFrame + spec.frames;
      expectedToneStartSec.push((startFrame + 9) / fps);
      cursorFrame = endFrame;

      sceneInputs.push({
        sceneId: i + 1,
        clipPath,
        durationFrames: spec.frames,
      });
      timelineScenes.push({
        id: i + 1,
        start_frame: startFrame,
        end_frame: endFrame,
        duration_frames: spec.frames,
        background: "backgrounds/bg1.png",
        time_of_day: "day",
        camera: "static",
        music: null,
        sfx: [],
        characters: [],
        lines: [],
      });
    }

    const totalFrames = cursorFrame; // (30 + 45 + 60) * 20 = 2700 frames (90.0s)
    const timeline: TimelineDocument = {
      version: "1.0",
      fps,
      width: 64,
      height: 64,
      total_frames: totalFrames,
      source_hash: "d".repeat(64),
      scenes: timelineScenes,
    };

    const outputPath = path.join(tmpDir, "sync_60_final.mp4");
    const concatTempDir = path.join(tmpDir, "concat_tmp");
    const metadata = await concatSceneClips({
      scenes: sceneInputs,
      timeline,
      expectedWidth: 64,
      expectedHeight: 64,
      outputPath,
      tempDir: concatTempDir,
    });

    assert.equal(metadata.nbReadFrames, totalFrames);
    assert.equal(metadata.rFrameRate, "30/1");
    assert.equal(metadata.avgFrameRate, "30/1");
    const avDiff = Math.abs(metadata.audioDurationSec - metadata.videoDurationSec);
    assert.equal(avDiff <= 1 / fps, true, `A/V diff ${avDiff}s exceeded 1 frame`);

    const pktJson = execFileSync(
      "ffprobe",
      [
        "-v",
        "error",
        "-select_streams",
        "v:0",
        "-show_entries",
        "packet=pts_time",
        "-of",
        "json",
        outputPath,
      ],
      { encoding: "utf-8", windowsHide: true, maxBuffer: 10 * 1024 * 1024 },
    );
    const packets = (JSON.parse(pktJson) as { packets: Array<{ pts_time: string }> }).packets;
    assert.equal(packets.length, totalFrames);
    const ptsValues = packets.map((p) => Number(p.pts_time));
    assert.equal(Math.abs(ptsValues[0]!) <= 0.001, true, `First PTS ${ptsValues[0]} != 0`);
    const expectedStep = 1 / fps;
    for (let i = 1; i < ptsValues.length; i += 1) {
      const delta = ptsValues[i]! - ptsValues[i - 1]!;
      assert.equal(
        Math.abs(delta - expectedStep) <= 0.001,
        true,
        `Non-uniform PTS spacing at frame ${i}: delta=${delta}`,
      );
    }

    const silenceProbe = spawnSync(
      "ffmpeg",
      [
        "-v",
        "info",
        "-i",
        outputPath,
        "-af",
        "silencedetect=noise=-35dB:d=0.25",
        "-f",
        "null",
        "-",
      ],
      { encoding: "utf-8", windowsHide: true },
    );
    assert.equal(silenceProbe.status, 0);
    const silenceEnds = [...silenceProbe.stderr.matchAll(/silence_end:\s*([0-9.]+)/g)].map((m) =>
      Number(m[1]),
    );
    const toneOnsets = silenceEnds.filter((t) => t < metadata.videoDurationSec - 0.1);
    assert.equal(
      toneOnsets.length,
      60,
      `Expected 60 tone onsets from silencedetect, got ${toneOnsets.length} (all=${silenceEnds.length})`,
    );

    const maxDiffAllowed = 1 / fps;
    for (const checkIdx of [0, 29, 59]) {
      const observed = toneOnsets[checkIdx]!;
      const expected = expectedToneStartSec[checkIdx]!;
      const drift = Math.abs(observed - expected);
      assert.equal(
        drift <= maxDiffAllowed,
        true,
        `Scene ${checkIdx + 1} tone start drift ${drift.toFixed(4)}s > ${maxDiffAllowed.toFixed(4)}s ` +
          `(observed=${observed.toFixed(4)}s, expected=${expected.toFixed(4)}s)`,
      );
    }
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});
