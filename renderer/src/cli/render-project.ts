import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { computeOptionsHash, type SceneRenderOptions } from "../lib/cache.ts";
import {
  deriveProjectOutputPath,
  normalizeSafeProjectId,
  resolveMaxRenderWorkers,
  resolveOutputTargetPath,
  resolveRenderConcurrency,
  resolveRenderCooldownSec,
  resolveTimelineInputPath,
} from "../lib/paths.ts";
import { renderProject, type ProjectRenderProgress } from "../lib/project_render.ts";
import { validateTimelineDocument, type RenderQuality } from "../lib/timeline.ts";

interface CliArgs {
  timeline: string;
  out: string | null;
  projectId: string | null;
  quality: RenderQuality;
  subtitles: boolean;
  watermark: boolean;
  noMusic: boolean;
  noSfx: boolean;
  concurrency: number | undefined;
  workers: number | undefined;
  cooldownSec: number | undefined;
  allowLong: boolean;
  progressJsonl: boolean;
  timeoutMs: number | undefined;
}

function parseArgs(argv: readonly string[]): CliArgs {
  let timeline = "";
  let out: string | null = null;
  let projectId: string | null = null;
  let quality: RenderQuality = "draft";
  let subtitles = false;
  let watermark = false;
  let noMusic = false;
  let noSfx = false;
  let concurrency: number | undefined;
  let workers: number | undefined;
  let cooldownSec: number | undefined;
  let allowLong = false;
  let progressJsonl = false;
  let timeoutMs: number | undefined;

  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i]!;
    if (arg === "--timeline") {
      timeline = argv[++i] ?? "";
    } else if (arg === "--out") {
      out = argv[++i] ?? "";
    } else if (arg === "--project-id") {
      projectId = argv[++i] ?? "";
    } else if (arg === "--quality") {
      const val = argv[++i] ?? "";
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
    } else if (arg === "--concurrency") {
      concurrency = Number(argv[++i]);
    } else if (arg === "--workers") {
      workers = Number(argv[++i]);
    } else if (arg === "--cooldown-sec") {
      cooldownSec = Number(argv[++i]);
    } else if (arg === "--allow-long") {
      allowLong = true;
    } else if (arg === "--progress-jsonl") {
      progressJsonl = true;
    } else if (arg === "--timeout-ms") {
      timeoutMs = Number(argv[++i]);
      if (!Number.isInteger(timeoutMs) || timeoutMs < 1000) {
        throw new Error(`Invalid --timeout-ms '${String(timeoutMs)}'.`);
      }
    } else {
      throw new Error(`Unknown CLI argument: '${arg}'.`);
    }
  }

  if (!timeline) {
    throw new Error(
      "Usage: npm run render:project -- --timeline <file> [--out <file.mp4>] " +
        "[--project-id <id>] [--quality draft|final] [--subtitles] [--watermark] " +
        "[--no-music] [--allow-long]",
    );
  }

  return {
    timeline,
    out,
    projectId,
    quality,
    subtitles,
    watermark,
    noMusic,
    noSfx,
    concurrency,
    workers,
    cooldownSec,
    allowLong,
    progressJsonl,
    timeoutMs,
  };
}

async function main(): Promise<void> {
  const rendererDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..", "..");
  const repoRoot = path.resolve(rendererDir, "..");

  const args = parseArgs(process.argv.slice(2));
  const timelinePath = resolveTimelineInputPath(repoRoot, args.timeline);
  const rawStem = path.basename(timelinePath, ".json");
  const projectId = normalizeSafeProjectId(args.projectId ?? rawStem);

  const sceneOptions: SceneRenderOptions = {
    quality: args.quality,
    subtitles: args.subtitles,
    watermark: args.watermark,
    noMusic: args.noMusic,
    noSfx: args.noSfx,
  };
  const optionsHash = computeOptionsHash(sceneOptions);

  const outputPath = args.out
    ? resolveOutputTargetPath(repoRoot, args.out, ".mp4")
    : deriveProjectOutputPath(repoRoot, projectId, optionsHash.slice(0, 16));

  const concurrency = resolveRenderConcurrency(args.concurrency);
  const maxWorkers = resolveMaxRenderWorkers(args.workers);
  const cooldownSec = resolveRenderCooldownSec(args.cooldownSec);

  const parsedTimeline = validateTimelineDocument(
    JSON.parse(fs.readFileSync(timelinePath, "utf-8")) as unknown,
  );

  const abortController = new AbortController();
  const handleAbortSignal = () => {
    abortController.abort();
  };
  process.on("SIGINT", handleAbortSignal);
  process.on("SIGTERM", handleAbortSignal);

  try {
    const result = await renderProject({
      repoRoot,
      rendererDir,
      timelinePath,
      timeline: parsedTimeline,
      projectId,
      outputPath,
      quality: args.quality,
      subtitles: args.subtitles,
      watermark: args.watermark,
      noMusic: args.noMusic,
      noSfx: args.noSfx,
      concurrency,
      maxWorkers,
      cooldownSec,
      allowLong: args.allowLong,
      timeoutMs: args.timeoutMs,
      signal: abortController.signal,
      onProgress: (progress: ProjectRenderProgress) => {
        if (args.progressJsonl) {
          process.stdout.write(JSON.stringify({ type: "progress", ...progress }) + "\n");
        }
      },
      onLog: (line: string) => {
        console.log(line);
      },
    });

    const relOut = path.relative(repoRoot, result.outputPath).split(path.sep).join("/");
    const audioBitrateKbps =
      result.metadata.audioBitRate !== null ? Math.round(result.metadata.audioBitRate / 1000) : 0;
    console.log(
      `PROJECT_RENDER_OK project=${projectId} quality=${args.quality} ` +
        `size=${result.metadata.width}x${result.metadata.height} fps=${parsedTimeline.fps} ` +
        `frames=${result.totalFrames} scenes=${result.scenesTotal} ` +
        `cached=${result.cachedHits} rendered=${result.renderedCount} ` +
        `audio_kbps=${audioBitrateKbps} out=${relOut} ` +
        `elapsed_sec=${result.elapsedSec} bundle_sec=${result.bundleSec} concat_sec=${result.concatSec}`,
    );
  } finally {
    process.off("SIGINT", handleAbortSignal);
    process.off("SIGTERM", handleAbortSignal);
  }
}

main().catch((err: unknown) => {
  const msg = err instanceof Error ? err.message : String(err);
  console.error(`PROJECT_RENDER_ERROR: ${msg}`);
  process.exit(1);
});
