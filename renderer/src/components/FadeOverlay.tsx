import React from "react";
import { AbsoluteFill, useCurrentFrame } from "remotion";
import { getFadeBlackOpacity } from "../lib/animation.ts";

export interface FadeOverlayProps {
  startPadFrames: number;
  endPadFrames: number;
  sceneDurationFrames: number;
}

export const FadeOverlay: React.FC<FadeOverlayProps> = ({
  startPadFrames,
  endPadFrames,
  sceneDurationFrames,
}) => {
  const frame = useCurrentFrame();
  const opacity = getFadeBlackOpacity(
    frame,
    startPadFrames,
    endPadFrames,
    sceneDurationFrames,
  );
  if (opacity <= 0) {
    return null;
  }
  return (
    <AbsoluteFill
      style={{
        backgroundColor: "#000000",
        opacity,
        pointerEvents: "none",
      }}
    />
  );
};
