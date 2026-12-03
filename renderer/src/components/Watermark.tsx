import React from "react";
import { Img, useVideoConfig } from "remotion";
import { ANIMATION_CONFIG } from "../config/animation.ts";
import type { AssetResolver } from "../lib/assets.ts";

export interface WatermarkProps {
  visible: boolean;
  text?: string;
  logoPath?: string | null;
  resolveAsset: AssetResolver;
}

export const Watermark: React.FC<WatermarkProps> = ({
  visible,
  text = ANIMATION_CONFIG.watermark.defaultText,
  logoPath = ANIMATION_CONFIG.watermark.logoPath,
  resolveAsset,
}) => {
  const { height } = useVideoConfig();
  if (!visible) {
    return null;
  }

  const uiScale = height / 1080;
  const cfg = ANIMATION_CONFIG.watermark;

  return (
    <div
      style={{
        position: "absolute",
        top: Math.round(cfg.topOffsetPx * uiScale),
        right: Math.round(cfg.rightOffsetPx * uiScale),
        display: "flex",
        alignItems: "center",
        gap: Math.round(10 * uiScale),
        opacity: cfg.opacity,
        pointerEvents: "none",
      }}
    >
      {logoPath ? (
        <Img
          src={resolveAsset(logoPath)}
          style={{
            height: Math.round(32 * uiScale),
            width: "auto",
            objectFit: "contain",
          }}
        />
      ) : null}
      <span
        style={{
          fontFamily: ANIMATION_CONFIG.fonts.fallbackStack,
          fontWeight: 700,
          fontSize: Math.round(cfg.fontSizePx * uiScale),
          color: "#f8fafc",
          letterSpacing: "0.02em",
          textShadow: "0 2px 8px rgba(0, 0, 0, 0.85)",
        }}
      >
        {text}
      </span>
    </div>
  );
};
