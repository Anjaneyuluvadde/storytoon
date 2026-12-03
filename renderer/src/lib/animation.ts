import { interpolate } from "remotion";
import { ANIMATION_CONFIG } from "../config/animation.ts";
import type { CameraType, TimelineCharacter, TimelineLine } from "./timeline.ts";

export interface CameraTransform {
  scale: number;
  translateXPercent: number;
  translateYPercent: number;
}

export type MouthState = "open" | "closed" | "none";

export interface CharacterFrameState {
  isSpeaking: boolean;
  mouthState: MouthState;
  bobY: number;
  breathingScale: number;
  breathingY: number;
  posePath: string;
  expressionPath: string;
}

export function hashSeed(value: string): number {
  let hash = 2166136261;
  for (let idx = 0; idx < value.length; idx += 1) {
    hash ^= value.charCodeAt(idx);
    hash = Math.imul(hash, 16777619);
  }
  return hash >>> 0;
}

export function getCameraTransform(
  camera: CameraType,
  frame: number,
  durationInFrames: number,
  config = ANIMATION_CONFIG.camera,
): CameraTransform {
  const maxFrame = Math.max(1, durationInFrames - 1);
  const clampedFrame = Math.min(maxFrame, Math.max(0, frame));

  switch (camera) {
    case "static":
      return {
        scale: config.baseScale,
        translateXPercent: 0,
        translateYPercent: 0,
      };
    case "slow_zoom_in": {
      const scale = interpolate(
        clampedFrame,
        [0, maxFrame],
        [config.baseScale, config.zoomInEndScale],
        { extrapolateLeft: "clamp", extrapolateRight: "clamp" },
      );
      return { scale, translateXPercent: 0, translateYPercent: 0 };
    }
    case "slow_zoom_out": {
      const scale = interpolate(
        clampedFrame,
        [0, maxFrame],
        [config.zoomOutStartScale, config.zoomOutEndScale],
        { extrapolateLeft: "clamp", extrapolateRight: "clamp" },
      );
      return { scale, translateXPercent: 0, translateYPercent: 0 };
    }
    case "pan_left": {
      const translateXPercent = interpolate(
        clampedFrame,
        [0, maxFrame],
        [config.panTravelPercent, -config.panTravelPercent],
        { extrapolateLeft: "clamp", extrapolateRight: "clamp" },
      );
      return {
        scale: config.baseScale,
        translateXPercent,
        translateYPercent: 0,
      };
    }
    case "pan_right": {
      const translateXPercent = interpolate(
        clampedFrame,
        [0, maxFrame],
        [-config.panTravelPercent, config.panTravelPercent],
        { extrapolateLeft: "clamp", extrapolateRight: "clamp" },
      );
      return {
        scale: config.baseScale,
        translateXPercent,
        translateYPercent: 0,
      };
    }
  }
}

export function getBreathingTransform(
  frame: number,
  fps: number,
  characterId: string,
  config = ANIMATION_CONFIG.idleBreathing,
): { scale: number; yOffsetPx: number } {
  const phaseOffset = (hashSeed(characterId) % 360) * (Math.PI / 180);
  const cycleFrames = Math.max(1, fps * config.cycleSeconds);
  const angle = (2 * Math.PI * frame) / cycleFrames + phaseOffset;
  const wave = Math.sin(angle);
  return {
    scale: 1 + config.scaleAmplitude * wave,
    yOffsetPx: config.yAmplitudePx * wave,
  };
}

export function getActiveDialogueLine(
  lines: readonly TimelineLine[],
  frame: number,
): TimelineLine | null {
  for (const line of lines) {
    if (frame >= line.start_frame && frame < line.end_frame) {
      return line;
    }
  }
  return null;
}

export function getMouthStateForFrame(
  character: TimelineCharacter,
  activeLine: TimelineLine | null,
  frame: number,
  mouthSwapFrames = ANIMATION_CONFIG.talking.mouthSwapFrames,
): MouthState {
  const hasMouthLayers = character.mouth_open_path !== null && character.mouth_closed_path !== null;
  if (!hasMouthLayers) {
    return "none";
  }
  if (
    activeLine === null ||
    activeLine.speaker !== character.id ||
    frame < activeLine.start_frame ||
    frame >= activeLine.end_frame
  ) {
    return "closed";
  }
  const localFrame = frame - activeLine.start_frame;
  const bucket = Math.floor(localFrame / Math.max(1, mouthSwapFrames));
  return bucket % 2 === 0 ? "open" : "closed";
}

export function getCharacterFrameState(
  character: TimelineCharacter,
  activeLine: TimelineLine | null,
  frame: number,
  fps: number,
  config = ANIMATION_CONFIG,
): CharacterFrameState {
  const breathing = getBreathingTransform(frame, fps, character.id, config.idleBreathing);
  const isSpeaking =
    activeLine !== null &&
    activeLine.speaker === character.id &&
    frame >= activeLine.start_frame &&
    frame < activeLine.end_frame;

  const mouthState = getMouthStateForFrame(
    character,
    activeLine,
    frame,
    config.talking.mouthSwapFrames,
  );

  if (!isSpeaking || activeLine === null) {
    return {
      isSpeaking: false,
      mouthState,
      bobY: 0,
      breathingScale: breathing.scale,
      breathingY: breathing.yOffsetPx,
      posePath: character.pose_path,
      expressionPath: character.expression_path,
    };
  }

  const localFrame = frame - activeLine.start_frame;
  const bobAngle = (2 * Math.PI * localFrame) / Math.max(1, config.talking.bobCycleFrames);
  const bobY = -Math.abs(Math.sin(bobAngle)) * config.talking.bobAmplitudePx;

  return {
    isSpeaking: true,
    mouthState,
    bobY,
    breathingScale: breathing.scale,
    breathingY: breathing.yOffsetPx,
    posePath: activeLine.action_pose_path ?? character.pose_path,
    expressionPath: activeLine.emotion_expression_path ?? character.expression_path,
  };
}

export function getFadeBlackOpacity(
  frame: number,
  startPadFrames: number,
  endPadFrames: number,
  sceneDurationFrames: number,
): number {
  const fadeInEnd = Math.max(0, Math.min(startPadFrames, sceneDurationFrames));
  const fadeOutStart = Math.max(fadeInEnd, sceneDurationFrames - Math.max(0, endPadFrames));

  if (fadeInEnd > 0 && frame < fadeInEnd) {
    return interpolate(frame, [0, fadeInEnd], [1, 0], {
      extrapolateLeft: "clamp",
      extrapolateRight: "clamp",
    });
  }
  if (endPadFrames > 0 && frame >= fadeOutStart) {
    return interpolate(
      frame,
      [fadeOutStart, Math.max(fadeOutStart + 1, sceneDurationFrames - 1)],
      [0, 1],
      {
        extrapolateLeft: "clamp",
        extrapolateRight: "clamp",
      },
    );
  }
  return 0;
}

export function getMusicVolumeAtFrame(
  frame: number,
  startPadFrames: number,
  endPadFrames: number,
  sceneDurationFrames: number,
  baseVolume = ANIMATION_CONFIG.audio.musicVolume,
): number {
  const fadeBlack = getFadeBlackOpacity(frame, startPadFrames, endPadFrames, sceneDurationFrames);
  return Math.max(0, Math.min(1, baseVolume * (1 - fadeBlack)));
}
