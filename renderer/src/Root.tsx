import React from "react";
import { Composition } from "remotion";
import { EmptyComposition } from "./compositions/EmptyComposition";

export const RemotionRoot: React.FC = () => {
  return (
    <Composition
      id="EmptyComposition"
      component={EmptyComposition}
      durationInFrames={90}
      fps={30}
      width={1920}
      height={1080}
    />
  );
};
