import React from "react";
import { AbsoluteFill, Img } from "remotion";
import type { AssetResolver } from "../lib/assets.ts";

export interface BackgroundProps {
  backgroundKey: string;
  resolveAsset: AssetResolver;
}

export const Background: React.FC<BackgroundProps> = ({ backgroundKey, resolveAsset }) => {
  return (
    <AbsoluteFill>
      <Img
        src={resolveAsset(backgroundKey)}
        style={{
          width: "100%",
          height: "100%",
          objectFit: "cover",
          display: "block",
        }}
      />
    </AbsoluteFill>
  );
};
