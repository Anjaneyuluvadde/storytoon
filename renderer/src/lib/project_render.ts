import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { ANIMATION_CONFIG, RENDER_SAFETY_LIMITS } from "../config/animation.ts";
import {
  computeOptionsHash,
  computeRendererCodeHash,
  computeSceneCacheKey,
  pruneSceneCache,
  verifyCachedSceneClip,
  type ClipMetadata,
  type SceneRenderOptions,
} from "./cache.ts";
import {
  applyOutputRetention,
  assertSufficientDiskSpace,
  concatSceneClips,
  estimateRequiredDiskBytes,
  type SceneClipInput,
} from "./concat.ts";
import {
  resolveMaxRenderWorkers,
  resolveMinFreeDiskBytes,
  resolveOutputRetentionCount,
  resolveRenderConcurrency,
  resolveRenderCooldownSec,
  resolveSceneCacheMaxBytes,
} from "./paths.ts";
import { ChildProcessCancelledError, runChildWithTimeout } from "./process.ts";
import { prepareProjectBundle, type PreparedBundle } from "./render.ts";
import type { TimelineDocument, TimelineScene } from "./timeline.ts";

export class RenderEstimatedTooLongError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "RenderEstimatedTooLongError";
  }
}

export class SceneRenderError extends Error {
  readonly sceneId: number;

  constructor(sceneId: number, detail: string) {
    super(`Scene ${sceneId} failed after retry: ${detail}`);
    this.name = "SceneRenderError";
    this.sceneId = sceneId;
  }
}

export interface ProjectRenderProgress {
  readonly phase:
    "cache_check" | "bundling" | "rendering" | "concatenating" | "done" | "cancelled" | "failed";
  readonly scenesDone: number;
  readonly scenesTotal: number;
  readonly currentScene: number | null;
  readonly elapsedSec: number;
  readonly cachedHits: number;
  readonly renderedCount: number;
}

export interface SceneWorkerRunParams {
  readonly rendererDir: string;
  readonly serveUrl: string;
  readonly timelinePath: string;
  readonly scene: TimelineScene;
  readonly tempOutputPath: string;
  readonly options: SceneRenderOptions;
  readonly concurrency: number;
  readonly timeoutMs: number;
  readonly signal?: AbortSignal;
}

export interface RenderProjectOptions {
  readonly repoRoot: string;
  readonly rendererDir: string;
  readonly timelinePath: string;
  readonly timeline: TimelineDocument;
  readonly projectId: string;
  readonly outputPath: string;
  readonly quality: SceneRenderOptions["quality"];
  readonly subtitles: boolean;
  readonly watermark: boolean;
  readonly noMusic: boolean;
  readonly noSfx: boolean;
  readonly concurrency?: number;
  readonly maxWorkers?: number;
  readonly cooldownSec?: number;
  readonly allowLong?: boolean;
  readonly sceneCacheMaxBytes?: number;
  readonly minFreeDiskBytes?: number;
  readonly outputRetentionCount?: number;
  readonly timeoutMs?: number;
  readonly signal?: AbortSignal;
  readonly onProgress?: (progress: ProjectRenderProgress) => void;
  readonly onLog?: (line: string) => void;
  // Injectable dependencies for offline unit testing without spawning Remotion/Chrome.
  readonly rendererCodeHashOverride?: string;
  readonly prepareBundleFn?: (opts: {
    repoRoot: string;
    entryPoint: string;
    scenes: readonly TimelineScene[];
  }) => Promise<PreparedBundle>;
  readonly renderSceneWorkerFn?: (params: SceneWorkerRunParams) => Promise<void>;
  readonly verifyClipFn?: typeof verifyCachedSceneClip;
  readonly concatClipsFn?: typeof concatSceneClips;
  readonly getFreeDiskBytesFn?: (dir: string) => number;
}

export interface RenderProjectResult {
  readonly outputPath: string;
  readonly optionsHash: string;
  readonly scenesTotal: number;
  readonly cachedHits: number;
  readonly renderedCount: number;
  readonly totalFrames: number;
  readonly elapsedSec: number;
  readonly bundleSec: number;
  readonly concatSec: number;
  readonly estimatedSec: number;
  readonly metadata: ClipMetadata;
}

export function resolveTargetDimensions(
  timeline: TimelineDocument,
  quality: SceneRenderOptions["quality"],
): { readonly width: number; readonly height: number } {
  if (quality === "draft") {
    return {
      width: RENDER_SAFETY_LIMITS.draftWidth,
      height: RENDER_SAFETY_LIMITS.draftHeight,
    };
  }
  return { width: timeline.width, height: timeline.height };
}

export function estimateProjectRenderSeconds(
  timeline: TimelineDocument,
  quality: SceneRenderOptions["quality"],
  framesToRender: number = timeline.total_frames,
  includeBundle: boolean = true,
): { readonly estimatedSec: number; readonly secPerFrame: number } {
  const dims = resolveTargetDimensions(timeline, quality);
  const secPerFrame =
    quality === "final"
      ? RENDER_SAFETY_LIMITS.measuredFinalSecPerFrame * ((dims.width * dims.height) / (1920 * 1080))
      : RENDER_SAFETY_LIMITS.measuredDraftSecPerFrame *
        ((dims.width * dims.height) /
          (RENDER_SAFETY_LIMITS.draftWidth * RENDER_SAFETY_LIMITS.draftHeight));

  const bundleSec =
    includeBundle && framesToRender > 0 ? RENDER_SAFETY_LIMITS.measuredBundleSec : 0;
  return {
    estimatedSec: Number((bundleSec + framesToRender * secPerFrame).toFixed(2)),
    secPerFrame: Number(secPerFrame.toFixed(4)),
  };
}

function sleepWithAbort(ms: number, signal?: AbortSignal): Promise<void> {
  if (ms <= 0) {
    return Promise.resolve();
  }
  if (signal?.aborted) {
    return Promise.reject(new ChildProcessCancelledError());
  }
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      if (signal) {
        signal.removeEventListener("abort", onAbort);
      }
      resolve();
    }, ms);
    const onAbort = () => {
      clearTimeout(timer);
      reject(new ChildProcessCancelledError());
    };
    if (signal) {
      signal.addEventListener("abort", onAbort, { once: true });
    }
  });
}

async function defaultRenderSceneWorker(params: SceneWorkerRunParams): Promise<void> {
  const jobDir = fs.mkdtempSync(path.join(os.tmpdir(), "storytoon-scene-job-"));
  const jobFile = path.join(jobDir, "job.json");
  try {
    fs.writeFileSync(
      jobFile,
      JSON.stringify({
        mode: "prepared-scene",
        serveUrl: params.serveUrl,
        timelinePath: params.timelinePath,
        sceneId: params.scene.id,
        outputPath: params.tempOutputPath,
        quality: params.options.quality,
        subtitles: params.options.subtitles,
        watermark: params.options.watermark,
        noMusic: params.options.noMusic,
        noSfx: params.options.noSfx,
        concurrency: params.concurrency,
        timeoutMs: params.timeoutMs,
      }),
      "utf-8",
    );

    const workerScript = path.join(params.rendererDir, "src", "cli", "render-worker.ts");
    await runChildWithTimeout(
      process.execPath,
      ["--experimental-strip-types", workerScript, "--job-file", jobFile],
      {
        cwd: params.rendererDir,
        timeoutMs: params.timeoutMs,
        signal: params.signal,
      },
    );
  } finally {
    fs.rmSync(jobDir, { recursive: true, force: true });
  }
}

export async function renderProject(options: RenderProjectOptions): Promise<RenderProjectResult> {
  const startedAt = Date.now();
  const elapsedNow = (): number => Number(((Date.now() - startedAt) / 1000).toFixed(2));
  const log = (msg: string): void => {
    options.onLog?.(msg);
  };

  if (options.signal?.aborted) {
    throw new ChildProcessCancelledError();
  }

  const effectiveConcurrency =
    options.quality === "final" ? 1 : resolveRenderConcurrency(options.concurrency);
  const effectiveWorkers =
    options.quality === "final" ? 1 : resolveMaxRenderWorkers(options.maxWorkers);
  const cooldownSec = resolveRenderCooldownSec(options.cooldownSec);
  const sceneCacheMaxBytes = options.sceneCacheMaxBytes ?? resolveSceneCacheMaxBytes();
  const minFreeDiskBytes = options.minFreeDiskBytes ?? resolveMinFreeDiskBytes();
  const outputRetentionCount = options.outputRetentionCount ?? resolveOutputRetentionCount();

  const sceneOptions: SceneRenderOptions = {
    quality: options.quality,
    subtitles: options.subtitles,
    watermark: options.watermark,
    noMusic: options.noMusic,
    noSfx: options.noSfx,
  };
  const optionsHash = computeOptionsHash(sceneOptions);
  const targetDims = resolveTargetDimensions(options.timeline, options.quality);

  const fullEstimate = estimateProjectRenderSeconds(
    options.timeline,
    options.quality,
    options.timeline.total_frames,
    true,
  );
  if (
    options.quality === "final" &&
    fullEstimate.estimatedSec > RENDER_SAFETY_LIMITS.maxFinalEstimateWithoutAllowLongSec &&
    !options.allowLong
  ) {
    const mins = (fullEstimate.estimatedSec / 60).toFixed(1);
    throw new RenderEstimatedTooLongError(
      `Estimated final render duration (${mins} min at ${fullEstimate.secPerFrame} s/frame) ` +
        `exceeds 60 minutes. Re-run with --allow-long to override.`,
    );
  }

  const verifyClip = options.verifyClipFn ?? verifyCachedSceneClip;
  const rendererCodeHash =
    options.rendererCodeHashOverride ?? computeRendererCodeHash(options.rendererDir);
  const assetHashMemo = new Map<string, string>();

  const scenesRootDir = path.join(options.repoRoot, "storage", "scenes");
  const projectCacheDir = path.join(scenesRootDir, options.projectId);
  fs.mkdirSync(projectCacheDir, { recursive: true });

  const sceneEntries = options.timeline.scenes.map((scene) => {
    const cacheKey = computeSceneCacheKey({
      repoRoot: options.repoRoot,
      timeline: options.timeline,
      scene,
      options: sceneOptions,
      rendererCodeHash,
      assetHashMemo,
    });
    const clipPath = path.join(projectCacheDir, `${cacheKey}.mp4`);
    const verification = verifyClip(clipPath, {
      width: targetDims.width,
      height: targetDims.height,
      fps: options.timeline.fps,
      frames: scene.duration_frames,
    });
    return {
      scene,
      cacheKey,
      clipPath,
      isCached: verification.valid,
      cacheMissReason: verification.reason,
    };
  });

  const cachedHits = sceneEntries.filter((entry) => entry.isCached).length;
  const uncachedEntries = sceneEntries.filter((entry) => !entry.isCached);
  const uncachedFrames = uncachedEntries.reduce((sum, item) => sum + item.scene.duration_frames, 0);

  const runEstimate = estimateProjectRenderSeconds(
    options.timeline,
    options.quality,
    uncachedFrames,
    uncachedEntries.length > 0,
  );
  if (options.quality === "final") {
    log(
      `FINAL_ESTIMATE frames=${uncachedFrames}/${options.timeline.total_frames} ` +
        `sec_per_frame=${runEstimate.secPerFrame} estimated_sec=${runEstimate.estimatedSec} ` +
        `concurrency=${effectiveConcurrency} workers=${effectiveWorkers}`,
    );
  }

  for (const entry of sceneEntries) {
    if (entry.isCached) {
      log(`CACHE_HIT scene=${entry.scene.id} key=${entry.cacheKey.slice(0, 12)}`);
    } else {
      log(
        `CACHE_MISS scene=${entry.scene.id} key=${entry.cacheKey.slice(0, 12)} ` +
          `reason=${entry.cacheMissReason ?? "missing"}`,
      );
    }
  }

  const requiredDiskBytes = estimateRequiredDiskBytes(
    options.timeline.total_frames,
    options.timeline.fps,
    options.quality,
  );
  assertSufficientDiskSpace(
    path.dirname(options.outputPath),
    requiredDiskBytes,
    minFreeDiskBytes,
    options.getFreeDiskBytesFn,
  );

  const scenesTotal = options.timeline.scenes.length;
  let scenesDone = cachedHits;
  let renderedCount = 0;

  const emitProgress = (
    phase: ProjectRenderProgress["phase"],
    currentScene: number | null,
  ): void => {
    options.onProgress?.({
      phase,
      scenesDone,
      scenesTotal,
      currentScene,
      elapsedSec: elapsedNow(),
      cachedHits,
      renderedCount,
    });
  };

  emitProgress("cache_check", null);

  let bundleSec = 0;
  let bundleHandle: PreparedBundle | null = null;
  const concatTempDir = fs.mkdtempSync(path.join(os.tmpdir(), "storytoon-concat-"));

  try {
    if (uncachedEntries.length > 0) {
      emitProgress("bundling", null);
      const bundleStartedAt = Date.now();
      const entryPoint = path.join(options.rendererDir, "src", "index.ts");
      const prepareFn = options.prepareBundleFn ?? prepareProjectBundle;
      bundleHandle = await prepareFn({
        repoRoot: options.repoRoot,
        entryPoint,
        scenes: options.timeline.scenes,
      });
      bundleSec = Number(((Date.now() - bundleStartedAt) / 1000).toFixed(2));
      log(`BUNDLE_READY scenes=${uncachedEntries.length} bundle_sec=${bundleSec}`);

      let nextIndex = 0;
      const workerCount = Math.min(effectiveWorkers, uncachedEntries.length);
      const workerFn = options.renderSceneWorkerFn ?? defaultRenderSceneWorker;

      const renderSingleWithRetry = async (
        entry: (typeof uncachedEntries)[number],
      ): Promise<void> => {
        const tempClipPath = path.join(
          projectCacheDir,
          `.${entry.cacheKey}.${process.pid}.${Date.now()}.tmp.mp4`,
        );
        const estimatedSceneSec = Math.ceil(
          entry.scene.duration_frames *
            (options.quality === "final"
              ? RENDER_SAFETY_LIMITS.measuredFinalSecPerFrame * 2
              : RENDER_SAFETY_LIMITS.measuredDraftSecPerFrame * 2),
        );
        const sceneTimeoutMs =
          options.timeoutMs ??
          Math.max(RENDER_SAFETY_LIMITS.defaultTimeoutMs, estimatedSceneSec * 1000);

        let lastError: unknown = null;
        for (let attempt = 1; attempt <= 2; attempt += 1) {
          if (options.signal?.aborted) {
            throw new ChildProcessCancelledError();
          }
          emitProgress("rendering", entry.scene.id);
          log(
            `RENDER_SCENE_START scene=${entry.scene.id} attempt=${attempt}/2 ` +
              `frames=${entry.scene.duration_frames} quality=${options.quality}`,
          );
          try {
            await workerFn({
              rendererDir: options.rendererDir,
              serveUrl: bundleHandle!.serveUrl,
              timelinePath: options.timelinePath,
              scene: entry.scene,
              tempOutputPath: tempClipPath,
              options: sceneOptions,
              concurrency: effectiveConcurrency,
              timeoutMs: sceneTimeoutMs,
              signal: options.signal,
            });
            const check = verifyClip(tempClipPath, {
              width: targetDims.width,
              height: targetDims.height,
              fps: options.timeline.fps,
              frames: entry.scene.duration_frames,
            });
            if (!check.valid) {
              throw new Error(`Rendered clip verification failed (${check.reason ?? "unknown"}).`);
            }
            fs.renameSync(tempClipPath, entry.clipPath);
            scenesDone += 1;
            renderedCount += 1;
            log(`RENDER_SCENE_OK scene=${entry.scene.id} elapsed_sec=${elapsedNow()}`);
            emitProgress("rendering", entry.scene.id);
            return;
          } catch (err) {
            if (fs.existsSync(tempClipPath)) {
              fs.rmSync(tempClipPath, { force: true });
            }
            if (err instanceof ChildProcessCancelledError || options.signal?.aborted) {
              throw new ChildProcessCancelledError();
            }
            lastError = err;
            log(
              `RENDER_SCENE_RETRY scene=${entry.scene.id} attempt=${attempt}/2 error=${
                err instanceof Error ? err.message : String(err)
              }`,
            );
          }
        }
        const reason = lastError instanceof Error ? lastError.message : String(lastError);
        throw new SceneRenderError(entry.scene.id, reason);
      };

      const runWorker = async (): Promise<void> => {
        while (true) {
          if (options.signal?.aborted) {
            throw new ChildProcessCancelledError();
          }
          const idx = nextIndex;
          nextIndex += 1;
          if (idx >= uncachedEntries.length) {
            return;
          }
          const entry = uncachedEntries[idx]!;
          await renderSingleWithRetry(entry);
          if (cooldownSec > 0 && idx < uncachedEntries.length - 1) {
            log(`COOLDOWN sec=${cooldownSec}`);
            await sleepWithAbort(cooldownSec * 1000, options.signal);
          }
        }
      };

      await Promise.all(Array.from({ length: workerCount }, () => runWorker()));
    }

    if (options.signal?.aborted) {
      throw new ChildProcessCancelledError();
    }

    emitProgress("concatenating", null);
    const concatStartedAt = Date.now();
    const sceneInputs: SceneClipInput[] = sceneEntries.map((entry) => ({
      sceneId: entry.scene.id,
      clipPath: entry.clipPath,
      durationFrames: entry.scene.duration_frames,
    }));

    const concatFn = options.concatClipsFn ?? concatSceneClips;
    const metadata = await concatFn({
      scenes: sceneInputs,
      timeline: options.timeline,
      expectedWidth: targetDims.width,
      expectedHeight: targetDims.height,
      outputPath: options.outputPath,
      tempDir: concatTempDir,
      timeoutMs: Math.max(
        RENDER_SAFETY_LIMITS.defaultTimeoutMs,
        options.timeline.total_frames * 150,
      ),
      signal: options.signal,
    });
    const concatSec = Number(((Date.now() - concatStartedAt) / 1000).toFixed(2));

    const preserveCache = new Set(sceneEntries.map((entry) => entry.clipPath));
    const pruned = pruneSceneCache(scenesRootDir, sceneCacheMaxBytes, preserveCache);
    if (pruned.removedFiles.length > 0) {
      log(
        `CACHE_PRUNE removed=${pruned.removedFiles.length} remaining_bytes=${pruned.remainingBytes}`,
      );
    }

    const retained = applyOutputRetention(
      path.dirname(options.outputPath),
      options.projectId,
      outputRetentionCount,
      options.outputPath,
    );
    if (retained.length > 0) {
      log(`OUTPUT_RETENTION removed=${retained.length}`);
    }

    emitProgress("done", null);
    return {
      outputPath: options.outputPath,
      optionsHash,
      scenesTotal,
      cachedHits,
      renderedCount,
      totalFrames: options.timeline.total_frames,
      elapsedSec: elapsedNow(),
      bundleSec,
      concatSec,
      estimatedSec: runEstimate.estimatedSec,
      metadata,
    };
  } catch (err) {
    if (err instanceof ChildProcessCancelledError || options.signal?.aborted) {
      emitProgress("cancelled", null);
    } else {
      emitProgress("failed", null);
    }
    throw err;
  } finally {
    bundleHandle?.cleanup();
    fs.rmSync(concatTempDir, { recursive: true, force: true });
    // Keep unused watermark text constant referenced safely for lint cleanliness.
    void ANIMATION_CONFIG.watermark.defaultText;
  }
}
