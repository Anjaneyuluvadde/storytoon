import fs from "node:fs";
import path from "node:path";
import { RENDER_SAFETY_LIMITS } from "../config/animation.ts";
import {
  TimelineValidationError,
  validateRelativeAssetKey,
  type RenderQuality,
} from "./timeline.ts";

export type { RenderQuality };

export class UnsafePathError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "UnsafePathError";
  }
}

function isWithinDirectory(candidatePath: string, rootDir: string): boolean {
  const rel = path.relative(rootDir, candidatePath);
  return rel === "" || (!rel.startsWith("..") && !path.isAbsolute(rel));
}

function resolveDeepestExistingRealpath(targetPath: string): string {
  const abs = path.resolve(targetPath);
  const missingParts: string[] = [];
  let cursor = abs;

  while (!fs.existsSync(cursor)) {
    const parent = path.dirname(cursor);
    if (parent === cursor) {
      break;
    }
    missingParts.unshift(path.basename(cursor));
    cursor = parent;
  }

  const realBase = fs.realpathSync(cursor);
  return path.join(realBase, ...missingParts);
}

function rejectSymlinkComponents(targetPath: string, stopAtAncestor: string): void {
  const abs = path.resolve(targetPath);
  const stopReal = fs.realpathSync(stopAtAncestor);
  let cursor = abs;

  while (true) {
    if (fs.existsSync(cursor)) {
      const stat = fs.lstatSync(cursor);
      if (stat.isSymbolicLink()) {
        throw new UnsafePathError(`Path contains a symbolic link: '${targetPath}'.`);
      }
      if (fs.realpathSync(cursor) === stopReal) {
        break;
      }
    }
    const parent = path.dirname(cursor);
    if (parent === cursor) {
      break;
    }
    cursor = parent;
  }
}

export function resolveAssetSourcePath(repoRoot: string, key: string): string {
  const validKey = validateRelativeAssetKey(key, "asset key");
  const isAudio = validKey.startsWith("audio/");
  const baseDirRaw = path.join(repoRoot, isAudio ? "storage" : "assets");
  if (!fs.existsSync(baseDirRaw)) {
    throw new UnsafePathError(`Base directory does not exist for key '${validKey}'.`);
  }
  const baseDir = fs.realpathSync(baseDirRaw);
  const candidate = path.resolve(baseDir, ...validKey.split("/"));

  if (!isWithinDirectory(candidate, baseDir)) {
    throw new UnsafePathError(`Asset key '${validKey}' escapes allowed root.`);
  }
  if (!fs.existsSync(candidate)) {
    throw new TimelineValidationError(`Missing asset file for key '${validKey}'.`);
  }
  const stat = fs.lstatSync(candidate);
  if (stat.isSymbolicLink()) {
    throw new UnsafePathError(`Asset file must not be a symlink: '${validKey}'.`);
  }
  const realCandidate = fs.realpathSync(candidate);
  if (!isWithinDirectory(realCandidate, baseDir)) {
    throw new UnsafePathError(`Resolved asset key '${validKey}' escapes allowed root.`);
  }
  if (!fs.statSync(realCandidate).isFile() || fs.statSync(realCandidate).size <= 0) {
    throw new TimelineValidationError(`Asset file for key '${validKey}' is empty or not a file.`);
  }
  return realCandidate;
}

export function resolveTimelineInputPath(repoRoot: string, rawPath: string): string {
  if (!rawPath || !rawPath.trim()) {
    throw new UnsafePathError("Timeline path must not be empty.");
  }
  if (path.extname(rawPath).toLowerCase() !== ".json") {
    throw new UnsafePathError(`Timeline path must end with .json: '${rawPath}'.`);
  }
  const absCandidate = path.resolve(repoRoot, rawPath);
  if (!fs.existsSync(absCandidate)) {
    throw new UnsafePathError(`Timeline file does not exist: '${rawPath}'.`);
  }

  const allowedRoots: string[] = [];
  for (const relRoot of [
    path.join(repoRoot, "storage", "timelines"),
    path.join(repoRoot, "renderer", "fixtures"),
  ]) {
    if (fs.existsSync(relRoot)) {
      allowedRoots.push(fs.realpathSync(relRoot));
    }
  }
  if (allowedRoots.length === 0) {
    throw new UnsafePathError("Neither storage/timelines/ nor renderer/fixtures/ exists.");
  }

  const realTarget = fs.realpathSync(absCandidate);
  const matchedRoot = allowedRoots.find((root) => isWithinDirectory(realTarget, root));
  if (!matchedRoot) {
    throw new UnsafePathError(
      `Timeline path '${rawPath}' must resolve inside storage/timelines/ or renderer/fixtures/.`,
    );
  }
  if (fs.lstatSync(absCandidate).isSymbolicLink()) {
    throw new UnsafePathError(`Timeline path must not be a symlink: '${rawPath}'.`);
  }
  if (!fs.statSync(realTarget).isFile()) {
    throw new UnsafePathError(`Timeline path is not a file: '${rawPath}'.`);
  }
  return realTarget;
}

export function resolveOutputTargetPath(
  repoRoot: string,
  rawPath: string,
  requiredExt: ".mp4" | ".png",
): string {
  if (!rawPath || !rawPath.trim()) {
    throw new UnsafePathError("Output path must not be empty.");
  }
  if (path.extname(rawPath).toLowerCase() !== requiredExt) {
    throw new UnsafePathError(`Output path must end with ${requiredExt}: '${rawPath}'.`);
  }

  const outputRootRaw = path.join(repoRoot, "storage", "output");
  if (!fs.existsSync(outputRootRaw)) {
    throw new UnsafePathError("Output directory storage/output/ does not exist.");
  }
  const outputRoot = fs.realpathSync(outputRootRaw);
  const absCandidate = path.resolve(repoRoot, rawPath);

  if (
    !isWithinDirectory(absCandidate, outputRootRaw) &&
    !isWithinDirectory(absCandidate, outputRoot)
  ) {
    throw new UnsafePathError(`Output path '${rawPath}' must be inside storage/output/.`);
  }

  rejectSymlinkComponents(absCandidate, outputRoot);
  const realResolved = resolveDeepestExistingRealpath(absCandidate);
  if (!isWithinDirectory(realResolved, outputRoot)) {
    throw new UnsafePathError(`Output path '${rawPath}' escapes storage/output/.`);
  }
  return realResolved;
}

function resolveBoundedIntOption(
  name: string,
  defaultVal: number,
  minVal: number,
  maxCap: number | null,
  cliValue?: number | string | null,
  envValue?: string,
): number {
  const raw = cliValue !== undefined && cliValue !== null ? String(cliValue) : envValue;
  if (raw === undefined || raw.trim() === "") {
    return defaultVal;
  }
  const parsed = Number(raw);
  if (!Number.isInteger(parsed) || parsed < minVal) {
    throw new UnsafePathError(`${name} must be an integer >= ${minVal}, got '${raw}'.`);
  }
  return maxCap === null ? parsed : Math.min(maxCap, parsed);
}

export function resolveRenderConcurrency(
  cliValue?: number | string | null,
  envValue: string | undefined = process.env.RENDER_CONCURRENCY,
): number {
  return resolveBoundedIntOption(
    "RENDER_CONCURRENCY",
    RENDER_SAFETY_LIMITS.defaultConcurrency,
    1,
    RENDER_SAFETY_LIMITS.maxConcurrency,
    cliValue,
    envValue,
  );
}

export function resolveMaxRenderWorkers(
  cliValue?: number | string | null,
  envValue: string | undefined = process.env.MAX_RENDER_WORKERS,
): number {
  return resolveBoundedIntOption(
    "MAX_RENDER_WORKERS",
    RENDER_SAFETY_LIMITS.defaultWorkers,
    1,
    RENDER_SAFETY_LIMITS.maxWorkers,
    cliValue,
    envValue,
  );
}

export function resolveRenderCooldownSec(
  cliValue?: number | string | null,
  envValue: string | undefined = process.env.RENDER_COOLDOWN_SEC,
): number {
  const raw = cliValue !== undefined && cliValue !== null ? String(cliValue) : envValue;
  if (raw === undefined || raw.trim() === "") {
    return RENDER_SAFETY_LIMITS.defaultCooldownSec;
  }
  const parsed = Number(raw);
  if (!Number.isFinite(parsed) || parsed < 0 || parsed > RENDER_SAFETY_LIMITS.maxCooldownSec) {
    throw new UnsafePathError(
      `RENDER_COOLDOWN_SEC must be between 0 and ${RENDER_SAFETY_LIMITS.maxCooldownSec}, got '${raw}'.`,
    );
  }
  return parsed;
}

export function resolveSceneCacheMaxBytes(
  envValue: string | undefined = process.env.SCENE_CACHE_MAX_MB,
): number {
  const mb = resolveBoundedIntOption(
    "SCENE_CACHE_MAX_MB",
    RENDER_SAFETY_LIMITS.defaultSceneCacheMaxMb,
    16,
    null,
    undefined,
    envValue,
  );
  return mb * 1024 * 1024;
}

export function resolveMinFreeDiskBytes(
  envValue: string | undefined = process.env.MIN_FREE_DISK_MB,
): number {
  const mb = resolveBoundedIntOption(
    "MIN_FREE_DISK_MB",
    RENDER_SAFETY_LIMITS.defaultMinFreeDiskMb,
    64,
    null,
    undefined,
    envValue,
  );
  return mb * 1024 * 1024;
}

export function resolveOutputRetentionCount(
  envValue: string | undefined = process.env.OUTPUT_RETENTION_PER_PROJECT,
): number {
  return resolveBoundedIntOption(
    "OUTPUT_RETENTION_PER_PROJECT",
    RENDER_SAFETY_LIMITS.defaultOutputRetentionPerProject,
    1,
    null,
    undefined,
    envValue,
  );
}

const SAFE_PROJECT_ID_PATTERN = /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/;
const SAFE_HASH_HEX_PATTERN = /^[0-9a-f]{16,64}$/;

export function normalizeSafeProjectId(rawProjectId: string): string {
  const trimmed = rawProjectId.trim();
  if (!SAFE_PROJECT_ID_PATTERN.test(trimmed)) {
    throw new UnsafePathError(
      `Invalid project identifier '${rawProjectId}': must match ${SAFE_PROJECT_ID_PATTERN.source}.`,
    );
  }
  return trimmed;
}

export function deriveProjectOutputPath(
  repoRoot: string,
  projectId: string,
  optionsHash16: string,
): string {
  const safeId = normalizeSafeProjectId(projectId);
  if (!SAFE_HASH_HEX_PATTERN.test(optionsHash16)) {
    throw new UnsafePathError(`Invalid options hash '${optionsHash16}'.`);
  }
  const filename = `${safeId}_${optionsHash16.slice(0, 16)}.mp4`;
  return resolveOutputTargetPath(repoRoot, path.join("storage", "output", filename), ".mp4");
}
