"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, apiClient } from "@/lib/api/client";
import type { ProjectStatusResponse, RenderQuality } from "@/lib/api/types";
import { AlertBanner } from "./AlertBanner";

const ACTIVE_STAGES = new Set([
  "queued",
  "analyzing",
  "voicing",
  "building_timeline",
  "rendering_scenes",
  "concatenating",
]);

const STAGE_LABELS: Readonly<Record<string, string>> = {
  queued: "Queued",
  analyzing: "Analyzing script",
  voicing: "Synthesizing voices",
  building_timeline: "Building timeline",
  rendering_scenes: "Rendering scenes",
  concatenating: "Concatenating final MP4",
  rendering: "Rendering scenes & audio",
  done: "Completed",
  failed: "Failed",
  cancelled: "Cancelled",
};

export interface GeneratePanelProps {
  projectId: string;
  projectTitle: string;
  projectStatus: string;
  initialStatus: ProjectStatusResponse;
  pollIntervalMs?: number;
}

export function GeneratePanel({
  projectId,
  projectTitle,
  projectStatus,
  initialStatus,
  pollIntervalMs = 3000,
}: GeneratePanelProps) {
  const [status, setStatus] = useState<ProjectStatusResponse>(initialStatus);
  const [quality, setQuality] = useState<RenderQuality>("draft");
  const [subtitles, setSubtitles] = useState(true);
  const [watermark, setWatermark] = useState(false);
  const [includeMusic, setIncludeMusic] = useState(true);
  const [allowLong, setAllowLong] = useState(false);
  const [allowNeedsReview, setAllowNeedsReview] = useState(projectStatus === "needs_review");

  const [actionBusy, setActionBusy] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [pollWarning, setPollWarning] = useState<string | null>(null);

  const errorStreakRef = useRef(0);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const mountedRef = useRef(true);

  const isRunning = Boolean(
    (status.stage && ACTIVE_STAGES.has(status.stage)) ||
    status.render_status === "queued" ||
    status.render_status === "rendering",
  );

  const clearPollTimer = useCallback(() => {
    if (timerRef.current !== null) {
      clearTimeout(timerRef.current);
      timerRef.current = null;
    }
  }, []);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      clearPollTimer();
    };
  }, [clearPollTimer]);

  useEffect(() => {
    clearPollTimer();
    if (!isRunning) {
      return;
    }

    let cancelled = false;
    const scheduleNext = (delayMs: number) => {
      clearPollTimer();
      timerRef.current = setTimeout(() => {
        void runPoll();
      }, delayMs);
    };

    const runPoll = async () => {
      try {
        const next = await apiClient.projects.getStatus(projectId);
        if (!mountedRef.current || cancelled) {
          return;
        }
        errorStreakRef.current = 0;
        setPollWarning(null);
        setStatus(next);
        const stillRunning = Boolean(
          (next.stage && ACTIVE_STAGES.has(next.stage)) ||
          next.render_status === "queued" ||
          next.render_status === "rendering",
        );
        if (stillRunning) {
          scheduleNext(pollIntervalMs);
        }
      } catch (err) {
        if (!mountedRef.current || cancelled) {
          return;
        }
        errorStreakRef.current += 1;
        const backoffMs = Math.min(30_000, pollIntervalMs * 2 ** (errorStreakRef.current - 1));
        setPollWarning(
          `${err instanceof ApiError ? err.message : "Status polling failed."} Retrying in ${Math.round(backoffMs / 1000)}s.`,
        );
        scheduleNext(backoffMs);
      }
    };

    scheduleNext(pollIntervalMs);

    return () => {
      cancelled = true;
      clearPollTimer();
    };
  }, [projectId, isRunning, pollIntervalMs, clearPollTimer]);

  async function handleGenerate() {
    setActionError(null);
    setPollWarning(null);
    setActionBusy(true);
    try {
      const next = await apiClient.projects.generate(projectId, {
        quality,
        subtitles,
        watermark,
        no_music: !includeMusic,
        no_sfx: false,
        allow_long: allowLong,
        allow_needs_review: allowNeedsReview,
      });
      errorStreakRef.current = 0;
      setStatus(next);
    } catch (err) {
      setActionError(err instanceof ApiError ? err.message : "Could not start render job.");
    } finally {
      setActionBusy(false);
    }
  }

  async function handleCancel() {
    setActionError(null);
    setActionBusy(true);
    try {
      const next = await apiClient.projects.cancelJob(projectId);
      clearPollTimer();
      setStatus(next);
    } catch (err) {
      setActionError(err instanceof ApiError ? err.message : "Could not cancel active job.");
    } finally {
      setActionBusy(false);
    }
  }

  const stageKey = status.stage ?? status.render_status ?? "idle";
  const stageLabel = STAGE_LABELS[stageKey] ?? stageKey;
  const percent = Math.max(0, Math.min(100, status.percent ?? 0));
  const downloadHref =
    status.download_url && !status.is_stale ? apiClient.mediaUrl(status.download_url) : null;
  const hasFailed = status.stage === "failed" || status.render_status === "failed";

  return (
    <div className="space-y-6">
      {actionError ? <AlertBanner variant="error" message={actionError} /> : null}
      {pollWarning ? <AlertBanner variant="warning" message={pollWarning} /> : null}

      {status.is_stale && status.render_status === "done" ? (
        <AlertBanner
          variant="warning"
          title="Previously rendered video is stale"
          message="Your scenes or timeline changed after the last render. Click Generate to render an updated MP4."
        />
      ) : null}

      <section className="rounded-xl border border-slate-800 bg-slate-900 p-5">
        <h2 className="text-base font-semibold text-white">Render options for {projectTitle}</h2>

        <div className="mt-4 grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          <div>
            <label htmlFor="render-quality" className="block text-xs font-medium text-slate-300">
              Output quality
            </label>
            <select
              id="render-quality"
              disabled={isRunning}
              value={quality}
              onChange={(e) => setQuality(e.target.value as RenderQuality)}
              className="mt-1 w-full rounded-md border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white disabled:opacity-50"
            >
              <option value="draft">Draft (854x480 — fast preview)</option>
              <option value="final">Final (1920x1080 Full HD)</option>
            </select>
          </div>

          <div className="flex flex-col justify-end gap-2 text-sm text-slate-200">
            <label className="inline-flex items-center gap-2">
              <input
                type="checkbox"
                disabled={isRunning}
                checked={subtitles}
                onChange={(e) => setSubtitles(e.target.checked)}
              />
              Burn subtitles into video
            </label>
            <label className="inline-flex items-center gap-2">
              <input
                type="checkbox"
                disabled={isRunning}
                checked={watermark}
                onChange={(e) => setWatermark(e.target.checked)}
              />
              Show StoryToon watermark
            </label>
          </div>

          <div className="flex flex-col justify-end gap-2 text-sm text-slate-200">
            <label className="inline-flex items-center gap-2">
              <input
                type="checkbox"
                disabled={isRunning}
                checked={includeMusic}
                onChange={(e) => setIncludeMusic(e.target.checked)}
              />
              Include background music
            </label>
            {quality === "final" ? (
              <label className="inline-flex items-center gap-2 text-xs text-slate-300">
                <input
                  type="checkbox"
                  disabled={isRunning}
                  checked={allowLong}
                  onChange={(e) => setAllowLong(e.target.checked)}
                />
                Allow final renders estimated &gt; 60 min
              </label>
            ) : null}
          </div>
        </div>

        {projectStatus === "needs_review" ? (
          <label className="mt-4 inline-flex items-center gap-2 text-xs text-amber-200">
            <input
              type="checkbox"
              disabled={isRunning}
              checked={allowNeedsReview}
              onChange={(e) => setAllowNeedsReview(e.target.checked)}
            />
            Allow rendering despite analyzer warnings (needs_review)
          </label>
        ) : null}

        <div className="mt-5 flex flex-wrap items-center gap-3">
          {!isRunning ? (
            <button
              type="button"
              disabled={actionBusy}
              onClick={() => void handleGenerate()}
              className="rounded-lg bg-sky-500 px-5 py-2.5 text-sm font-semibold text-slate-950 hover:bg-sky-400 focus-visible:outline-2 focus-visible:outline-sky-300 disabled:opacity-50"
            >
              {actionBusy ? "Starting..." : hasFailed ? "Retry Generate" : "Generate Video"}
            </button>
          ) : (
            <button
              type="button"
              disabled={actionBusy}
              onClick={() => void handleCancel()}
              className="rounded-lg bg-rose-600 px-5 py-2.5 text-sm font-semibold text-white hover:bg-rose-500 focus-visible:outline-2 focus-visible:outline-rose-300 disabled:opacity-50"
            >
              {actionBusy ? "Cancelling..." : "Cancel Render"}
            </button>
          )}
        </div>
      </section>

      <section aria-live="polite" className="rounded-xl border border-slate-800 bg-slate-900 p-5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <p className="text-xs uppercase tracking-wider text-slate-400">Pipeline Stage</p>
            <h2 className="text-lg font-semibold text-white">{stageLabel}</h2>
          </div>
          <div className="text-right text-sm text-slate-300">
            <p className="font-semibold text-white">{percent}%</p>
            <p className="text-xs text-slate-400">
              Scenes: {status.scenes_done} / {status.scenes_total}
            </p>
          </div>
        </div>

        <div
          role="progressbar"
          aria-label="Render progress"
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={percent}
          className="mt-3 h-3 w-full overflow-hidden rounded-full bg-slate-800"
        >
          <div
            className={`h-full transition-all duration-300 ${
              hasFailed
                ? "bg-rose-500"
                : status.render_status === "done"
                  ? "bg-emerald-500"
                  : "bg-sky-500"
            }`}
            style={{ width: `${percent}%` }}
          />
        </div>

        {hasFailed && status.error ? (
          <div className="mt-4">
            <AlertBanner
              variant="error"
              title="Render job failed"
              message={status.error}
              actionLabel="Retry"
              onAction={() => void handleGenerate()}
            />
          </div>
        ) : null}
      </section>

      {downloadHref ? (
        <section className="space-y-4 rounded-xl border border-emerald-700/50 bg-slate-900 p-5">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h2 className="text-base font-semibold text-white">Final Video Ready</h2>
              <p className="text-xs text-slate-400">MP4 (H.264 / yuv420p / BT.709, AAC 48 kHz)</p>
            </div>
            <a
              href={downloadHref}
              download
              className="rounded-lg bg-emerald-500 px-4 py-2 text-sm font-semibold text-slate-950 hover:bg-emerald-400 focus-visible:outline-2 focus-visible:outline-emerald-300"
            >
              Download MP4
            </a>
          </div>
          <video
            controls
            src={downloadHref}
            className="w-full rounded-lg border border-slate-800 bg-black"
          />
        </section>
      ) : null}
    </div>
  );
}
