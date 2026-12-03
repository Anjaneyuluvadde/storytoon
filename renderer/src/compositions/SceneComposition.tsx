import React, { useEffect, useState } from "react";
import { AbsoluteFill, useCurrentFrame, useDelayRender } from "remotion";
import { AudioTrack } from "../components/AudioTrack.tsx";
import { Background } from "../components/Background.tsx";
import { Character } from "../components/Character.tsx";
import { FadeOverlay } from "../components/FadeOverlay.tsx";
import { Subtitle } from "../components/Subtitle.tsx";
import { Watermark } from "../components/Watermark.tsx";
import { ANIMATION_CONFIG } from "../config/animation.ts";
import { getActiveDialogueLine, getCameraTransform } from "../lib/animation.ts";
import { defaultResolveAsset, type AssetResolver } from "../lib/assets.ts";
import { ensureFontsLoaded } from "../lib/fonts.ts";
import {
  getTimelineScene,
  validateTimelineDocument,
  type RenderQuality,
  type TimelineDocument,
} from "../lib/timeline.ts";

export interface SceneCompositionProps {
  timeline: TimelineDocument;
  sceneId: number;
  quality?: RenderQuality;
  subtitles?: boolean;
  watermark?: boolean;
  noMusic?: boolean;
  noSfx?: boolean;
  watermarkText?: string;
  resolveAsset?: AssetResolver;
  [key: string]: unknown;
}

export const SceneComposition: React.FC<SceneCompositionProps> = ({
  timeline,
  sceneId,
  subtitles = false,
  watermark = false,
  noMusic = false,
  noSfx = false,
  watermarkText = ANIMATION_CONFIG.watermark.defaultText,
  resolveAsset = defaultResolveAsset,
}) => {
  const frame = useCurrentFrame();
  const { delayRender, continueRender, cancelRender } = useDelayRender();
  const needsFonts = subtitles || watermark;
  const [fontHandle] = useState<number | null>(() =>
    needsFonts ? delayRender("Loading Noto Sans Devanagari fonts") : null,
  );

  useEffect(() => {
    if (fontHandle === null) {
      return;
    }
    let cancelled = false;
    ensureFontsLoaded(resolveAsset)
      .then(() => {
        if (!cancelled) {
          continueRender(fontHandle);
        }
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          cancelRender(err instanceof Error ? err : new Error(String(err)));
        }
      });
    return () => {
      cancelled = true;
    };
  }, [fontHandle, resolveAsset, continueRender, cancelRender]);

  const validated = validateTimelineDocument(timeline);
  const scene = getTimelineScene(validated, sceneId);
  const activeLine = getActiveDialogueLine(scene.lines, frame);
  const cameraTransform = getCameraTransform(scene.camera, frame, scene.duration_frames);

  const firstLine = scene.lines[0]!;
  const lastLine = scene.lines[scene.lines.length - 1]!;
  const startPadFrames = firstLine.start_frame;
  const endPadFrames = Math.max(0, scene.duration_frames - lastLine.end_frame);

  return (
    <AbsoluteFill style={{ backgroundColor: "#000000", overflow: "hidden" }}>
      <AbsoluteFill
        style={{
          transform: `scale(${cameraTransform.scale}) translate(${cameraTransform.translateXPercent}%, ${cameraTransform.translateYPercent}%)`,
          transformOrigin: "50% 50%",
        }}
      >
        <Background backgroundKey={scene.background} resolveAsset={resolveAsset} />
        {scene.characters.map((character) => (
          <Character
            key={character.id}
            character={character}
            activeLine={activeLine}
            resolveAsset={resolveAsset}
          />
        ))}
      </AbsoluteFill>

      <AudioTrack
        scene={scene}
        startPadFrames={startPadFrames}
        endPadFrames={endPadFrames}
        noMusic={noMusic}
        noSfx={noSfx}
        resolveAsset={resolveAsset}
      />

      <Subtitle activeLine={activeLine} visible={subtitles} />
      <Watermark
        visible={watermark}
        text={watermarkText}
        logoPath={ANIMATION_CONFIG.watermark.logoPath}
        resolveAsset={resolveAsset}
      />
      <FadeOverlay
        startPadFrames={startPadFrames}
        endPadFrames={endPadFrames}
        sceneDurationFrames={scene.duration_frames}
      />
    </AbsoluteFill>
  );
};
