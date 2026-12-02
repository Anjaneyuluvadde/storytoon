import React from "react";
import { AbsoluteFill } from "remotion";

export const EmptyComposition: React.FC = () => {
  return (
    <AbsoluteFill
      style={{
        backgroundColor: "#0f172a",
        color: "#f8fafc",
        alignItems: "center",
        justifyContent: "center",
        fontFamily: "sans-serif",
        fontSize: 48,
      }}
    >
      StoryToon Renderer Ready
    </AbsoluteFill>
  );
};
