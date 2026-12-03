import React from "react";
import { Img, useCurrentFrame, useVideoConfig } from "remotion";
import { getCharacterFrameState } from "../lib/animation.ts";
import type { AssetResolver } from "../lib/assets.ts";
import type { Position, TimelineCharacter, TimelineLine } from "../lib/timeline.ts";

export interface CharacterProps {
  character: TimelineCharacter;
  activeLine: TimelineLine | null;
  resolveAsset: AssetResolver;
}

const SLOT_LEFT_PERCENT: Record<Position, string> = {
  left: "24%",
  center: "50%",
  right: "76%",
};

export const Character: React.FC<CharacterProps> = ({
  character,
  activeLine,
  resolveAsset,
}) => {
  const frame = useCurrentFrame();
  const { fps, height } = useVideoConfig();
  const uiScale = height / 1080;

  const state = getCharacterFrameState(character, activeLine, frame, fps);
  const charHeight = Math.round(height * 0.56);
  const charWidth = Math.round(charHeight * (256 / 384));

  const mouthKey =
    state.mouthState === "open"
      ? character.mouth_open_path
      : state.mouthState === "closed"
        ? character.mouth_closed_path
        : null;

  const translateYPx = (state.breathingY + state.bobY) * uiScale;

  return (
    <div
      style={{
        position: "absolute",
        left: SLOT_LEFT_PERCENT[character.position],
        bottom: "6%",
        width: charWidth,
        height: charHeight,
        transform: `translate(-50%, ${translateYPx}px) scale(${state.breathingScale})`,
        transformOrigin: "50% 100%",
        pointerEvents: "none",
      }}
    >
      <Img
        src={resolveAsset(state.posePath)}
        style={{
          position: "absolute",
          inset: 0,
          width: "100%",
          height: "100%",
          objectFit: "contain",
        }}
      />
      <Img
        src={resolveAsset(state.expressionPath)}
        style={{
          position: "absolute",
          inset: 0,
          width: "100%",
          height: "100%",
          objectFit: "contain",
        }}
      />
      {mouthKey !== null ? (
        <Img
          src={resolveAsset(mouthKey)}
          style={{
            position: "absolute",
            inset: 0,
            width: "100%",
            height: "100%",
            objectFit: "contain",
          }}
        />
      ) : null}
    </div>
  );
};
