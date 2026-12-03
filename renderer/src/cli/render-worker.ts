import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { prepareProjectBundle, renderPreparedScene, renderPreparedStill } from "../lib/render.ts";
import { getTimelineScene, validateTimelineDocument, type RenderQuality } from "../lib/timeline.ts";

interface SceneJob {
  readonly mode: "scene";
  readonly repoRoot: string;
  readonly timelinePath: string;
  readonly sceneId: number;
  readonly outputPath: string;
  readonly quality: RenderQuality;
  readonly subtitles: boolean;
  readonly watermark: boolean;
  readonly noMusic: boolean;
  readonly noSfx: boolean;
  readonly concurrency: number;
  readonly timeoutMs: number;
}

interface StillJob {
  readonly mode: "still";
  readonly repoRoot: string;
  readonly timelinePath: string;
  readonly sceneId: number;
  readonly frame: number;
  readonly outputPath: string;
  readonly quality: RenderQuality;
  readonly subtitles: boolean;
  readonly watermark: boolean;
  readonly timeoutMs: number;
}

interface PreparedSceneJob {
  readonly mode: "prepared-scene";
  readonly serveUrl: string;
  readonly timelinePath: string;
  readonly sceneId: number;
  readonly outputPath: string;
  readonly quality: RenderQuality;
  readonly subtitles: boolean;
  readonly watermark: boolean;
  readonly noMusic: boolean;
  readonly noSfx: boolean;
  readonly concurrency: number;
  readonly timeoutMs: number;
}

type WorkerJob = SceneJob | StillJob | PreparedSceneJob;

async function main(): Promise<void> {
  const jobFileIdx = process.argv.indexOf("--job-file");
  if (jobFileIdx === -1 || !process.argv[jobFileIdx + 1]) {
    throw new Error("Missing --job-file <path> argument.");
  }
  const jobFile = process.argv[jobFileIdx + 1]!;
  const job = JSON.parse(fs.readFileSync(jobFile, "utf-8")) as WorkerJob;

  const rawTimeline: unknown = JSON.parse(fs.readFileSync(job.timelinePath, "utf-8"));
  const timeline = validateTimelineDocument(rawTimeline);
  const scene = getTimelineScene(timeline, job.sceneId);

  if (job.mode === "prepared-scene") {
    const renderStartedAt = Date.now();
    const info = await renderPreparedScene({
      serveUrl: job.serveUrl,
      timeline,
      sceneId: job.sceneId,
      outputPath: job.outputPath,
      quality: job.quality,
      subtitles: job.subtitles,
      watermark: job.watermark,
      noMusic: job.noMusic,
      noSfx: job.noSfx,
      concurrency: job.concurrency,
      timeoutInMilliseconds: job.timeoutMs,
    });
    const renderSec = Number(((Date.now() - renderStartedAt) / 1000).toFixed(2));
    process.stdout.write(JSON.stringify({ ...info, bundleSec: 0, renderSec }) + "\n");
    return;
  }

  const rendererDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..", "..");
  const entryPoint = path.join(rendererDir, "src", "index.ts");

  const bundleStartedAt = Date.now();
  const bundleHandle = await prepareProjectBundle({
    repoRoot: job.repoRoot,
    entryPoint,
    scenes: [scene],
  });
  const bundleSec = Number(((Date.now() - bundleStartedAt) / 1000).toFixed(2));

  try {
    const renderStartedAt = Date.now();
    if (job.mode === "scene") {
      const info = await renderPreparedScene({
        serveUrl: bundleHandle.serveUrl,
        timeline,
        sceneId: job.sceneId,
        outputPath: job.outputPath,
        quality: job.quality,
        subtitles: job.subtitles,
        watermark: job.watermark,
        noMusic: job.noMusic,
        noSfx: job.noSfx,
        concurrency: job.concurrency,
        timeoutInMilliseconds: job.timeoutMs,
      });
      const renderSec = Number(((Date.now() - renderStartedAt) / 1000).toFixed(2));
      process.stdout.write(JSON.stringify({ ...info, bundleSec, renderSec }) + "\n");
    } else {
      const info = await renderPreparedStill({
        serveUrl: bundleHandle.serveUrl,
        timeline,
        sceneId: job.sceneId,
        frame: job.frame,
        outputPath: job.outputPath,
        quality: job.quality,
        subtitles: job.subtitles,
        watermark: job.watermark,
        timeoutInMilliseconds: job.timeoutMs,
      });
      const renderSec = Number(((Date.now() - renderStartedAt) / 1000).toFixed(2));
      process.stdout.write(JSON.stringify({ ...info, bundleSec, renderSec }) + "\n");
    }
  } finally {
    bundleHandle.cleanup();
  }
}

main().catch((err: unknown) => {
  const msg = err instanceof Error ? err.message : String(err);
  process.stderr.write(`${msg}\n`);
  process.exit(1);
});
