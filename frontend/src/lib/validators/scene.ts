import type { TimelineCharacter, TimelineDocument, TimelineLine } from "@renderer-shared/shared.ts";
import {
  getMaxScriptWords,
  MAX_CHARACTERS_PER_SCENE,
  NARRATOR_SPEAKER,
  PREVIEW_FPS,
  PREVIEW_HEIGHT,
  PREVIEW_WIDTH,
} from "../config";
import type {
  AssetCatalog,
  CameraPreset,
  Emotion,
  Position,
  SceneDocumentData,
  SceneItem,
  TimeOfDay,
  TimelineDocumentSchema,
} from "../api/types";

export const ALLOWED_POSITIONS: readonly Position[] = ["left", "center", "right"];
export const ALLOWED_CAMERAS: readonly CameraPreset[] = [
  "static",
  "slow_zoom_in",
  "slow_zoom_out",
  "pan_left",
  "pan_right",
];
export const ALLOWED_TIME_OF_DAY: readonly TimeOfDay[] = ["day", "evening", "night", "indoor"];
export const ALLOWED_EMOTIONS: readonly Emotion[] = [
  "neutral",
  "happy",
  "angry",
  "sad",
  "surprised",
];

const START_PAD_FRAMES = 15; // 0.5s @ 30fps
const LINE_GAP_FRAMES = 12; // 0.4s @ 30fps
const END_PAD_FRAMES = 21; // 0.7s @ 30fps
const SILENT_SENTINEL_AUDIO = `audio/${"0".repeat(64)}.wav`;

export interface ScriptValidationResult {
  wordCount: number;
  maxWords: number;
  estimatedSeconds: number;
  estimatedMinutesLabel: string;
  valid: boolean;
  error: string | null;
}

export function countWords(text: string): number {
  const trimmed = text.trim();
  if (!trimmed) {
    return 0;
  }
  return trimmed.split(/\s+/).length;
}

export function validateScriptText(
  script: string,
  maxWords: number = getMaxScriptWords(),
): ScriptValidationResult {
  const wordCount = countWords(script);
  // Roughly ~130 words per minute spoken storytelling pace.
  const estimatedSeconds = wordCount === 0 ? 0 : Math.max(2, Math.round((wordCount / 130) * 60));
  const mins = Math.floor(estimatedSeconds / 60);
  const secs = estimatedSeconds % 60;
  const estimatedMinutesLabel =
    estimatedSeconds === 0 ? "0 sec" : mins > 0 ? `~${mins} min ${secs} sec` : `~${secs} sec`;

  if (wordCount === 0) {
    return {
      wordCount,
      maxWords,
      estimatedSeconds,
      estimatedMinutesLabel,
      valid: false,
      error: "Script cannot be empty.",
    };
  }
  if (wordCount > maxWords) {
    return {
      wordCount,
      maxWords,
      estimatedSeconds,
      estimatedMinutesLabel,
      valid: false,
      error: `Script has ${wordCount.toLocaleString()} words, exceeding limit of ${maxWords.toLocaleString()}.`,
    };
  }
  return {
    wordCount,
    maxWords,
    estimatedSeconds,
    estimatedMinutesLabel,
    valid: true,
    error: null,
  };
}

export function extractPoseNameFromUrl(url: string): string | null {
  if (!url) {
    return null;
  }
  return url;
}

export function validateSceneDocumentClient(
  doc: SceneDocumentData,
  catalog: AssetCatalog,
): string[] {
  const errors: string[] = [];

  if (!doc.title.trim()) {
    errors.push("Project title must not be empty.");
  }
  if (doc.scenes.length === 0) {
    errors.push("At least one scene is required.");
    return errors;
  }

  const charMap = new Map(catalog.characters.map((c) => [c.id, c]));
  const bgSet = new Set(catalog.backgrounds.map((b) => b.tag));
  const musicSet = new Set(catalog.music.map((m) => m.tag));
  const sfxSet = new Set(catalog.sfx.map((s) => s.tag));
  const seenSceneIds = new Set<number>();

  for (const scene of doc.scenes) {
    const label = `Scene ${scene.id}`;
    if (!Number.isInteger(scene.id) || scene.id < 1) {
      errors.push(`${label}: scene id must be a positive integer.`);
    }
    if (seenSceneIds.has(scene.id)) {
      errors.push(`${label}: duplicate scene id ${scene.id}.`);
    }
    seenSceneIds.add(scene.id);

    if (!bgSet.has(scene.background)) {
      errors.push(`${label} (background): unknown background tag '${scene.background}'.`);
    }
    if (!ALLOWED_TIME_OF_DAY.includes(scene.time_of_day)) {
      errors.push(`${label} (time_of_day): invalid time of day '${scene.time_of_day}'.`);
    }
    if (!ALLOWED_CAMERAS.includes(scene.camera)) {
      errors.push(`${label} (camera): invalid camera preset '${scene.camera}'.`);
    }
    if (scene.music !== null && scene.music !== "" && !musicSet.has(scene.music)) {
      errors.push(`${label} (music): unknown music tag '${scene.music}'.`);
    }
    scene.sfx.forEach((sfxTag, idx) => {
      if (!sfxSet.has(sfxTag)) {
        errors.push(`${label} (sfx[${idx}]): unknown sfx tag '${sfxTag}'.`);
      }
    });

    if (scene.characters.length > MAX_CHARACTERS_PER_SCENE) {
      errors.push(
        `${label} (characters): has ${scene.characters.length} characters; max allowed is ${MAX_CHARACTERS_PER_SCENE}.`,
      );
    }

    const sceneCharIds = new Set<string>();
    scene.characters.forEach((ch, idx) => {
      if (sceneCharIds.has(ch.id)) {
        errors.push(`${label} (characters[${idx}]): duplicate character '${ch.id}'.`);
      }
      sceneCharIds.add(ch.id);

      if (!ALLOWED_POSITIONS.includes(ch.position)) {
        errors.push(`${label} (characters[${idx}].position): invalid position '${ch.position}'.`);
      }
      const manifest = charMap.get(ch.id);
      if (!manifest) {
        errors.push(`${label} (characters[${idx}].id): unknown character '${ch.id}'.`);
        return;
      }
      if (!(ch.pose in manifest.poses)) {
        errors.push(
          `${label} (characters[${idx}].pose): unknown pose '${ch.pose}' for '${ch.id}'.`,
        );
      }
      if (!(ch.expression in manifest.expressions)) {
        errors.push(
          `${label} (characters[${idx}].expression): unknown expression '${ch.expression}' for '${ch.id}'.`,
        );
      }
    });

    if (scene.dialogue.length === 0) {
      errors.push(`${label} (dialogue): scene must contain at least one dialogue line.`);
      continue;
    }

    scene.dialogue.forEach((line, idx) => {
      if (!line.text.trim()) {
        errors.push(`${label} (dialogue[${idx}].text): dialogue text must not be empty.`);
      }
      if (!ALLOWED_EMOTIONS.includes(line.emotion)) {
        errors.push(`${label} (dialogue[${idx}].emotion): invalid emotion '${line.emotion}'.`);
      }
      if (line.speaker === NARRATOR_SPEAKER) {
        return;
      }
      if (!sceneCharIds.has(line.speaker)) {
        errors.push(
          `${label} (dialogue[${idx}].speaker): speaker '${line.speaker}' must be present in scene characters (or 'narrator').`,
        );
      }
      if (line.action !== null && line.action !== "") {
        const speakerManifest = charMap.get(line.speaker);
        if (speakerManifest && !(line.action in speakerManifest.poses)) {
          errors.push(
            `${label} (dialogue[${idx}].action): unknown action pose '${line.action}' for '${line.speaker}'.`,
          );
        }
      }
    });
  }

  return errors;
}

function toAssetsRelativeKey(mediaUrl: string): string {
  const prefix = "/media/assets/";
  if (mediaUrl.startsWith(prefix)) {
    return mediaUrl.slice(prefix.length);
  }
  return mediaUrl;
}

export function estimateLineDurationSec(lineText: string): number {
  const words = countWords(lineText);
  return Math.max(1.2, Number((words / 2.2).toFixed(2)));
}

export function buildPreviewTimelineForScene(params: {
  scene: SceneItem;
  catalog: AssetCatalog;
  serverTimeline?: TimelineDocumentSchema | null;
  hasUnsavedEdits: boolean;
}): { timeline: TimelineDocument; isEstimatedDuration: boolean; hasVoiceAudio: boolean } {
  const { scene, catalog, serverTimeline, hasUnsavedEdits } = params;

  if (!hasUnsavedEdits && serverTimeline) {
    const serverMatch = serverTimeline.scenes.find((s) => s.id === scene.id);
    if (serverMatch) {
      return {
        timeline: {
          version: "1.0",
          fps: serverTimeline.fps as TimelineDocument["fps"],
          width: serverTimeline.width,
          height: serverTimeline.height,
          total_frames: serverMatch.duration_frames,
          source_hash: serverTimeline.source_hash,
          scenes: [
            {
              ...serverMatch,
              start_frame: 0,
              end_frame: serverMatch.duration_frames,
              time_of_day:
                serverMatch.time_of_day as TimelineDocument["scenes"][number]["time_of_day"],
              camera: serverMatch.camera as TimelineDocument["scenes"][number]["camera"],
              music: serverMatch.music ?? null,
              sfx: serverMatch.sfx ?? [],
              characters: (serverMatch.characters ?? []).map((c) => ({
                ...c,
                position: c.position as Position,
                mouth_open_path: c.mouth_open_path ?? null,
                mouth_closed_path: c.mouth_closed_path ?? null,
              })),
              lines: (serverMatch.lines ?? []).map((l) => ({
                ...l,
                emotion: l.emotion as Emotion,
                action: l.action ?? null,
                emotion_expression_path: l.emotion_expression_path ?? null,
                action_pose_path: l.action_pose_path ?? null,
              })),
            },
          ],
        },
        isEstimatedDuration: false,
        hasVoiceAudio: true,
      };
    }
  }

  const charLookup = new Map(catalog.characters.map((c) => [c.id, c]));
  const bgLookup = new Map(catalog.backgrounds.map((b) => [b.tag, b]));
  const musicLookup = new Map(catalog.music.map((m) => [m.tag, m]));
  const sfxLookup = new Map(catalog.sfx.map((s) => [s.tag, s]));

  const timelineCharacters: TimelineCharacter[] = scene.characters.map((ch) => {
    const manifest = charLookup.get(ch.id);
    const poseUrl = manifest?.poses[ch.pose] ?? manifest?.poses[manifest.default_pose] ?? "";
    const exprUrl =
      manifest?.expressions[ch.expression] ??
      manifest?.expressions["neutral"] ??
      Object.values(manifest?.expressions ?? {})[0] ??
      "";
    return {
      id: ch.id,
      position: ch.position,
      pose: ch.pose,
      expression: ch.expression,
      pose_path: toAssetsRelativeKey(poseUrl),
      expression_path: toAssetsRelativeKey(exprUrl),
      mouth_open_path: manifest?.mouth_open ? toAssetsRelativeKey(manifest.mouth_open) : null,
      mouth_closed_path: manifest?.mouth_closed ? toAssetsRelativeKey(manifest.mouth_closed) : null,
    };
  });

  let cursor = START_PAD_FRAMES;
  let anyEstimated = false;
  let anyAudio = false;

  const lines: TimelineLine[] = scene.dialogue.map((line, idx) => {
    const speakerManifest = charLookup.get(line.speaker);
    const durationSec =
      typeof line.duration_sec === "number" && line.duration_sec > 0
        ? line.duration_sec
        : (() => {
            anyEstimated = true;
            return estimateLineDurationSec(line.text);
          })();
    const durationFrames = Math.max(1, Math.ceil(durationSec * PREVIEW_FPS - 1e-9));
    const startFrame = cursor;
    const endFrame = startFrame + durationFrames;
    cursor = endFrame + (idx < scene.dialogue.length - 1 ? LINE_GAP_FRAMES : 0);

    const hasRealAudio =
      typeof line.audio_path === "string" && /^audio\/[0-9a-f]{64}\.wav$/.test(line.audio_path);
    if (hasRealAudio) {
      anyAudio = true;
    }

    const exprUrl = speakerManifest
      ? (speakerManifest.expressions[line.emotion] ??
        speakerManifest.expressions["neutral"] ??
        null)
      : null;
    const actionUrl =
      speakerManifest && line.action ? (speakerManifest.poses[line.action] ?? null) : null;

    return {
      speaker: line.speaker,
      emotion: line.emotion,
      action: line.action,
      emotion_expression_path: exprUrl ? toAssetsRelativeKey(exprUrl) : null,
      action_pose_path: actionUrl ? toAssetsRelativeKey(actionUrl) : null,
      subtitle: line.text.trim() || " ",
      audio_path: hasRealAudio ? (line.audio_path as string) : SILENT_SENTINEL_AUDIO,
      duration_sec: durationSec,
      start_frame: startFrame,
      end_frame: endFrame,
      duration_frames: durationFrames,
    };
  });

  const totalFrames = Math.max(START_PAD_FRAMES + END_PAD_FRAMES, cursor + END_PAD_FRAMES);
  const bgUrl = bgLookup.get(scene.background)?.url ?? `backgrounds/${scene.background}.png`;
  const musicUrl =
    scene.music && musicLookup.get(scene.music)
      ? toAssetsRelativeKey(musicLookup.get(scene.music)!.url)
      : null;
  const sfxPaths = scene.sfx
    .map((tag) => sfxLookup.get(tag)?.url)
    .filter((u): u is string => Boolean(u))
    .map(toAssetsRelativeKey);

  return {
    timeline: {
      version: "1.0",
      fps: PREVIEW_FPS,
      width: PREVIEW_WIDTH,
      height: PREVIEW_HEIGHT,
      total_frames: totalFrames,
      source_hash: "0".repeat(64),
      scenes: [
        {
          id: scene.id,
          start_frame: 0,
          end_frame: totalFrames,
          duration_frames: totalFrames,
          background: toAssetsRelativeKey(bgUrl),
          time_of_day: scene.time_of_day,
          camera: scene.camera,
          music: musicUrl,
          sfx: sfxPaths,
          characters: timelineCharacters,
          lines,
        },
      ],
    },
    isEstimatedDuration: anyEstimated || hasUnsavedEdits,
    hasVoiceAudio: anyAudio,
  };
}

export function createPreviewAssetResolver(
  projectId: string,
  audioUrls: Readonly<Record<string, string>>,
  allowVoiceAudio: boolean,
): (key: string) => string {
  return (key: string) => {
    if (key.startsWith("fonts/")) {
      return "";
    }
    if (key.startsWith("audio/")) {
      if (!allowVoiceAudio || key === SILENT_SENTINEL_AUDIO) {
        return "";
      }
      const mapped = audioUrls[key];
      if (mapped) {
        return `${getMediaOriginPrefix()}${mapped}`;
      }
      const filename = key.split("/", 2)[1] ?? "";
      return `${getMediaOriginPrefix()}/projects/${encodeURIComponent(projectId)}/media/audio/${filename}`;
    }
    return `${getMediaOriginPrefix()}/media/assets/${key}`;
  };
}

function getMediaOriginPrefix(): string {
  const raw = process.env.NEXT_PUBLIC_API_URL?.trim();
  return (raw && raw.length > 0 ? raw : "http://localhost:8000").replace(/\/+$/, "");
}

export interface PngLayerMetric {
  label: string;
  width: number;
  height: number;
  lowestOpaqueRow: number | null;
}

export function validateCharacterUploadMetrics(layers: readonly PngLayerMetric[]): string[] {
  const errors: string[] = [];
  if (layers.length === 0) {
    return ["At least standing pose and neutral expression are required."];
  }
  const ref = layers[0]!;
  for (const item of layers) {
    if (item.width !== ref.width || item.height !== ref.height) {
      errors.push(
        `${item.label} dimensions (${item.width}x${item.height}) must match ${ref.label} (${ref.width}x${ref.height}).`,
      );
    }
    if (item.lowestOpaqueRow === null) {
      errors.push(`${item.label} appears completely transparent.`);
    } else if (
      ref.lowestOpaqueRow !== null &&
      Math.abs(item.lowestOpaqueRow - ref.lowestOpaqueRow) > 2
    ) {
      errors.push(
        `${item.label} foot anchor row ${item.lowestOpaqueRow} differs from ${ref.label} (${ref.lowestOpaqueRow}) by > 2px.`,
      );
    }
  }
  return errors;
}

export const FOOT_ANCHOR_TOLERANCE_PX = 2;
