import React from "react";
import { useVideoConfig } from "remotion";
import { ANIMATION_CONFIG } from "../config/animation.ts";
import type { TimelineLine } from "../lib/timeline.ts";

export interface SubtitleProps {
  activeLine: TimelineLine | null;
  visible: boolean;
}

export const Subtitle: React.FC<SubtitleProps> = ({ activeLine, visible }) => {
  const { height } = useVideoConfig();
  if (!visible || activeLine === null) {
    return null;
  }

  const uiScale = height / 1080;
  const cfg = ANIMATION_CONFIG.subtitle;

  return (
    <div
      style={{
        position: "absolute",
        left: 0,
        right: 0,
        bottom: Math.round(cfg.bottomOffsetPx * uiScale),
        display: "flex",
        justifyContent: "center",
        paddingLeft: "6%",
        paddingRight: "6%",
        pointerEvents: "none",
      }}
    >
      <div
        style={{
          maxWidth: `${cfg.maxWidthPercent}%`,
          backgroundColor: cfg.backgroundColor,
          color: cfg.textColor,
          fontFamily: ANIMATION_CONFIG.fonts.fallbackStack,
          fontWeight: 700,
          fontSize: Math.round(cfg.fontSizePx * uiScale),
          lineHeight: cfg.lineHeight,
          padding: `${Math.round(cfg.paddingY * uiScale)}px ${Math.round(cfg.paddingX * uiScale)}px`,
          borderRadius: Math.round(cfg.borderRadiusPx * uiScale),
          textAlign: "center",
          textShadow: "0 2px 6px rgba(0, 0, 0, 0.75)",
        }}
      >
        {activeLine.subtitle}
      </div>
    </div>
  );
};
