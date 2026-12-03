import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { ANIMATION_CONFIG } from "../config/animation.ts";
import { resolveAssetSourcePath, UnsafePathError } from "./paths.ts";
import { TimelineValidationError, type TimelineScene } from "./timeline.ts";

export interface StagedAssetsHandle {
  readonly stagingDir: string;
  readonly stagedKeys: readonly string[];
  cleanup: () => void;
}

export interface StageOptions {
  readonly repoRoot: string;
  readonly stagingDir?: string;
  readonly fontFilesDir?: string;
  readonly forceMissingKey?: string;
}

export function collectSceneAssetKeys(scenes: readonly TimelineScene[]): string[] {
  const keys = new Set<string>();
  for (const scene of scenes) {
    keys.add(scene.background);
    if (scene.music !== null) {
      keys.add(scene.music);
    }
    for (const sfxKey of scene.sfx) {
      keys.add(sfxKey);
    }
    for (const char of scene.characters) {
      keys.add(char.pose_path);
      keys.add(char.expression_path);
      if (char.mouth_open_path !== null) {
        keys.add(char.mouth_open_path);
      }
      if (char.mouth_closed_path !== null) {
        keys.add(char.mouth_closed_path);
      }
    }
    for (const line of scene.lines) {
      keys.add(line.audio_path);
      if (line.emotion_expression_path !== null) {
        keys.add(line.emotion_expression_path);
      }
      if (line.action_pose_path !== null) {
        keys.add(line.action_pose_path);
      }
    }
  }
  return [...keys].sort();
}

function linkOrCopyFile(srcPath: string, destPath: string): void {
  fs.mkdirSync(path.dirname(destPath), { recursive: true });
  try {
    fs.linkSync(srcPath, destPath);
  } catch {
    fs.copyFileSync(srcPath, destPath);
  }
}

export function verifyStagedAssets(stagingDir: string, keys: readonly string[]): void {
  for (const key of keys) {
    const dest = path.resolve(stagingDir, ...key.split("/"));
    if (!fs.existsSync(dest)) {
      throw new TimelineValidationError(`Missing staged asset file for key '${key}'.`);
    }
    const stat = fs.statSync(dest);
    if (!stat.isFile() || stat.size <= 0) {
      throw new TimelineValidationError(`Staged asset file for key '${key}' is empty.`);
    }
  }
}

export function stageScenesAssets(
  scenes: readonly TimelineScene[],
  options: StageOptions,
): StagedAssetsHandle {
  const assetKeys = collectSceneAssetKeys(scenes);
  const resolvedSources = new Map<string, string>();

  // Validate all sources exist & are non-empty before creating any staging files.
  for (const key of assetKeys) {
    resolvedSources.set(key, resolveAssetSourcePath(options.repoRoot, key));
  }

  const defaultFontDir = path.join(
    options.repoRoot,
    "renderer",
    "node_modules",
    "@fontsource",
    "noto-sans-devanagari",
    "files",
  );
  const fontFilesDir = options.fontFilesDir ?? defaultFontDir;
  const fontPairs: Array<{ stagedKey: string; srcPath: string }> = [];
  for (const subset of ANIMATION_CONFIG.fonts.subsets) {
    const srcPath = path.join(fontFilesDir, subset.sourceFileName);
    if (!fs.existsSync(srcPath) || fs.statSync(srcPath).size <= 0) {
      throw new UnsafePathError(`Missing Devanagari font subset file: '${subset.stagedKey}'.`);
    }
    fontPairs.push({ stagedKey: subset.stagedKey, srcPath });
  }

  const stagingDir =
    options.stagingDir ??
    fs.mkdtempSync(path.join(os.tmpdir(), "storytoon-stage-"));
  fs.mkdirSync(stagingDir, { recursive: true });

  const allStagedKeys: string[] = [];
  let cleaned = false;
  const cleanup = () => {
    if (cleaned) {
      return;
    }
    cleaned = true;
    fs.rmSync(stagingDir, { recursive: true, force: true });
  };

  try {
    for (const [key, srcPath] of resolvedSources.entries()) {
      const destPath = path.resolve(stagingDir, ...key.split("/"));
      linkOrCopyFile(srcPath, destPath);
      allStagedKeys.push(key);
    }
    for (const fontItem of fontPairs) {
      const destPath = path.resolve(stagingDir, ...fontItem.stagedKey.split("/"));
      linkOrCopyFile(fontItem.srcPath, destPath);
      allStagedKeys.push(fontItem.stagedKey);
    }

    if (options.forceMissingKey) {
      const target = path.resolve(stagingDir, ...options.forceMissingKey.split("/"));
      fs.rmSync(target, { force: true });
    }

    verifyStagedAssets(stagingDir, allStagedKeys);
    return {
      stagingDir,
      stagedKeys: allStagedKeys,
      cleanup,
    };
  } catch (err) {
    cleanup();
    throw err;
  }
}
