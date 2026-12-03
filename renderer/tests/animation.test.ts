import assert from "node:assert/strict";
import { test } from "node:test";
import { ANIMATION_CONFIG } from "../src/config/animation.ts";
import {
  getActiveDialogueLine,
  getBreathingTransform,
  getCameraTransform,
  getCharacterFrameState,
  getFadeBlackOpacity,
  getMouthStateForFrame,
  getMusicVolumeAtFrame,
} from "../src/lib/animation.ts";
import type { TimelineCharacter, TimelineLine } from "../src/lib/timeline.ts";

const RAMU: TimelineCharacter = {
  id: "ramu",
  position: "left",
  pose: "standing",
  expression: "neutral",
  pose_path: "characters/ramu/poses/standing.png",
  expression_path: "characters/ramu/expressions/neutral.png",
  mouth_open_path: "characters/ramu/expressions/mouth_open.png",
  mouth_closed_path: "characters/ramu/expressions/mouth_closed.png",
};

const SITA_NO_MOUTH: TimelineCharacter = {
  id: "sita",
  position: "right",
  pose: "back_view",
  expression: "neutral",
  pose_path: "characters/sita/poses/back_view.png",
  expression_path: "characters/sita/expressions/neutral.png",
  mouth_open_path: null,
  mouth_closed_path: null,
};

const LINES: TimelineLine[] = [
  {
    speaker: "narrator",
    emotion: "neutral",
    action: null,
    emotion_expression_path: null,
    action_pose_path: null,
    subtitle: "Narration",
    audio_path: `audio/${"1".repeat(64)}.wav`,
    duration_sec: 1.0,
    start_frame: 15,
    end_frame: 45,
    duration_frames: 30,
  },
  {
    speaker: "ramu",
    emotion: "happy",
    action: "pointing",
    emotion_expression_path: "characters/ramu/expressions/happy.png",
    action_pose_path: "characters/ramu/poses/pointing.png",
    subtitle: "Hello!",
    audio_path: `audio/${"2".repeat(64)}.wav`,
    duration_sec: 1.0,
    start_frame: 57,
    end_frame: 87,
    duration_frames: 30,
  },
];

test("camera transforms cover static, zoom, and pan at first/middle/last frames", () => {
  const dur = 101;
  const staticStart = getCameraTransform("static", 0, dur);
  const staticEnd = getCameraTransform("static", 100, dur);
  assert.equal(staticStart.scale, ANIMATION_CONFIG.camera.baseScale);
  assert.deepEqual(staticStart, staticEnd);

  const zoomIn0 = getCameraTransform("slow_zoom_in", 0, dur);
  const zoomInMid = getCameraTransform("slow_zoom_in", 50, dur);
  const zoomInEnd = getCameraTransform("slow_zoom_in", 100, dur);
  assert.equal(zoomIn0.scale, ANIMATION_CONFIG.camera.baseScale);
  assert.ok(zoomInMid.scale > zoomIn0.scale && zoomInMid.scale < zoomInEnd.scale);
  assert.equal(zoomInEnd.scale, ANIMATION_CONFIG.camera.zoomInEndScale);

  const zoomOut0 = getCameraTransform("slow_zoom_out", 0, dur);
  const zoomOutEnd = getCameraTransform("slow_zoom_out", 100, dur);
  assert.ok(zoomOut0.scale > zoomOutEnd.scale);
  assert.ok(zoomOutEnd.scale >= 1.08);

  const panLeft0 = getCameraTransform("pan_left", 0, dur);
  const panLeftMid = getCameraTransform("pan_left", 50, dur);
  const panLeftEnd = getCameraTransform("pan_left", 100, dur);
  assert.ok(panLeft0.scale >= 1.08);
  assert.ok(panLeft0.translateXPercent > panLeftMid.translateXPercent);
  assert.ok(panLeftMid.translateXPercent > panLeftEnd.translateXPercent);

  const panRight0 = getCameraTransform("pan_right", 0, dur);
  const panRightEnd = getCameraTransform("pan_right", 100, dur);
  assert.ok(panRight0.translateXPercent < panRightEnd.translateXPercent);
});

test("breathing bounds remain small and deterministic", () => {
  for (let f = 0; f < 200; f += 1) {
    const b = getBreathingTransform(f, 30, "ramu");
    assert.ok(
      b.scale >= 1 - ANIMATION_CONFIG.idleBreathing.scaleAmplitude - 1e-9 &&
        b.scale <= 1 + ANIMATION_CONFIG.idleBreathing.scaleAmplitude + 1e-9,
    );
    assert.ok(
      b.yOffsetPx >= -ANIMATION_CONFIG.idleBreathing.yAmplitudePx - 1e-9 &&
        b.yOffsetPx <= ANIMATION_CONFIG.idleBreathing.yAmplitudePx + 1e-9,
    );
  }
  assert.deepEqual(getBreathingTransform(42, 30, "ramu"), getBreathingTransform(42, 30, "ramu"));
});

test("mouth state, speaker-only animation, and narrator behavior are deterministic", () => {
  // During narrator line (frame 20), nobody talks
  const narratorLine = getActiveDialogueLine(LINES, 20);
  assert.equal(narratorLine?.speaker, "narrator");
  const ramuDuringNarration = getCharacterFrameState(RAMU, narratorLine, 20, 30);
  assert.equal(ramuDuringNarration.isSpeaking, false);
  assert.equal(ramuDuringNarration.mouthState, "closed");
  assert.equal(ramuDuringNarration.bobY, 0);
  assert.equal(ramuDuringNarration.posePath, RAMU.pose_path);

  // Between lines (frame 50), nobody talks
  assert.equal(getActiveDialogueLine(LINES, 50), null);

  // During Ramu's line (57..87), Ramu talks deterministically and swaps mouth every 4 frames
  const ramuLine = getActiveDialogueLine(LINES, 57);
  assert.equal(ramuLine?.speaker, "ramu");
  assert.equal(getMouthStateForFrame(RAMU, ramuLine, 57), "open");
  assert.equal(getMouthStateForFrame(RAMU, ramuLine, 60), "open");
  assert.equal(getMouthStateForFrame(RAMU, ramuLine, 61), "closed");
  assert.equal(getMouthStateForFrame(RAMU, ramuLine, 65), "open");
  assert.equal(
    getMouthStateForFrame(RAMU, ramuLine, 65),
    getMouthStateForFrame(RAMU, ramuLine, 65),
  );

  const ramuTalkState = getCharacterFrameState(RAMU, ramuLine, 60, 30);
  assert.equal(ramuTalkState.isSpeaking, true);
  assert.equal(ramuTalkState.posePath, "characters/ramu/poses/pointing.png");
  assert.equal(ramuTalkState.expressionPath, "characters/ramu/expressions/happy.png");

  // Sita (non-speaker, no mouth layers) stays idle and returns mouthState="none"
  const sitaIdle = getCharacterFrameState(SITA_NO_MOUTH, ramuLine, 60, 30);
  assert.equal(sitaIdle.isSpeaking, false);
  assert.equal(sitaIdle.mouthState, "none");
  assert.equal(sitaIdle.bobY, 0);

  // After Ramu's line (frame 87), Ramu returns to scene pose/expression
  const afterLine = getActiveDialogueLine(LINES, 87);
  assert.equal(afterLine, null);
  const ramuAfter = getCharacterFrameState(RAMU, afterLine, 87, 30);
  assert.equal(ramuAfter.isSpeaking, false);
  assert.equal(ramuAfter.posePath, RAMU.pose_path);
  assert.equal(ramuAfter.expressionPath, RAMU.expression_path);
});

test("fade opacity and music volume envelope align with pad boundaries", () => {
  const startPad = 15;
  const endPad = 21;
  const total = 108;

  assert.equal(getFadeBlackOpacity(0, startPad, endPad, total), 1);
  assert.equal(getFadeBlackOpacity(15, startPad, endPad, total), 0);
  assert.equal(getFadeBlackOpacity(50, startPad, endPad, total), 0);
  assert.equal(getFadeBlackOpacity(total - endPad, startPad, endPad, total), 0);
  assert.equal(getFadeBlackOpacity(total - 1, startPad, endPad, total), 1);

  assert.equal(getMusicVolumeAtFrame(0, startPad, endPad, total), 0);
  assert.equal(
    getMusicVolumeAtFrame(50, startPad, endPad, total),
    ANIMATION_CONFIG.audio.musicVolume,
  );
  assert.equal(getMusicVolumeAtFrame(total - 1, startPad, endPad, total), 0);
});
