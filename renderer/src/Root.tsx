import React from "react";
import { Composition, type CalculateMetadataFunction } from "remotion";
import { EmptyComposition } from "./compositions/EmptyComposition.tsx";
import {
  SceneComposition,
  type SceneCompositionProps,
} from "./compositions/SceneComposition.tsx";
import {
  getTimelineScene,
  resolveQualityDimensions,
  validateTimelineDocument,
  type TimelineDocument,
} from "./lib/timeline.ts";

const DEFAULT_TIMELINE: TimelineDocument = {
  version: "1.0",
  fps: 30,
  width: 1920,
  height: 1080,
  total_frames: 60,
  source_hash: "0".repeat(64),
  scenes: [
    {
      id: 1,
      start_frame: 0,
      end_frame: 60,
      duration_frames: 60,
      background: "backgrounds/village_road_day.png",
      time_of_day: "day",
      camera: "static",
      music: null,
      sfx: [],
      characters: [],
      lines: [
        {
          speaker: "narrator",
          emotion: "neutral",
          action: null,
          emotion_expression_path: null,
          action_pose_path: null,
          subtitle: "StoryToon",
          audio_path: `audio/${"0".repeat(64)}.wav`,
          duration_sec: 1.0,
          start_frame: 15,
          end_frame: 45,
          duration_frames: 30,
        },
      ],
    },
  ],
};

const calculateSceneMetadata: CalculateMetadataFunction<SceneCompositionProps> = ({
  props,
}) => {
  const validated = validateTimelineDocument(props.timeline);
  const scene = getTimelineScene(validated, props.sceneId);
  const quality = props.quality ?? "draft";
  const dims = resolveQualityDimensions(validated, quality);

  return {
    durationInFrames: scene.duration_frames,
    fps: validated.fps,
    width: dims.width,
    height: dims.height,
    props: {
      ...props,
      timeline: validated,
      quality,
    },
  };
};

export const RemotionRoot: React.FC = () => {
  return (
    <>
      <Composition
        id="EmptyComposition"
        component={EmptyComposition}
        durationInFrames={90}
        fps={30}
        width={1920}
        height={1080}
      />
      <Composition
        id="SceneComposition"
        component={SceneComposition}
        calculateMetadata={calculateSceneMetadata}
        defaultProps={{
          timeline: DEFAULT_TIMELINE,
          sceneId: 1,
          quality: "draft",
          subtitles: false,
          watermark: false,
          noMusic: false,
          noSfx: false,
        }}
      />
    </>
  );
};
