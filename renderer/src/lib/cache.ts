import { execFileSync } from "node:child_process";
import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { resolveAssetSourcePath } from "./paths.ts";
import { collectSceneAssetKeys } from "./staging.ts";
import type { RenderQuality, TimelineDocument, TimelineScene } from "./timeline.ts";

export interface SceneRenderOptions {
  readonly quality: RenderQuality;
  readonly subtitles: boolean;
  readonly watermark: boolean;
  readonly noMusic: boolean;
  readonly noSfx: boolean;
}

export interface ClipMetadata {
  readonly sizeBytes: number;
  readonly durationSec: number;
  readonly videoDurationSec: number;
  readonly audioDurationSec: number;
  readonly width: number;
  readonly height: number;
  readonly pixFmt: string;
  readonly colorSpace: string;
  readonly colorRange: string;
  readonly rFrameRate: string;
  readonly avgFrameRate: string;
  readonly nbFrames: number;
  readonly nbReadFrames: number;
  readonly audioCodec: string;
  readonly sampleRate: number;
  readonly audioBitRate: number | null;
}

export interface ClipVerificationResult {
  readonly valid: boolean;
  readonly reason?: string;
  readonly metadata?: ClipMetadata;
}

export function canonicalJsonStringify(value: unknown): string {
  if (Array.isArray(value)) {
    return `[${value.map((item) => canonicalJsonStringify(item)).join(",")}]`;
  }
  if (value !== null && typeof value === "object") {
    const entries = Object.entries(value as Record<string, unknown>)
      .filter(([, v]) => v !== undefined)
      .sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0));
    const serialized = entries.map(
      ([key, val]) => `${JSON.stringify(key)}:${canonicalJsonStringify(val)}`,
    );
    return `{${serialized.join(",")}}`;
  }
  return JSON.stringify(value);
}

export function sha256Hex(input: string | Buffer): string {
  return crypto.createHash("sha256").update(input).digest("hex");
}

export function computeOptionsHash(options: SceneRenderOptions): string {
  return sha256Hex(
    canonicalJsonStringify({
      quality: options.quality,
      subtitles: options.subtitles,
      watermark: options.watermark,
      noMusic: options.noMusic,
      noSfx: options.noSfx,
    }),
  );
}

export function computeRendererCodeHash(rendererDir: string): string {
  const files: string[] = [];
  const srcRoot = path.join(rendererDir, "src");
  const walk = (dir: string): void => {
    if (!fs.existsSync(dir)) {
      return;
    }
    const entries = fs.readdirSync(dir, { withFileTypes: true });
    for (const entry of entries) {
      const fullPath = path.join(dir, entry.name);
      if (entry.isDirectory()) {
        walk(fullPath);
      } else if (entry.isFile() && /\.(ts|tsx)$/i.test(entry.name)) {
        files.push(fullPath);
      }
    }
  };
  walk(srcRoot);

  const remotionConfig = path.join(rendererDir, "remotion.config.ts");
  if (fs.existsSync(remotionConfig)) {
    files.push(remotionConfig);
  }

  const normalized = files
    .map((filePath) => ({
      rel: path.relative(rendererDir, filePath).split(path.sep).join("/"),
      abs: filePath,
    }))
    .sort((a, b) => (a.rel < b.rel ? -1 : a.rel > b.rel ? 1 : 0));

  const hash = crypto.createHash("sha256");
  for (const item of normalized) {
    hash.update(item.rel);
    hash.update("\0");
    hash.update(fs.readFileSync(item.abs));
    hash.update("\0");
  }
  return hash.digest("hex");
}

export function hashFileSha256Memoized(filePath: string, memo: Map<string, string>): string {
  const resolved = fs.realpathSync(filePath);
  const cached = memo.get(resolved);
  if (cached !== undefined) {
    return cached;
  }
  const digest = sha256Hex(fs.readFileSync(resolved));
  memo.set(resolved, digest);
  return digest;
}

export function computeSceneCacheKey(params: {
  readonly repoRoot: string;
  readonly timeline: TimelineDocument;
  readonly scene: TimelineScene;
  readonly options: SceneRenderOptions;
  readonly rendererCodeHash: string;
  readonly assetHashMemo: Map<string, string>;
}): string {
  const assetKeys = collectSceneAssetKeys([params.scene]);
  const assetHashes: Record<string, string> = {};
  for (const key of assetKeys) {
    const absPath = resolveAssetSourcePath(params.repoRoot, key);
    assetHashes[key] = hashFileSha256Memoized(absPath, params.assetHashMemo);
  }

  // Exclude global timeline start_frame/end_frame so editing an earlier scene keeps downstream scenes cached.
  const sceneIntrinsic = {
    id: params.scene.id,
    duration_frames: params.scene.duration_frames,
    background: params.scene.background,
    time_of_day: params.scene.time_of_day,
    camera: params.scene.camera,
    music: params.scene.music,
    sfx: params.scene.sfx,
    characters: params.scene.characters,
    lines: params.scene.lines,
  };

  return sha256Hex(
    canonicalJsonStringify({
      version: params.timeline.version,
      fps: params.timeline.fps,
      width: params.timeline.width,
      height: params.timeline.height,
      options: {
        quality: params.options.quality,
        subtitles: params.options.subtitles,
        watermark: params.options.watermark,
        noMusic: params.options.noMusic,
        noSfx: params.options.noSfx,
      },
      rendererCodeHash: params.rendererCodeHash,
      scene: sceneIntrinsic,
      assetHashes,
    }),
  );
}

function parseFrameRate(rawRate: string): number | null {
  const parts = rawRate.split("/");
  if (parts.length !== 2) {
    const single = Number(rawRate);
    return Number.isFinite(single) && single > 0 ? single : null;
  }
  const num = Number(parts[0]);
  const den = Number(parts[1]);
  if (!Number.isFinite(num) || !Number.isFinite(den) || den <= 0) {
    return null;
  }
  return num / den;
}

export function probeClipMetadata(clipPath: string): ClipMetadata {
  if (!fs.existsSync(clipPath)) {
    throw new Error(`Clip file does not exist: ${clipPath}`);
  }
  const stat = fs.statSync(clipPath);
  if (!stat.isFile() || stat.size <= 0) {
    throw new Error(`Clip file is empty or invalid: ${clipPath}`);
  }

  const rawJson = execFileSync(
    "ffprobe",
    ["-v", "error", "-show_format", "-show_streams", "-count_frames", "-of", "json", clipPath],
    { encoding: "utf-8", windowsHide: true },
  );

  const parsed = JSON.parse(rawJson) as {
    streams?: Array<Record<string, unknown>>;
    format?: Record<string, unknown>;
  };

  const streams = Array.isArray(parsed.streams) ? parsed.streams : [];
  const video = streams.find((s) => s.codec_type === "video");
  const audio = streams.find((s) => s.codec_type === "audio");
  if (!video || !audio) {
    throw new Error(`Clip missing video or audio stream: ${clipPath}`);
  }

  const formatDuration = Number(parsed.format?.duration ?? 0);
  const videoDurationSec = Number(video.duration ?? formatDuration);
  const audioDurationSec = Number(audio.duration ?? formatDuration);
  const nbFrames = Number(video.nb_frames ?? 0);
  const nbReadFrames = Number(video.nb_read_frames ?? nbFrames);
  const sampleRate = Number(audio.sample_rate ?? 0);
  const audioBitRateRaw = audio.bit_rate !== undefined ? Number(audio.bit_rate) : null;

  return {
    sizeBytes: stat.size,
    durationSec: formatDuration,
    videoDurationSec,
    audioDurationSec,
    width: Number(video.width ?? 0),
    height: Number(video.height ?? 0),
    pixFmt: String(video.pix_fmt ?? ""),
    colorSpace: String(video.color_space ?? ""),
    colorRange: String(video.color_range ?? ""),
    rFrameRate: String(video.r_frame_rate ?? ""),
    avgFrameRate: String(video.avg_frame_rate ?? ""),
    nbFrames,
    nbReadFrames,
    audioCodec: String(audio.codec_name ?? ""),
    sampleRate,
    audioBitRate:
      audioBitRateRaw !== null && Number.isFinite(audioBitRateRaw) ? audioBitRateRaw : null,
  };
}

export function verifyCachedSceneClip(
  clipPath: string,
  expected: {
    readonly width: number;
    readonly height: number;
    readonly fps: number;
    readonly frames: number;
  },
): ClipVerificationResult {
  if (!fs.existsSync(clipPath)) {
    return { valid: false, reason: "Clip does not exist" };
  }
  const stat = fs.statSync(clipPath);
  if (!stat.isFile() || stat.size <= 0) {
    return { valid: false, reason: "Zero-length or non-file clip" };
  }

  let metadata: ClipMetadata;
  try {
    metadata = probeClipMetadata(clipPath);
  } catch (err) {
    return {
      valid: false,
      reason: err instanceof Error ? err.message : String(err),
    };
  }

  if (metadata.width !== expected.width || metadata.height !== expected.height) {
    return {
      valid: false,
      reason: `Dimensions ${metadata.width}x${metadata.height} != ${expected.width}x${expected.height}`,
      metadata,
    };
  }
  if (metadata.pixFmt !== "yuv420p") {
    return { valid: false, reason: `Pixel format ${metadata.pixFmt} != yuv420p`, metadata };
  }
  if (metadata.nbReadFrames !== expected.frames) {
    return {
      valid: false,
      reason: `Frame count ${metadata.nbReadFrames} != ${expected.frames}`,
      metadata,
    };
  }
  const parsedFps = parseFrameRate(metadata.rFrameRate);
  if (parsedFps === null || Math.abs(parsedFps - expected.fps) > 0.01) {
    return {
      valid: false,
      reason: `Frame rate ${metadata.rFrameRate} != ${expected.fps}`,
      metadata,
    };
  }
  if (metadata.audioCodec !== "aac" || metadata.sampleRate !== 48000) {
    return {
      valid: false,
      reason: `Unexpected audio stream ${metadata.audioCodec}@${metadata.sampleRate}`,
      metadata,
    };
  }
  if (!Number.isFinite(metadata.audioDurationSec) || metadata.audioDurationSec <= 0) {
    return { valid: false, reason: "Audio duration must be > 0", metadata };
  }

  return { valid: true, metadata };
}

export function pruneSceneCache(
  scenesRootDir: string,
  maxBytes: number,
  preservePaths: ReadonlySet<string> = new Set(),
): { readonly removedFiles: string[]; readonly remainingBytes: number } {
  if (!fs.existsSync(scenesRootDir)) {
    return { removedFiles: [], remainingBytes: 0 };
  }

  const normalizedPreserve = new Set([...preservePaths].map((item) => path.resolve(item)));

  interface CachedFile {
    readonly fullPath: string;
    readonly size: number;
    readonly mtimeMs: number;
  }

  const entries: CachedFile[] = [];
  const walk = (dir: string): void => {
    for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
      const fullPath = path.join(dir, entry.name);
      if (entry.isDirectory()) {
        walk(fullPath);
      } else if (entry.isFile() && entry.name.toLowerCase().endsWith(".mp4")) {
        const stat = fs.statSync(fullPath);
        entries.push({ fullPath: path.resolve(fullPath), size: stat.size, mtimeMs: stat.mtimeMs });
      }
    }
  };
  walk(scenesRootDir);

  let totalBytes = entries.reduce((sum, item) => sum + item.size, 0);
  entries.sort((a, b) => a.mtimeMs - b.mtimeMs);

  const removedFiles: string[] = [];
  for (const item of entries) {
    if (totalBytes <= maxBytes) {
      break;
    }
    if (normalizedPreserve.has(item.fullPath)) {
      continue;
    }
    fs.rmSync(item.fullPath, { force: true });
    totalBytes -= item.size;
    removedFiles.push(item.fullPath);
  }

  // Clean up empty project cache directories cleanly without removing storage/scenes/.
  for (const entry of fs.readdirSync(scenesRootDir, { withFileTypes: true })) {
    if (entry.isDirectory()) {
      const subDir = path.join(scenesRootDir, entry.name);
      if (fs.readdirSync(subDir).length === 0) {
        fs.rmdirSync(subDir);
      }
    }
  }

  return { removedFiles, remainingBytes: Math.max(0, totalBytes) };
}
