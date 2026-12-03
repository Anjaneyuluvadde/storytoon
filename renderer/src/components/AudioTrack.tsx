import React from "react";
import { Audio } from "@remotion/media";
import { Sequence } from "remotion";
import { ANIMATION_CONFIG } from "../config/animation.ts";
import { getMusicVolumeAtFrame } from "../lib/animation.ts";
import type { AssetResolver } from "../lib/assets.ts";
import type { TimelineScene } from "../lib/timeline.ts";

export interface AudioTrackProps {
  scene: TimelineScene;
  startPadFrames: number;
  endPadFrames: number;
  noMusic: boolean;
  noSfx: boolean;
  resolveAsset: AssetResolver;
}

export const AudioTrack: React.FC<AudioTrackProps> = ({
  scene,
  startPadFrames,
  endPadFrames,
  noMusic,
  noSfx,
  resolveAsset,
}) => {
  return (
    <>
      {scene.lines.map((line, idx) => (
        <Sequence
          key={`${scene.id}-line-${idx}`}
          from={line.start_frame}
          durationInFrames={line.duration_frames}
        >
          <Audio src={resolveAsset(line.audio_path)} />
        </Sequence>
      ))}
      {!noMusic && scene.music !== null ? (
        <Audio
          src={resolveAsset(scene.music)}
          loop
          volume={(frame) =>
            getMusicVolumeAtFrame(
              frame,
              startPadFrames,
              endPadFrames,
              scene.duration_frames,
              ANIMATION_CONFIG.audio.musicVolume,
            )
          }
        />
      ) : null}
      {!noSfx
        ? scene.sfx.map((sfxKey, idx) => (
            <Sequence key={`${scene.id}-sfx-${idx}`} from={0}>
              <Audio
                src={resolveAsset(sfxKey)}
                volume={ANIMATION_CONFIG.audio.sfxVolume}
              />
            </Sequence>
          ))
        : null}
    </>
  );
};
