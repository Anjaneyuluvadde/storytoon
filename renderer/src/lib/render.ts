import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { bundle } from "@remotion/bundler";
import { renderMedia, renderStill, selectComposition } from "@remotion/renderer";
import { ANIMATION_CONFIG, RENDER_SAFETY_LIMITS } from "../config/animation.ts";
import { stageScenesAssets } from "./staging.ts";
import type { RenderQuality, TimelineDocument, TimelineScene } from "./timeline.ts";

export interface PreparedBundle {
  readonly serveUrl: string;
  readonly stagingDir: string;
  readonly bundleOutDir: string;
  cleanup: () => void;
}

export interface PrepareBundleOptions {
  readonly repoRoot: string;
  readonly entryPoint: string;
  readonly scenes: readonly TimelineScene[];
  readonly forceMissingKey?: string;
}

export async function prepareProjectBundle(options: PrepareBundleOptions): Promise<PreparedBundle> {
  const staged = stageScenesAssets(options.scenes, {
    repoRoot: options.repoRoot,
    forceMissingKey: options.forceMissingKey,
  });

  const bundleOutDir = fs.mkdtempSync(path.join(os.tmpdir(), "storytoon-bundle-"));
  let cleaned = false;
  const cleanup = () => {
    if (cleaned) {
      return;
    }
    cleaned = true;
    staged.cleanup();
    fs.rmSync(bundleOutDir, { recursive: true, force: true });
  };

  try {
    const serveUrl = await bundle({
      entryPoint: options.entryPoint,
      publicDir: staged.stagingDir,
      outDir: bundleOutDir,
      enableCaching: false,
      symlinkPublicDir: false,
    });
    return {
      serveUrl,
      stagingDir: staged.stagingDir,
      bundleOutDir,
      cleanup,
    };
  } catch (err) {
    cleanup();
    throw err;
  }
}

export interface RenderPreparedSceneOptions {
  readonly serveUrl: string;
  readonly timeline: TimelineDocument;
  readonly sceneId: number;
  readonly outputPath: string;
  readonly quality: RenderQuality;
  readonly subtitles: boolean;
  readonly watermark: boolean;
  readonly noMusic: boolean;
  readonly noSfx: boolean;
  readonly concurrency: number;
  readonly timeoutInMilliseconds?: number;
}

export async function renderPreparedScene(
  options: RenderPreparedSceneOptions,
): Promise<{ durationInFrames: number; width: number; height: number; fps: number }> {
  const inputProps: Record<string, unknown> = {
    timeline: options.timeline,
    sceneId: options.sceneId,
    quality: options.quality,
    subtitles: options.subtitles,
    watermark: options.watermark,
    noMusic: options.noMusic,
    noSfx: options.noSfx,
    watermarkText: ANIMATION_CONFIG.watermark.defaultText,
  };

  const composition = await selectComposition({
    serveUrl: options.serveUrl,
    id: "SceneComposition",
    inputProps,
  });

  fs.mkdirSync(path.dirname(options.outputPath), { recursive: true });
  await renderMedia({
    composition,
    serveUrl: options.serveUrl,
    codec: "h264",
    imageFormat: "png",
    pixelFormat: "yuv420p",
    colorSpace: "bt709",
    audioCodec: "aac",
    concurrency: options.concurrency,
    scale: 1,
    inputProps,
    outputLocation: options.outputPath,
    timeoutInMilliseconds: options.timeoutInMilliseconds ?? RENDER_SAFETY_LIMITS.defaultTimeoutMs,
    overwrite: true,
    logLevel: "warn",
  });

  return {
    durationInFrames: composition.durationInFrames,
    width: composition.width,
    height: composition.height,
    fps: composition.fps,
  };
}

export interface RenderPreparedStillOptions {
  readonly serveUrl: string;
  readonly timeline: TimelineDocument;
  readonly sceneId: number;
  readonly frame: number;
  readonly outputPath: string;
  readonly quality: RenderQuality;
  readonly subtitles: boolean;
  readonly watermark: boolean;
  readonly timeoutInMilliseconds?: number;
}

export async function renderPreparedStill(
  options: RenderPreparedStillOptions,
): Promise<{ width: number; height: number; frame: number }> {
  const inputProps: Record<string, unknown> = {
    timeline: options.timeline,
    sceneId: options.sceneId,
    quality: options.quality,
    subtitles: options.subtitles,
    watermark: options.watermark,
    noMusic: true,
    noSfx: true,
    watermarkText: ANIMATION_CONFIG.watermark.defaultText,
  };

  const composition = await selectComposition({
    serveUrl: options.serveUrl,
    id: "SceneComposition",
    inputProps,
  });

  if (options.frame < 0 || options.frame >= composition.durationInFrames) {
    throw new Error(
      `Frame ${options.frame} out of range [0, ${composition.durationInFrames - 1}] for scene ${options.sceneId}.`,
    );
  }

  fs.mkdirSync(path.dirname(options.outputPath), { recursive: true });
  await renderStill({
    composition,
    serveUrl: options.serveUrl,
    frame: options.frame,
    imageFormat: "png",
    scale: 1,
    inputProps,
    output: options.outputPath,
    timeoutInMilliseconds: options.timeoutInMilliseconds ?? RENDER_SAFETY_LIMITS.defaultTimeoutMs,
    overwrite: true,
    logLevel: "warn",
  });

  return {
    width: composition.width,
    height: composition.height,
    frame: options.frame,
  };
}
