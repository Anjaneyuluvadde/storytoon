import fs from "node:fs";
import path from "node:path";
import { RENDER_SAFETY_LIMITS } from "../config/animation.ts";
import { TimelineValidationError, validateRelativeAssetKey, type TimelineDocument } from "./timeline.ts";

export class UnsafePathError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "UnsafePathError";
  }
}

export type RenderQuality = "draft" | "final";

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

  if (!isWithinDirectory(absCandidate, outputRootRaw) && !isWithinDirectory(absCandidate, outputRoot)) {
    throw new UnsafePathError(`Output path '${rawPath}' must be inside storage/output/.`);
  }

  rejectSymlinkComponents(absCandidate, outputRoot);
  const realResolved = resolveDeepestExistingRealpath(absCandidate);
  if (!isWithinDirectory(realResolved, outputRoot)) {
    throw new UnsafePathError(`Output path '${rawPath}' escapes storage/output/.`);
  }
  return realResolved;
}

export function resolveRenderConcurrency(
  cliValue?: number | string | null,
  envValue: string | undefined = process.env.RENDER_CONCURRENCY,
): number {
  const raw = cliValue !== undefined && cliValue !== null ? String(cliValue) : envValue;
  if (raw === undefined || raw.trim() === "") {
    return RENDER_SAFETY_LIMITS.defaultConcurrency;
  }
  const parsed = Number(raw);
  if (!Number.isInteger(parsed) || parsed < 1) {
    throw new UnsafePathError(
      `RENDER_CONCURRENCY must be an integer >= 1, got '${raw}'.`,
    );
  }
  return Math.min(RENDER_SAFETY_LIMITS.maxConcurrency, parsed);
}

export function resolveQualityDimensions(
  timeline: TimelineDocument,
  quality: RenderQuality,
): { width: number; height: number } {
  if (quality === "draft") {
    return {
      width: RENDER_SAFETY_LIMITS.draftWidth,
      height: RENDER_SAFETY_LIMITS.draftHeight,
    };
  }
  return {
    width: timeline.width,
    height: timeline.height,
  };
}
