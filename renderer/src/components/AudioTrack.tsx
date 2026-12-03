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
  const musicSrc = !noMusic && scene.music !== null ? resolveAsset(scene.music) : "";

  return (
    <>
      {scene.lines.map((line, idx) => {
        const lineAudioSrc = resolveAsset(line.audio_path);
        if (!lineAudioSrc) {
          return null;
        }
        return (
          <Sequence
            key={`${scene.id}-line-${idx}`}
            from={line.start_frame}
            durationInFrames={line.duration_frames}
          >
            <Audio src={lineAudioSrc} />
          </Sequence>
        );
      })}
      {musicSrc ? (
        <Audio
          src={musicSrc}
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
        ? scene.sfx.map((sfxKey, idx) => {
            const sfxSrc = resolveAsset(sfxKey);
            if (!sfxSrc) {
              return null;
            }
            return (
              <Sequence key={`${scene.id}-sfx-${idx}`} from={0}>
                <Audio src={sfxSrc} volume={ANIMATION_CONFIG.audio.sfxVolume} />
              </Sequence>
            );
          })
        : null}
    </>
  );
};
