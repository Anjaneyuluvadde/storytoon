import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { RENDER_SAFETY_LIMITS } from "../config/animation.ts";
import {
  resolveOutputTargetPath,
  resolveRenderConcurrency,
  resolveTimelineInputPath,
} from "../lib/paths.ts";
import { runChildWithTimeout } from "../lib/process.ts";
import { getTimelineScene, validateTimelineDocument, type RenderQuality } from "../lib/timeline.ts";

interface ParsedArgs {
  timeline: string;
  scene: number;
  out: string;
  quality: RenderQuality;
  subtitles: boolean;
  watermark: boolean;
  noMusic: boolean;
  noSfx: boolean;
  concurrency?: string;
  timeoutMs: number;
}

function parseArgs(argv: readonly string[]): ParsedArgs {
  let timeline = "";
  let sceneRaw = "";
  let out = "";
  let quality: RenderQuality = RENDER_SAFETY_LIMITS.defaultQuality;
  let subtitles = false;
  let watermark = false;
  let noMusic = false;
  let noSfx = false;
  let concurrency: string | undefined;
  let timeoutMs: number = RENDER_SAFETY_LIMITS.defaultTimeoutMs;

  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i]!;
    if (arg === "--timeline" && argv[i + 1]) {
      timeline = argv[++i]!;
    } else if (arg === "--scene" && argv[i + 1]) {
      sceneRaw = argv[++i]!;
    } else if (arg === "--out" && argv[i + 1]) {
      out = argv[++i]!;
    } else if (arg === "--quality" && argv[i + 1]) {
      const val = argv[++i]!;
      if (val !== "draft" && val !== "final") {
        throw new Error(`Invalid --quality '${val}'; expected draft or final.`);
      }
      quality = val;
    } else if (arg === "--subtitles") {
      subtitles = true;
    } else if (arg === "--watermark") {
      watermark = true;
    } else if (arg === "--no-music") {
      noMusic = true;
    } else if (arg === "--no-sfx") {
      noSfx = true;
    } else if (arg === "--concurrency" && argv[i + 1]) {
      concurrency = argv[++i]!;
    } else if (arg === "--timeout-ms" && argv[i + 1]) {
      const parsed = Number(argv[++i]!);
      if (!Number.isInteger(parsed) || parsed < 1000) {
        throw new Error("--timeout-ms must be an integer >= 1000.");
      }
      timeoutMs = parsed;
    } else {
      throw new Error(`Unknown or incomplete argument: '${arg}'.`);
    }
  }

  const scene = Number(sceneRaw);
  if (!timeline || !out || !Number.isInteger(scene) || scene < 1) {
    throw new Error(
      "Usage: render:scene -- --timeline <file.json> --scene <id> --out <file.mp4> [--quality draft|final] [--subtitles] [--watermark] [--no-music] [--no-sfx] [--concurrency N]",
    );
  }

  return {
    timeline,
    scene,
    out,
    quality,
    subtitles,
    watermark,
    noMusic,
    noSfx,
    concurrency,
    timeoutMs,
  };
}

async function main(): Promise<void> {
  const startedAt = Date.now();
  const rendererDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..", "..");
  const repoRoot = path.resolve(rendererDir, "..");

  const args = parseArgs(process.argv.slice(2));
  const timelinePath = resolveTimelineInputPath(repoRoot, args.timeline);
  const outputPath = resolveOutputTargetPath(repoRoot, args.out, ".mp4");
  const concurrency = resolveRenderConcurrency(args.concurrency);

  const parsedTimeline = validateTimelineDocument(
    JSON.parse(fs.readFileSync(timelinePath, "utf-8")) as unknown,
  );
  getTimelineScene(parsedTimeline, args.scene);

  const jobDir = fs.mkdtempSync(path.join(os.tmpdir(), "storytoon-job-"));
  const jobFile = path.join(jobDir, "job.json");
  try {
    fs.writeFileSync(
      jobFile,
      JSON.stringify({
        mode: "scene",
        repoRoot,
        timelinePath,
        sceneId: args.scene,
        outputPath,
        quality: args.quality,
        subtitles: args.subtitles,
        watermark: args.watermark,
        noMusic: args.noMusic,
        noSfx: args.noSfx,
        concurrency,
        timeoutMs: args.timeoutMs,
      }),
      "utf-8",
    );

    const workerScript = path.join(rendererDir, "src", "cli", "render-worker.ts");
    const result = await runChildWithTimeout(
      process.execPath,
      ["--experimental-strip-types", workerScript, "--job-file", jobFile],
      {
        cwd: rendererDir,
        timeoutMs: args.timeoutMs,
      },
    );

    const infoLine = result.stdout.trim().split(/\r?\n/).pop() ?? "{}";
    const info = JSON.parse(infoLine) as {
      durationInFrames?: number;
      width?: number;
      height?: number;
      fps?: number;
      bundleSec?: number;
      renderSec?: number;
    };
    const elapsedSec = ((Date.now() - startedAt) / 1000).toFixed(2);
    const relOut = path.relative(repoRoot, outputPath).split(path.sep).join("/");
    console.log(
      `RENDER_OK scene=${args.scene} quality=${args.quality} concurrency=${concurrency} ` +
        `size=${info.width ?? 0}x${info.height ?? 0} fps=${info.fps ?? parsedTimeline.fps} ` +
        `frames=${info.durationInFrames ?? 0} out=${relOut} elapsed_sec=${elapsedSec} ` +
        `bundle_sec=${info.bundleSec ?? 0} render_sec=${info.renderSec ?? 0}`,
    );
  } finally {
    fs.rmSync(jobDir, { recursive: true, force: true });
  }
}

main().catch((err: unknown) => {
  const msg = err instanceof Error ? err.message : String(err);
  console.error(`RENDER_ERROR: ${msg}`);
  process.exit(1);
});
