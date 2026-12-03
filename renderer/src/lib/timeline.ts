import { RENDER_SAFETY_LIMITS } from "../config/animation.ts";

export type AllowedFps = 24 | 25 | 30 | 50 | 60;
export type RenderQuality = "draft" | "final";
export type Position = "left" | "center" | "right";
export type CameraType = "static" | "slow_zoom_in" | "slow_zoom_out" | "pan_left" | "pan_right";
export type TimeOfDay = "day" | "evening" | "night" | "indoor";
export type Emotion = "neutral" | "happy" | "angry" | "sad" | "surprised";

export interface TimelineCharacter {
  id: string;
  position: Position;
  pose: string;
  expression: string;
  pose_path: string;
  expression_path: string;
  mouth_open_path: string | null;
  mouth_closed_path: string | null;
}

export interface TimelineLine {
  speaker: string;
  emotion: Emotion;
  action: string | null;
  emotion_expression_path: string | null;
  action_pose_path: string | null;
  subtitle: string;
  audio_path: string;
  duration_sec: number;
  start_frame: number;
  end_frame: number;
  duration_frames: number;
}

export interface TimelineScene {
  id: number;
  start_frame: number;
  end_frame: number;
  duration_frames: number;
  background: string;
  time_of_day: TimeOfDay;
  camera: CameraType;
  music: string | null;
  sfx: string[];
  characters: TimelineCharacter[];
  lines: TimelineLine[];
}

export interface TimelineDocument {
  version: "1.0";
  fps: AllowedFps;
  width: number;
  height: number;
  total_frames: number;
  source_hash: string;
  scenes: TimelineScene[];
}

export class TimelineValidationError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "TimelineValidationError";
  }
}

const ALLOWED_FPS = new Set<number>([24, 25, 30, 50, 60]);
const ALLOWED_POSITIONS = new Set<string>(["left", "center", "right"]);
const ALLOWED_CAMERAS = new Set<string>([
  "static",
  "slow_zoom_in",
  "slow_zoom_out",
  "pan_left",
  "pan_right",
]);
const ALLOWED_TIME_OF_DAY = new Set<string>(["day", "evening", "night", "indoor"]);
const ALLOWED_EMOTIONS = new Set<string>(["neutral", "happy", "angry", "sad", "surprised"]);
const SHA256_RE = /^[0-9a-f]{64}$/;
const AUDIO_KEY_RE = /^audio\/[0-9a-f]{64}\.wav$/;

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function assertPositiveInt(value: unknown, field: string, min = 1): number {
  if (typeof value !== "number" || !Number.isInteger(value) || value < min) {
    throw new TimelineValidationError(
      `${field} must be an integer >= ${min}, got ${String(value)}.`,
    );
  }
  return value;
}

function assertNonNegInt(value: unknown, field: string): number {
  return assertPositiveInt(value, field, 0);
}

function assertNonEmptyString(value: unknown, field: string): string {
  if (typeof value !== "string" || value.trim().length === 0) {
    throw new TimelineValidationError(`${field} must be a non-empty string.`);
  }
  return value;
}

export function validateRelativeAssetKey(value: unknown, field: string): string {
  if (typeof value !== "string" || value.trim().length === 0) {
    throw new TimelineValidationError(`${field} must be a non-empty asset key.`);
  }
  const key = value;
  if (key !== key.trim()) {
    throw new TimelineValidationError(`${field} has leading/trailing whitespace: '${key}'.`);
  }
  if (key.includes("\0")) {
    throw new TimelineValidationError(`${field} contains a null byte in key '${key}'.`);
  }
  if (key.includes("\\")) {
    throw new TimelineValidationError(`${field} must use forward slashes only: '${key}'.`);
  }
  if (key.startsWith("/")) {
    throw new TimelineValidationError(`${field} must not start with '/': '${key}'.`);
  }
  if (key.includes("://")) {
    throw new TimelineValidationError(`${field} must not be a URL: '${key}'.`);
  }
  if (/^[A-Za-z]:/.test(key) || key.includes(":")) {
    throw new TimelineValidationError(
      `${field} must not contain a drive letter or colon: '${key}'.`,
    );
  }
  const segments = key.split("/");
  for (const seg of segments) {
    if (seg === "" || seg === "." || seg === "..") {
      throw new TimelineValidationError(`${field} contains unsafe path segment in '${key}'.`);
    }
  }
  return key;
}

function validateOptionalAssetKey(value: unknown, field: string): string | null {
  if (value === null || value === undefined) {
    return null;
  }
  return validateRelativeAssetKey(value, field);
}

function validateCharacter(raw: unknown, sceneId: number, idx: number): TimelineCharacter {
  const prefix = `scenes[${sceneId}].characters[${idx}]`;
  if (!isRecord(raw)) {
    throw new TimelineValidationError(`${prefix} must be an object.`);
  }
  const id = assertNonEmptyString(raw.id, `${prefix}.id`);
  const pos = assertNonEmptyString(raw.position, `${prefix}.position`);
  if (!ALLOWED_POSITIONS.has(pos)) {
    throw new TimelineValidationError(`${prefix}.position invalid: '${pos}'.`);
  }
  const pose = assertNonEmptyString(raw.pose, `${prefix}.pose`);
  const expression = assertNonEmptyString(raw.expression, `${prefix}.expression`);
  const posePath = validateRelativeAssetKey(raw.pose_path, `${prefix}.pose_path`);
  const expressionPath = validateRelativeAssetKey(raw.expression_path, `${prefix}.expression_path`);
  const mouthOpenPath = validateOptionalAssetKey(raw.mouth_open_path, `${prefix}.mouth_open_path`);
  const mouthClosedPath = validateOptionalAssetKey(
    raw.mouth_closed_path,
    `${prefix}.mouth_closed_path`,
  );

  return {
    id,
    position: pos as Position,
    pose,
    expression,
    pose_path: posePath,
    expression_path: expressionPath,
    mouth_open_path: mouthOpenPath,
    mouth_closed_path: mouthClosedPath,
  };
}

function validateLine(
  raw: unknown,
  sceneId: number,
  idx: number,
  sceneDurationFrames: number,
): TimelineLine {
  const prefix = `scenes[${sceneId}].lines[${idx}]`;
  if (!isRecord(raw)) {
    throw new TimelineValidationError(`${prefix} must be an object.`);
  }
  const speaker = assertNonEmptyString(raw.speaker, `${prefix}.speaker`);
  const emotion = assertNonEmptyString(raw.emotion, `${prefix}.emotion`);
  if (!ALLOWED_EMOTIONS.has(emotion)) {
    throw new TimelineValidationError(`${prefix}.emotion invalid: '${emotion}'.`);
  }
  const action =
    raw.action === null || raw.action === undefined
      ? null
      : assertNonEmptyString(raw.action, `${prefix}.action`);
  const emotionExprPath = validateOptionalAssetKey(
    raw.emotion_expression_path,
    `${prefix}.emotion_expression_path`,
  );
  const actionPosePath = validateOptionalAssetKey(
    raw.action_pose_path,
    `${prefix}.action_pose_path`,
  );
  const subtitle = assertNonEmptyString(raw.subtitle, `${prefix}.subtitle`);
  const audioPath = validateRelativeAssetKey(raw.audio_path, `${prefix}.audio_path`);
  if (!AUDIO_KEY_RE.test(audioPath)) {
    throw new TimelineValidationError(
      `${prefix}.audio_path must match audio/<64-hex>.wav, got '${audioPath}'.`,
    );
  }
  if (
    typeof raw.duration_sec !== "number" ||
    !Number.isFinite(raw.duration_sec) ||
    raw.duration_sec <= 0
  ) {
    throw new TimelineValidationError(`${prefix}.duration_sec must be > 0.`);
  }

  const startFrame = assertNonNegInt(raw.start_frame, `${prefix}.start_frame`);
  const endFrame = assertPositiveInt(raw.end_frame, `${prefix}.end_frame`, 1);
  const durationFrames = assertPositiveInt(raw.duration_frames, `${prefix}.duration_frames`, 1);
  if (endFrame <= startFrame) {
    throw new TimelineValidationError(
      `${prefix} end_frame (${endFrame}) must be > start_frame (${startFrame}).`,
    );
  }
  if (durationFrames !== endFrame - startFrame) {
    throw new TimelineValidationError(
      `${prefix} duration_frames (${durationFrames}) must equal end_frame - start_frame.`,
    );
  }
  if (endFrame > sceneDurationFrames) {
    throw new TimelineValidationError(
      `${prefix} end_frame (${endFrame}) exceeds scene duration_frames (${sceneDurationFrames}).`,
    );
  }

  return {
    speaker,
    emotion: emotion as Emotion,
    action,
    emotion_expression_path: emotionExprPath,
    action_pose_path: actionPosePath,
    subtitle,
    audio_path: audioPath,
    duration_sec: raw.duration_sec,
    start_frame: startFrame,
    end_frame: endFrame,
    duration_frames: durationFrames,
  };
}

export function validateTimelineDocument(raw: unknown): TimelineDocument {
  if (!isRecord(raw)) {
    throw new TimelineValidationError("Timeline root must be a JSON object.");
  }
  if (raw.version !== "1.0") {
    throw new TimelineValidationError(`Unsupported timeline version: '${String(raw.version)}'.`);
  }
  if (typeof raw.fps !== "number" || !Number.isInteger(raw.fps) || !ALLOWED_FPS.has(raw.fps)) {
    throw new TimelineValidationError(
      `fps must be one of 24, 25, 30, 50, 60; got ${String(raw.fps)}.`,
    );
  }
  const width = assertPositiveInt(raw.width, "width", 320);
  const height = assertPositiveInt(raw.height, "height", 240);
  const totalFrames = assertPositiveInt(raw.total_frames, "total_frames", 1);
  const sourceHash = assertNonEmptyString(raw.source_hash, "source_hash");
  if (!SHA256_RE.test(sourceHash)) {
    throw new TimelineValidationError(
      `source_hash must be 64-char hex SHA-256, got '${sourceHash}'.`,
    );
  }

  if (!Array.isArray(raw.scenes) || raw.scenes.length === 0) {
    throw new TimelineValidationError("scenes must be a non-empty array.");
  }

  const scenes: TimelineScene[] = [];
  let expectedGlobalStart = 0;

  for (let sIdx = 0; sIdx < raw.scenes.length; sIdx += 1) {
    const rawScene = raw.scenes[sIdx];
    const prefix = `scenes[${sIdx}]`;
    if (!isRecord(rawScene)) {
      throw new TimelineValidationError(`${prefix} must be an object.`);
    }
    const id = assertPositiveInt(rawScene.id, `${prefix}.id`, 1);
    const startFrame = assertNonNegInt(rawScene.start_frame, `${prefix}.start_frame`);
    const endFrame = assertPositiveInt(rawScene.end_frame, `${prefix}.end_frame`, 1);
    const durationFrames = assertPositiveInt(
      rawScene.duration_frames,
      `${prefix}.duration_frames`,
      1,
    );

    if (endFrame <= startFrame) {
      throw new TimelineValidationError(
        `${prefix} end_frame (${endFrame}) must be > start_frame (${startFrame}).`,
      );
    }
    if (durationFrames !== endFrame - startFrame) {
      throw new TimelineValidationError(
        `${prefix} duration_frames (${durationFrames}) must equal end_frame - start_frame.`,
      );
    }
    if (startFrame !== expectedGlobalStart) {
      throw new TimelineValidationError(
        `${prefix} start_frame (${startFrame}) must be contiguous with prior end (${expectedGlobalStart}).`,
      );
    }
    expectedGlobalStart = endFrame;

    const background = validateRelativeAssetKey(rawScene.background, `${prefix}.background`);
    const timeOfDay = assertNonEmptyString(rawScene.time_of_day, `${prefix}.time_of_day`);
    if (!ALLOWED_TIME_OF_DAY.has(timeOfDay)) {
      throw new TimelineValidationError(`${prefix}.time_of_day invalid: '${timeOfDay}'.`);
    }
    const camera = assertNonEmptyString(rawScene.camera, `${prefix}.camera`);
    if (!ALLOWED_CAMERAS.has(camera)) {
      throw new TimelineValidationError(`${prefix}.camera invalid: '${camera}'.`);
    }
    const music = validateOptionalAssetKey(rawScene.music, `${prefix}.music`);

    if (!Array.isArray(rawScene.sfx)) {
      throw new TimelineValidationError(`${prefix}.sfx must be an array.`);
    }
    const sfx = rawScene.sfx.map((item, idx) =>
      validateRelativeAssetKey(item, `${prefix}.sfx[${idx}]`),
    );

    if (!Array.isArray(rawScene.characters)) {
      throw new TimelineValidationError(`${prefix}.characters must be an array.`);
    }
    const characters = rawScene.characters.map((ch, idx) => validateCharacter(ch, id, idx));

    if (!Array.isArray(rawScene.lines) || rawScene.lines.length === 0) {
      throw new TimelineValidationError(`${prefix}.lines must be a non-empty array.`);
    }
    const lines: TimelineLine[] = [];
    let prevLineEnd = 0;
    for (let lIdx = 0; lIdx < rawScene.lines.length; lIdx += 1) {
      const line = validateLine(rawScene.lines[lIdx], id, lIdx, durationFrames);
      if (line.start_frame < prevLineEnd) {
        throw new TimelineValidationError(
          `${prefix}.lines[${lIdx}] start_frame (${line.start_frame}) overlaps previous end (${prevLineEnd}).`,
        );
      }
      prevLineEnd = line.end_frame;
      lines.push(line);
    }

    scenes.push({
      id,
      start_frame: startFrame,
      end_frame: endFrame,
      duration_frames: durationFrames,
      background,
      time_of_day: timeOfDay as TimeOfDay,
      camera: camera as CameraType,
      music,
      sfx,
      characters,
      lines,
    });
  }

  if (totalFrames !== expectedGlobalStart) {
    throw new TimelineValidationError(
      `total_frames (${totalFrames}) must equal sum of scene frames (${expectedGlobalStart}).`,
    );
  }

  return {
    version: "1.0",
    fps: raw.fps as AllowedFps,
    width,
    height,
    total_frames: totalFrames,
    source_hash: sourceHash,
    scenes,
  };
}

export function getTimelineScene(timeline: TimelineDocument, sceneId: number): TimelineScene {
  const found = timeline.scenes.find((scene) => scene.id === sceneId);
  if (!found) {
    throw new TimelineValidationError(`Scene id ${sceneId} not found in timeline.`);
  }
  return found;
}

export function resolveQualityDimensions(
  timeline: Pick<TimelineDocument, "width" | "height">,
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
