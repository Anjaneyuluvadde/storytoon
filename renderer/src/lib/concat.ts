import fs from "node:fs";
import path from "node:path";
import { probeClipMetadata, type ClipMetadata } from "./cache.ts";
import { runChildWithTimeout } from "./process.ts";
import type { RenderQuality, TimelineDocument } from "./timeline.ts";

export class DiskSpaceError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "DiskSpaceError";
  }
}

export interface SceneClipInput {
  readonly sceneId: number;
  readonly clipPath: string;
  readonly durationFrames: number;
}

export function estimateRequiredDiskBytes(
  totalFrames: number,
  fps: number,
  quality: RenderQuality,
): number {
  const durationSec = Math.max(1, totalFrames / fps);
  // Draft uses ~0.2 MB/s, final 1080p uses ~1.0 MB/s; account for temp + final file (~2.5x).
  const bytesPerSec = quality === "final" ? 1_200_000 : 350_000;
  return Math.max(32 * 1024 * 1024, Math.ceil(durationSec * bytesPerSec * 2.5));
}

export function assertSufficientDiskSpace(
  targetDir: string,
  requiredBytes: number,
  minFreeMarginBytes: number,
  getFreeBytes?: (dir: string) => number,
): number {
  fs.mkdirSync(targetDir, { recursive: true });
  const freeBytes =
    getFreeBytes !== undefined
      ? getFreeBytes(targetDir)
      : (() => {
          const stat = fs.statfsSync(targetDir);
          return Number(stat.bavail) * Number(stat.bsize);
        })();
  const minimumNeeded = requiredBytes + minFreeMarginBytes;
  if (freeBytes < minimumNeeded) {
    const freeMb = (freeBytes / (1024 * 1024)).toFixed(1);
    const needMb = (minimumNeeded / (1024 * 1024)).toFixed(1);
    const estMb = (requiredBytes / (1024 * 1024)).toFixed(1);
    const marginMb = (minFreeMarginBytes / (1024 * 1024)).toFixed(1);
    throw new DiskSpaceError(
      `Insufficient free disk space in '${targetDir}': ${freeMb} MB free, ` +
        `need at least ${needMb} MB (${estMb} MB estimated + ${marginMb} MB safety margin).`,
    );
  }
  return freeBytes;
}

export function escapeFfconcatPath(filePath: string): string {
  const forward = path.resolve(filePath).replace(/\\/g, "/");
  return `'${forward.replace(/'/g, "'\\''")}'`;
}

export function exactSamplesForFrames(durationFrames: number, fps: number): number {
  return Math.round((durationFrames * 48000) / fps);
}

export function buildAudioConcatFilterScript(
  scenes: ReadonlyArray<{ readonly durationFrames: number }>,
  fps: number,
): { readonly filterScript: string; readonly totalSamples: number } {
  if (scenes.length === 0) {
    throw new Error("Cannot build audio concat filter for empty scene list.");
  }

  const lines: string[] = [];
  const concatLabels: string[] = [];
  let totalSamples = 0;

  for (let i = 0; i < scenes.length; i += 1) {
    const samples = exactSamplesForFrames(scenes[i]!.durationFrames, fps);
    totalSamples += samples;
    // Input 0 is the video concat demuxer; scene clip i is input (i + 1).
    lines.push(
      `[${i + 1}:a:0]aresample=48000:async=1:first_pts=0,` +
        `aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,` +
        `atrim=start_sample=0:end_sample=${samples},` +
        `apad=whole_len=${samples},` +
        `asetpts=PTS-STARTPTS[a${i}];`,
    );
    concatLabels.push(`[a${i}]`);
  }

  lines.push(`${concatLabels.join("")}concat=n=${scenes.length}:v=0:a=1[aout]`);
  return {
    filterScript: lines.join("\n"),
    totalSamples,
  };
}

export interface ConcatSceneClipsOptions {
  readonly scenes: readonly SceneClipInput[];
  readonly timeline: TimelineDocument;
  readonly expectedWidth: number;
  readonly expectedHeight: number;
  readonly outputPath: string;
  readonly tempDir: string;
  readonly timeoutMs?: number;
  readonly signal?: AbortSignal;
}

export async function concatSceneClips(options: ConcatSceneClipsOptions): Promise<ClipMetadata> {
  if (options.scenes.length === 0) {
    throw new Error("No scene clips supplied for concatenation.");
  }

  fs.mkdirSync(options.tempDir, { recursive: true });
  const outputDir = path.dirname(options.outputPath);
  fs.mkdirSync(outputDir, { recursive: true });

  const videoOnlyPaths: string[] = [];
  // Strip the AAC stream (and negative audio priming timestamps) in batched multi-output ffmpeg
  // runs so video PTS/DTS stays strictly uniform at constant FPS starting at 0.000000s without
  // spawning one process per scene or exceeding Windows command-line limits.
  const stripBatchSize = 40;
  for (let start = 0; start < options.scenes.length; start += stripBatchSize) {
    const batch = options.scenes.slice(start, start + stripBatchSize);
    const stripArgs: string[] = ["-y", "-v", "error"];
    for (const clip of batch) {
      stripArgs.push("-i", path.resolve(clip.clipPath));
    }
    for (let j = 0; j < batch.length; j += 1) {
      const globalIdx = start + j;
      const vOnlyPath = path.join(options.tempDir, `video_only_${globalIdx}.mp4`);
      stripArgs.push(
        "-map",
        `${j}:v:0`,
        "-c:v",
        "copy",
        "-avoid_negative_ts",
        "make_zero",
        vOnlyPath,
      );
      videoOnlyPaths.push(vOnlyPath);
    }
    await runChildWithTimeout("ffmpeg", stripArgs, {
      cwd: options.tempDir,
      timeoutMs: Math.max(30_000, batch.length * 2_000),
      signal: options.signal,
    });
  }

  const videoListPath = path.join(options.tempDir, "video_concat.txt");
  const filterScriptPath = path.join(options.tempDir, "audio_filter.txt");

  const videoListLines = ["ffconcat version 1.0"];
  for (const vOnlyPath of videoOnlyPaths) {
    videoListLines.push(`file ${escapeFfconcatPath(vOnlyPath)}`);
  }
  fs.writeFileSync(videoListPath, videoListLines.join("\n") + "\n", "utf-8");

  const { filterScript } = buildAudioConcatFilterScript(options.scenes, options.timeline.fps);
  fs.writeFileSync(filterScriptPath, filterScript, "utf-8");

  const tempOutName = `.${path.basename(options.outputPath, ".mp4")}.${process.pid}.${Date.now()}.tmp.mp4`;
  const tempOutputPath = path.join(outputDir, tempOutName);

  const ffmpegArgs: string[] = [
    "-y",
    "-v",
    "error",
    "-f",
    "concat",
    "-safe",
    "0",
    "-i",
    videoListPath,
  ];
  for (const clip of options.scenes) {
    ffmpegArgs.push("-i", path.resolve(clip.clipPath));
  }
  ffmpegArgs.push(
    "-filter_complex_script",
    filterScriptPath,
    "-map",
    "0:v:0",
    "-map",
    "[aout]",
    "-c:v",
    "copy",
    "-c:a",
    "aac",
    "-b:a",
    "192k",
    "-ar",
    "48000",
    "-ac",
    "2",
    "-movflags",
    "+faststart",
    tempOutputPath,
  );

  try {
    await runChildWithTimeout("ffmpeg", ffmpegArgs, {
      cwd: outputDir,
      timeoutMs: options.timeoutMs ?? 180_000,
      signal: options.signal,
    });

    const metadata = probeClipMetadata(tempOutputPath);
    if (metadata.nbReadFrames !== options.timeline.total_frames) {
      throw new Error(
        `Concatenated frame count ${metadata.nbReadFrames} != timeline.total_frames ${options.timeline.total_frames}.`,
      );
    }
    if (metadata.width !== options.expectedWidth || metadata.height !== options.expectedHeight) {
      throw new Error(
        `Concatenated resolution ${metadata.width}x${metadata.height} != ${options.expectedWidth}x${options.expectedHeight}.`,
      );
    }
    if (metadata.pixFmt !== "yuv420p" || metadata.colorSpace !== "bt709") {
      throw new Error(
        `Concatenated video format ${metadata.pixFmt}/${metadata.colorSpace} != yuv420p/bt709.`,
      );
    }
    const [avgNum, avgDen] = metadata.avgFrameRate.split("/").map(Number);
    const avgFps =
      avgNum !== undefined && avgDen !== undefined && avgDen > 0 && Number.isFinite(avgNum)
        ? avgNum / avgDen
        : NaN;
    if (!Number.isFinite(avgFps) || Math.abs(avgFps - options.timeline.fps) > 0.01) {
      throw new Error(
        `Concatenated avg_frame_rate ${metadata.avgFrameRate} does not match constant ${options.timeline.fps} fps.`,
      );
    }
    const maxAllowedDiffSec = 1 / options.timeline.fps;
    const diffSec = Math.abs(metadata.audioDurationSec - metadata.videoDurationSec);
    if (diffSec > maxAllowedDiffSec) {
      throw new Error(
        `A/V duration mismatch ${diffSec.toFixed(4)}s exceeds 1 frame (${maxAllowedDiffSec.toFixed(4)}s).`,
      );
    }

    fs.renameSync(tempOutputPath, options.outputPath);
    return metadata;
  } finally {
    if (fs.existsSync(tempOutputPath)) {
      fs.rmSync(tempOutputPath, { force: true });
    }
  }
}

export function applyOutputRetention(
  outputDir: string,
  projectPrefix: string,
  keepCount: number,
  preservePath?: string,
): string[] {
  if (!fs.existsSync(outputDir) || keepCount < 1) {
    return [];
  }
  const normalizedPreserve = preservePath ? path.resolve(preservePath) : null;
  const prefix = `${projectPrefix}_`;

  const candidates = fs
    .readdirSync(outputDir, { withFileTypes: true })
    .filter(
      (entry) =>
        entry.isFile() &&
        entry.name.startsWith(prefix) &&
        entry.name.toLowerCase().endsWith(".mp4"),
    )
    .map((entry) => {
      const fullPath = path.resolve(outputDir, entry.name);
      const stat = fs.statSync(fullPath);
      return { fullPath, mtimeMs: stat.mtimeMs };
    })
    .sort((a, b) => b.mtimeMs - a.mtimeMs);

  const removed: string[] = [];
  let kept = 0;
  for (const item of candidates) {
    if (normalizedPreserve !== null && item.fullPath === normalizedPreserve) {
      kept += 1;
      continue;
    }
    if (kept < keepCount) {
      kept += 1;
      continue;
    }
    fs.rmSync(item.fullPath, { force: true });
    removed.push(item.fullPath);
  }
  return removed;
}
