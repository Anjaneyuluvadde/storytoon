"use client";

import { Player } from "@remotion/player";
import { SceneComposition, type SceneCompositionProps } from "@renderer-shared/shared.ts";
import React, { useMemo, useState } from "react";
import type { AssetCatalog, SceneItem, TimelineDocumentSchema } from "@/lib/api/types";
import { buildPreviewTimelineForScene, createPreviewAssetResolver } from "@/lib/validators/scene";

export interface ScenePreviewPlayerProps {
  projectId: string;
  scene: SceneItem;
  catalog: AssetCatalog;
  audioUrls: Readonly<Record<string, string>>;
  voiceStatus: string | null;
  serverTimeline?: TimelineDocumentSchema | null;
  hasUnsavedEdits: boolean;
}

export function ScenePreviewPlayer({
  projectId,
  scene,
  catalog,
  audioUrls,
  voiceStatus,
  serverTimeline,
  hasUnsavedEdits,
}: ScenePreviewPlayerProps) {
  const [subtitles, setSubtitles] = useState(true);
  const [watermark, setWatermark] = useState(false);
  const [noMusic, setNoMusic] = useState(false);

  const previewData = useMemo(
    () =>
      buildPreviewTimelineForScene({
        scene,
        catalog,
        serverTimeline,
        hasUnsavedEdits,
      }),
    [scene, catalog, serverTimeline, hasUnsavedEdits],
  );

  const allowVoiceAudio = !hasUnsavedEdits && voiceStatus === "voiced" && previewData.hasVoiceAudio;
  const resolveAsset = useMemo(
    () => createPreviewAssetResolver(projectId, audioUrls, allowVoiceAudio),
    [projectId, audioUrls, allowVoiceAudio],
  );

  const inputProps: SceneCompositionProps = useMemo(
    () => ({
      timeline: previewData.timeline,
      sceneId: scene.id,
      quality: "draft",
      subtitles,
      watermark,
      noMusic,
      noSfx: false,
      resolveAsset,
    }),
    [previewData.timeline, scene.id, subtitles, watermark, noMusic, resolveAsset],
  );

  const durationSec = (previewData.timeline.total_frames / previewData.timeline.fps).toFixed(1);

  return (
    <div className="rounded-xl border border-slate-800 bg-slate-900 p-4">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <div>
          <h3 className="text-sm font-semibold text-white">
            Scene {scene.id} Interactive Preview ({durationSec} s @ {previewData.timeline.fps} fps)
          </h3>
          <p className="text-xs text-slate-400">
            {allowVoiceAudio
              ? "Playing voiced dialogue audio from your project."
              : "Silent dialogue preview (estimated duration until voiced)."}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-3 text-xs text-slate-200">
          <label className="inline-flex items-center gap-1.5">
            <input
              type="checkbox"
              checked={subtitles}
              onChange={(e) => setSubtitles(e.target.checked)}
              className="rounded border-slate-600 bg-slate-950"
            />
            Subtitles
          </label>
          <label className="inline-flex items-center gap-1.5">
            <input
              type="checkbox"
              checked={watermark}
              onChange={(e) => setWatermark(e.target.checked)}
              className="rounded border-slate-600 bg-slate-950"
            />
            Watermark
          </label>
          <label className="inline-flex items-center gap-1.5">
            <input
              type="checkbox"
              checked={!noMusic}
              onChange={(e) => setNoMusic(!e.target.checked)}
              className="rounded border-slate-600 bg-slate-950"
            />
            Music
          </label>
        </div>
      </div>

      <div className="overflow-hidden rounded-lg border border-slate-800 bg-black">
        <Player
          component={SceneComposition}
          inputProps={inputProps}
          durationInFrames={previewData.timeline.total_frames}
          compositionWidth={854}
          compositionHeight={480}
          fps={previewData.timeline.fps}
          controls
          acknowledgeRemotionLicense
          errorFallback={({ error }) => (
            <div className="flex h-64 items-center justify-center p-4 text-center text-sm text-rose-300">
              Preview failed to load: {error.message}
            </div>
          )}
          style={{ width: "100%", aspectRatio: "16 / 9" }}
        />
      </div>
    </div>
  );
}
