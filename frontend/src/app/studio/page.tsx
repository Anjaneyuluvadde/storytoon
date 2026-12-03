"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import React, { useEffect, useMemo, useState } from "react";
import { AlertBanner } from "@/components/AlertBanner";
import { AppShell } from "@/components/AppShell";
import { ApiError, apiClient } from "@/lib/api/client";
import type { TimeOfDay } from "@/lib/api/types";
import { inspectPngFile, type InspectedPng } from "@/lib/validators/png_browser";
import { validateCharacterUploadMetrics } from "@/lib/validators/scene";

const SLUG_RE = /^[a-z0-9_]{2,40}$/;

const AZURE_VOICE_PRESETS = [
  { id: "hi-IN-SwaraNeural", label: "Azure Hindi Female (hi-IN-SwaraNeural)" },
  { id: "hi-IN-MadhurNeural", label: "Azure Hindi Male (hi-IN-MadhurNeural)" },
  { id: "en-IN-NeerjaNeural", label: "Azure English-IN Female (en-IN-NeerjaNeural)" },
  { id: "en-IN-PrabhatNeural", label: "Azure English-IN Male (en-IN-PrabhatNeural)" },
] as const;

const ELEVENLABS_PRESETS = [
  { id: "", label: "Optional (none / fake default)" },
  { id: "21m00Tcm4TlvDq8ikWAM", label: "ElevenLabs Rachel (en)" },
  { id: "pNInz6obpgDQGcFmaJgB", label: "ElevenLabs Adam (en/hi multilingual)" },
] as const;

export default function StudioPage() {
  const queryClient = useQueryClient();

  // Character upload state
  const [charId, setCharId] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [defaultPose, setDefaultPose] = useState("standing");
  const [azureVoiceId, setAzureVoiceId] = useState<string>(AZURE_VOICE_PRESETS[0].id);
  const [elevenlabsVoiceId, setElevenlabsVoiceId] = useState("");

  const [poseStanding, setPoseStanding] = useState<File | null>(null);
  const [poseWalking, setPoseWalking] = useState<File | null>(null);
  const [poseSitting, setPoseSitting] = useState<File | null>(null);
  const [exprNeutral, setExprNeutral] = useState<File | null>(null);
  const [exprHappy, setExprHappy] = useState<File | null>(null);
  const [exprSad, setExprSad] = useState<File | null>(null);
  const [exprAngry, setExprAngry] = useState<File | null>(null);
  const [mouthOpen, setMouthOpen] = useState<File | null>(null);
  const [mouthClosed, setMouthClosed] = useState<File | null>(null);

  const [inspectedLayers, setInspectedLayers] = useState<Record<string, InspectedPng>>({});
  const [charInspectError, setCharInspectError] = useState<string | null>(null);
  const [charSubmitting, setCharSubmitting] = useState(false);
  const [charFeedback, setCharFeedback] = useState<{
    type: "error" | "success";
    msg: string;
  } | null>(null);

  // Background upload state
  const [bgTag, setBgTag] = useState("");
  const [bgDesc, setBgDesc] = useState("");
  const [bgTimeOfDay, setBgTimeOfDay] = useState<TimeOfDay>("day");
  const [bgIndoorOutdoor, setBgIndoorOutdoor] = useState<"indoor" | "outdoor">("outdoor");
  const [bgFile, setBgFile] = useState<File | null>(null);
  const [bgPreview, setBgPreview] = useState<InspectedPng | null>(null);
  const [bgInspectError, setBgInspectError] = useState<string | null>(null);
  const [bgSubmitting, setBgSubmitting] = useState(false);
  const [bgFeedback, setBgFeedback] = useState<{ type: "error" | "success"; msg: string } | null>(
    null,
  );

  const charactersQuery = useQuery({
    queryKey: ["assets", "characters"],
    queryFn: () => apiClient.assets.listCharacters(),
  });
  const backgroundsQuery = useQuery({
    queryKey: ["assets", "backgrounds"],
    queryFn: () => apiClient.assets.listBackgrounds(),
  });

  useEffect(() => {
    return () => {
      Object.values(inspectedLayers).forEach((item) => URL.revokeObjectURL(item.previewUrl));
      if (bgPreview) {
        URL.revokeObjectURL(bgPreview.previewUrl);
      }
    };
    // Only revoke on unmount; per-file updates revoke replaced URLs directly.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function handleLayerChange(
    key: string,
    file: File | null,
    setter: (f: File | null) => void,
  ) {
    setter(file);
    setCharInspectError(null);
    setInspectedLayers((prev) => {
      const old = prev[key];
      if (old) {
        URL.revokeObjectURL(old.previewUrl);
      }
      const copy = { ...prev };
      delete copy[key];
      return copy;
    });
    if (!file) {
      return;
    }
    try {
      const metrics = await inspectPngFile(file, key);
      setInspectedLayers((prev) => ({ ...prev, [key]: metrics }));
    } catch (err) {
      setCharInspectError(err instanceof Error ? err.message : "Invalid PNG layer.");
    }
  }

  async function handleBgFileChange(file: File | null) {
    setBgFile(file);
    setBgInspectError(null);
    if (bgPreview) {
      URL.revokeObjectURL(bgPreview.previewUrl);
      setBgPreview(null);
    }
    if (!file) {
      return;
    }
    try {
      const metrics = await inspectPngFile(file, "background");
      setBgPreview(metrics);
      if (metrics.width < 1920 || metrics.height < 1080) {
        setBgInspectError(
          `Background image (${metrics.width}x${metrics.height}) must be at least 1920x1080.`,
        );
      }
    } catch (err) {
      setBgInspectError(err instanceof Error ? err.message : "Invalid background PNG.");
    }
  }

  const charLayerErrors = useMemo(() => {
    const metrics = Object.values(inspectedLayers);
    if (metrics.length === 0) {
      return [];
    }
    return validateCharacterUploadMetrics(metrics);
  }, [inspectedLayers]);

  async function handleCharacterSubmit(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    setCharFeedback(null);
    if (!SLUG_RE.test(charId.trim())) {
      setCharFeedback({ type: "error", msg: "Character ID must match ^[a-z0-9_]{2,40}$." });
      return;
    }
    if (!displayName.trim()) {
      setCharFeedback({ type: "error", msg: "Display name is required." });
      return;
    }
    if (!poseStanding || !exprNeutral) {
      setCharFeedback({
        type: "error",
        msg: "Both standing pose PNG and neutral expression PNG are required.",
      });
      return;
    }
    if (charInspectError || charLayerErrors.length > 0) {
      setCharFeedback({
        type: "error",
        msg: charInspectError ?? charLayerErrors[0] ?? "Layer validation failed.",
      });
      return;
    }

    const formData = new FormData();
    formData.append("id", charId.trim());
    formData.append("display_name", displayName.trim());
    formData.append("default_pose", defaultPose);
    formData.append("pose_standing", poseStanding);
    formData.append("expression_neutral", exprNeutral);
    if (poseWalking) formData.append("pose_walking", poseWalking);
    if (poseSitting) formData.append("pose_sitting", poseSitting);
    if (exprHappy) formData.append("expression_happy", exprHappy);
    if (exprSad) formData.append("expression_sad", exprSad);
    if (exprAngry) formData.append("expression_angry", exprAngry);
    if (mouthOpen) formData.append("mouth_open", mouthOpen);
    if (mouthClosed) formData.append("mouth_closed", mouthClosed);
    if (azureVoiceId.trim()) formData.append("azure_voice_id", azureVoiceId.trim());
    if (elevenlabsVoiceId.trim()) formData.append("elevenlabs_voice_id", elevenlabsVoiceId.trim());

    setCharSubmitting(true);
    try {
      const created = await apiClient.assets.uploadCharacter(formData);
      setCharFeedback({
        type: "success",
        msg: `Uploaded custom character '${created.display_name}' (@${created.id}).`,
      });
      setCharId("");
      setDisplayName("");
      await queryClient.invalidateQueries({ queryKey: ["assets", "characters"] });
    } catch (err) {
      setCharFeedback({
        type: "error",
        msg: err instanceof ApiError ? err.message : "Character upload failed.",
      });
    } finally {
      setCharSubmitting(false);
    }
  }

  async function handleBackgroundSubmit(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    setBgFeedback(null);
    if (!SLUG_RE.test(bgTag.trim())) {
      setBgFeedback({ type: "error", msg: "Background tag must match ^[a-z0-9_]{2,40}$." });
      return;
    }
    if (!bgDesc.trim()) {
      setBgFeedback({ type: "error", msg: "Background description is required." });
      return;
    }
    if (!bgFile) {
      setBgFeedback({ type: "error", msg: "Select a PNG background file (>= 1920x1080)." });
      return;
    }
    if (bgInspectError) {
      setBgFeedback({ type: "error", msg: bgInspectError });
      return;
    }

    const formData = new FormData();
    formData.append("tag", bgTag.trim());
    formData.append("description", bgDesc.trim());
    formData.append("time_of_day", bgTimeOfDay);
    formData.append("indoor_outdoor", bgIndoorOutdoor);
    formData.append("file", bgFile);

    setBgSubmitting(true);
    try {
      const created = await apiClient.assets.uploadBackground(formData);
      setBgFeedback({
        type: "success",
        msg: `Uploaded background '${created.tag}'.`,
      });
      setBgTag("");
      setBgDesc("");
      await queryClient.invalidateQueries({ queryKey: ["assets", "backgrounds"] });
    } catch (err) {
      setBgFeedback({
        type: "error",
        msg: err instanceof ApiError ? err.message : "Background upload failed.",
      });
    } finally {
      setBgSubmitting(false);
    }
  }

  const standingPreview = inspectedLayers["pose_standing"]?.previewUrl;
  const exprPreview = inspectedLayers["expression_neutral"]?.previewUrl;
  const mouthPreview = inspectedLayers["mouth_open"]?.previewUrl;

  return (
    <AppShell
      title="Character & Background Studio"
      subtitle="Upload custom transparent PNG layers with live foot-anchor alignment checks and voice assignments."
    >
      <div className="grid gap-8 lg:grid-cols-2">
        <section className="space-y-4 rounded-xl border border-slate-800 bg-slate-900 p-5">
          <h2 className="text-lg font-semibold text-white">Upload Custom Character</h2>
          {charFeedback ? (
            <AlertBanner variant={charFeedback.type} message={charFeedback.msg} />
          ) : null}
          {charInspectError ? <AlertBanner variant="error" message={charInspectError} /> : null}
          {charLayerErrors.length > 0 ? (
            <AlertBanner variant="error" message={charLayerErrors.join(" ")} />
          ) : null}

          <form onSubmit={handleCharacterSubmit} className="space-y-4" noValidate>
            <div className="grid gap-3 sm:grid-cols-3">
              <div>
                <label htmlFor="studio-char-id" className="block text-xs text-slate-300">
                  Character ID slug
                </label>
                <input
                  id="studio-char-id"
                  type="text"
                  value={charId}
                  onChange={(e) => setCharId(e.target.value)}
                  placeholder="meera_01"
                  className="mt-1 w-full rounded border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-sm text-white"
                />
              </div>
              <div>
                <label htmlFor="studio-char-name" className="block text-xs text-slate-300">
                  Display name
                </label>
                <input
                  id="studio-char-name"
                  type="text"
                  value={displayName}
                  onChange={(e) => setDisplayName(e.target.value)}
                  placeholder="Meera"
                  className="mt-1 w-full rounded border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-sm text-white"
                />
              </div>
              <div>
                <label htmlFor="studio-default-pose" className="block text-xs text-slate-300">
                  Default pose
                </label>
                <select
                  id="studio-default-pose"
                  value={defaultPose}
                  onChange={(e) => setDefaultPose(e.target.value)}
                  className="mt-1 w-full rounded border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-sm text-white"
                >
                  <option value="standing">standing</option>
                  {poseWalking ? <option value="walking">walking</option> : null}
                  {poseSitting ? <option value="sitting">sitting</option> : null}
                </select>
              </div>
            </div>

            <div className="grid gap-3 sm:grid-cols-2">
              <div>
                <label htmlFor="studio-azure-voice" className="block text-xs text-slate-300">
                  Azure Neural Voice
                </label>
                <select
                  id="studio-azure-voice"
                  value={azureVoiceId}
                  onChange={(e) => setAzureVoiceId(e.target.value)}
                  className="mt-1 w-full rounded border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-white"
                >
                  {AZURE_VOICE_PRESETS.map((v) => (
                    <option key={v.id} value={v.id}>
                      {v.label}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label htmlFor="studio-eleven-voice" className="block text-xs text-slate-300">
                  ElevenLabs Voice
                </label>
                <select
                  id="studio-eleven-voice"
                  value={elevenlabsVoiceId}
                  onChange={(e) => setElevenlabsVoiceId(e.target.value)}
                  className="mt-1 w-full rounded border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-white"
                >
                  {ELEVENLABS_PRESETS.map((v) => (
                    <option key={v.id || "none"} value={v.id}>
                      {v.label}
                    </option>
                  ))}
                </select>
              </div>
            </div>

            <div className="grid gap-3 sm:grid-cols-2">
              <div>
                <label htmlFor="file-pose-standing" className="block text-xs text-slate-200">
                  Pose: standing (PNG, required)
                </label>
                <input
                  id="file-pose-standing"
                  type="file"
                  accept="image/png"
                  onChange={(e) =>
                    void handleLayerChange(
                      "pose_standing",
                      e.target.files?.[0] ?? null,
                      setPoseStanding,
                    )
                  }
                  className="mt-1 block w-full text-xs text-slate-300"
                />
              </div>
              <div>
                <label htmlFor="file-expr-neutral" className="block text-xs text-slate-200">
                  Expression: neutral (PNG, required)
                </label>
                <input
                  id="file-expr-neutral"
                  type="file"
                  accept="image/png"
                  onChange={(e) =>
                    void handleLayerChange(
                      "expression_neutral",
                      e.target.files?.[0] ?? null,
                      setExprNeutral,
                    )
                  }
                  className="mt-1 block w-full text-xs text-slate-300"
                />
              </div>
              <div>
                <label htmlFor="file-pose-walking" className="block text-xs text-slate-300">
                  Pose: walking (PNG, optional)
                </label>
                <input
                  id="file-pose-walking"
                  type="file"
                  accept="image/png"
                  onChange={(e) =>
                    void handleLayerChange(
                      "pose_walking",
                      e.target.files?.[0] ?? null,
                      setPoseWalking,
                    )
                  }
                  className="mt-1 block w-full text-xs text-slate-300"
                />
              </div>
              <div>
                <label htmlFor="file-pose-sitting" className="block text-xs text-slate-300">
                  Pose: sitting (PNG, optional)
                </label>
                <input
                  id="file-pose-sitting"
                  type="file"
                  accept="image/png"
                  onChange={(e) =>
                    void handleLayerChange(
                      "pose_sitting",
                      e.target.files?.[0] ?? null,
                      setPoseSitting,
                    )
                  }
                  className="mt-1 block w-full text-xs text-slate-300"
                />
              </div>
              <div>
                <label htmlFor="file-expr-happy" className="block text-xs text-slate-300">
                  Expression: happy (PNG, optional)
                </label>
                <input
                  id="file-expr-happy"
                  type="file"
                  accept="image/png"
                  onChange={(e) =>
                    void handleLayerChange(
                      "expression_happy",
                      e.target.files?.[0] ?? null,
                      setExprHappy,
                    )
                  }
                  className="mt-1 block w-full text-xs text-slate-300"
                />
              </div>
              <div>
                <label htmlFor="file-expr-sad" className="block text-xs text-slate-300">
                  Expression: sad (PNG, optional)
                </label>
                <input
                  id="file-expr-sad"
                  type="file"
                  accept="image/png"
                  onChange={(e) =>
                    void handleLayerChange(
                      "expression_sad",
                      e.target.files?.[0] ?? null,
                      setExprSad,
                    )
                  }
                  className="mt-1 block w-full text-xs text-slate-300"
                />
              </div>
              <div>
                <label htmlFor="file-expr-angry" className="block text-xs text-slate-300">
                  Expression: angry (PNG, optional)
                </label>
                <input
                  id="file-expr-angry"
                  type="file"
                  accept="image/png"
                  onChange={(e) =>
                    void handleLayerChange(
                      "expression_angry",
                      e.target.files?.[0] ?? null,
                      setExprAngry,
                    )
                  }
                  className="mt-1 block w-full text-xs text-slate-300"
                />
              </div>
              <div>
                <label htmlFor="file-mouth-open" className="block text-xs text-slate-300">
                  Mouth open (PNG, optional)
                </label>
                <input
                  id="file-mouth-open"
                  type="file"
                  accept="image/png"
                  onChange={(e) =>
                    void handleLayerChange("mouth_open", e.target.files?.[0] ?? null, setMouthOpen)
                  }
                  className="mt-1 block w-full text-xs text-slate-300"
                />
              </div>
              <div>
                <label htmlFor="file-mouth-closed" className="block text-xs text-slate-300">
                  Mouth closed (PNG, optional)
                </label>
                <input
                  id="file-mouth-closed"
                  type="file"
                  accept="image/png"
                  onChange={(e) =>
                    void handleLayerChange(
                      "mouth_closed",
                      e.target.files?.[0] ?? null,
                      setMouthClosed,
                    )
                  }
                  className="mt-1 block w-full text-xs text-slate-300"
                />
              </div>
            </div>

            {standingPreview ? (
              <div className="rounded-lg border border-slate-800 bg-slate-950 p-3">
                <p className="mb-2 text-xs font-medium text-slate-300">
                  Live stacked layer preview
                </p>
                <div className="relative mx-auto h-48 w-32 bg-slate-900">
                  {/* eslint-disable-next-line @next/next/no-img-element */}
                  <img
                    src={standingPreview}
                    alt="Standing pose preview"
                    className="absolute inset-0 h-full w-full object-contain"
                  />
                  {exprPreview ? (
                    // eslint-disable-next-line @next/next/no-img-element
                    <img
                      src={exprPreview}
                      alt="Neutral expression overlay preview"
                      className="absolute inset-0 h-full w-full object-contain"
                    />
                  ) : null}
                  {mouthPreview ? (
                    // eslint-disable-next-line @next/next/no-img-element
                    <img
                      src={mouthPreview}
                      alt="Mouth open overlay preview"
                      className="absolute inset-0 h-full w-full object-contain"
                    />
                  ) : null}
                </div>
                <ul className="mt-2 space-y-0.5 text-[11px] text-slate-400">
                  {Object.values(inspectedLayers).map((m) => (
                    <li key={m.label}>
                      {m.label}: {m.width}x{m.height}, foot row={m.lowestOpaqueRow ?? "none"}
                    </li>
                  ))}
                </ul>
              </div>
            ) : null}

            <button
              type="submit"
              disabled={charSubmitting || charLayerErrors.length > 0 || Boolean(charInspectError)}
              className="rounded-lg bg-sky-500 px-4 py-2 text-sm font-semibold text-slate-950 hover:bg-sky-400 disabled:opacity-50"
            >
              {charSubmitting ? "Uploading Character..." : "Save Custom Character"}
            </button>
          </form>
        </section>

        <section className="space-y-4 rounded-xl border border-slate-800 bg-slate-900 p-5">
          <h2 className="text-lg font-semibold text-white">Upload Custom Background</h2>
          {bgFeedback ? <AlertBanner variant={bgFeedback.type} message={bgFeedback.msg} /> : null}
          {bgInspectError ? <AlertBanner variant="error" message={bgInspectError} /> : null}

          <form onSubmit={handleBackgroundSubmit} className="space-y-4" noValidate>
            <div className="grid gap-3 sm:grid-cols-2">
              <div>
                <label htmlFor="bg-tag" className="block text-xs text-slate-300">
                  Background tag slug
                </label>
                <input
                  id="bg-tag"
                  type="text"
                  value={bgTag}
                  onChange={(e) => setBgTag(e.target.value)}
                  placeholder="tea_stall_evening"
                  className="mt-1 w-full rounded border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-sm text-white"
                />
              </div>
              <div>
                <label htmlFor="bg-tod" className="block text-xs text-slate-300">
                  Time of day
                </label>
                <select
                  id="bg-tod"
                  value={bgTimeOfDay}
                  onChange={(e) => setBgTimeOfDay(e.target.value as TimeOfDay)}
                  className="mt-1 w-full rounded border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-sm text-white"
                >
                  <option value="day">day</option>
                  <option value="evening">evening</option>
                  <option value="night">night</option>
                  <option value="indoor">indoor</option>
                </select>
              </div>
            </div>

            <div className="grid gap-3 sm:grid-cols-2">
              <div>
                <label htmlFor="bg-desc" className="block text-xs text-slate-300">
                  Description
                </label>
                <input
                  id="bg-desc"
                  type="text"
                  value={bgDesc}
                  onChange={(e) => setBgDesc(e.target.value)}
                  placeholder="Warm village tea stall at dusk"
                  className="mt-1 w-full rounded border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-sm text-white"
                />
              </div>
              <div>
                <label htmlFor="bg-setting" className="block text-xs text-slate-300">
                  Setting
                </label>
                <select
                  id="bg-setting"
                  value={bgIndoorOutdoor}
                  onChange={(e) => setBgIndoorOutdoor(e.target.value as "indoor" | "outdoor")}
                  className="mt-1 w-full rounded border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-sm text-white"
                >
                  <option value="outdoor">outdoor</option>
                  <option value="indoor">indoor</option>
                </select>
              </div>
            </div>

            <div>
              <label htmlFor="bg-file" className="block text-xs text-slate-200">
                Background image (PNG, minimum 1920x1080)
              </label>
              <input
                id="bg-file"
                type="file"
                accept="image/png"
                onChange={(e) => void handleBgFileChange(e.target.files?.[0] ?? null)}
                className="mt-1 block w-full text-xs text-slate-300"
              />
            </div>

            {bgPreview ? (
              <div className="rounded-lg border border-slate-800 bg-slate-950 p-3">
                {/* eslint-disable-next-line @next/next/no-img-element */}
                <img
                  src={bgPreview.previewUrl}
                  alt="Background upload preview"
                  className="aspect-video w-full rounded object-cover"
                />
                <p className="mt-1.5 text-xs text-slate-400">
                  Resolution: {bgPreview.width}x{bgPreview.height}
                </p>
              </div>
            ) : null}

            <button
              type="submit"
              disabled={bgSubmitting || Boolean(bgInspectError)}
              className="rounded-lg bg-sky-500 px-4 py-2 text-sm font-semibold text-slate-950 hover:bg-sky-400 disabled:opacity-50"
            >
              {bgSubmitting ? "Uploading Background..." : "Save Custom Background"}
            </button>
          </form>
        </section>
      </div>

      <section className="mt-8 grid gap-6 md:grid-cols-2">
        <div className="rounded-xl border border-slate-800 bg-slate-900 p-5">
          <h3 className="text-base font-semibold text-white">
            Available Characters ({charactersQuery.data?.length ?? 0})
          </h3>
          <div className="mt-3 grid gap-2 sm:grid-cols-2">
            {charactersQuery.data?.map((ch) => (
              <div
                key={ch.id}
                className="flex items-center gap-3 rounded-lg border border-slate-800 bg-slate-950 p-2.5"
              >
                {/* eslint-disable-next-line @next/next/no-img-element */}
                <img
                  src={apiClient.mediaUrl(
                    ch.poses[ch.default_pose] ?? Object.values(ch.poses)[0] ?? "",
                  )}
                  alt={ch.display_name}
                  className="h-12 w-9 shrink-0 object-contain"
                />
                <div className="min-w-0">
                  <p className="truncate text-sm font-medium text-white">{ch.display_name}</p>
                  <p className="truncate text-xs text-slate-400">@{ch.id}</p>
                </div>
              </div>
            ))}
          </div>
        </div>

        <div className="rounded-xl border border-slate-800 bg-slate-900 p-5">
          <h3 className="text-base font-semibold text-white">
            Available Backgrounds ({backgroundsQuery.data?.length ?? 0})
          </h3>
          <div className="mt-3 grid gap-2 sm:grid-cols-2">
            {backgroundsQuery.data?.map((bg) => (
              <div
                key={bg.tag}
                className="flex items-center gap-3 rounded-lg border border-slate-800 bg-slate-950 p-2.5"
              >
                {/* eslint-disable-next-line @next/next/no-img-element */}
                <img
                  src={apiClient.mediaUrl(bg.url)}
                  alt={bg.tag}
                  className="h-10 w-16 shrink-0 rounded object-cover"
                />
                <div className="min-w-0">
                  <p className="truncate text-sm font-medium text-white">{bg.tag}</p>
                  <p className="truncate text-xs text-slate-400">
                    {bg.time_of_day} &middot; {bg.indoor_outdoor}
                  </p>
                </div>
              </div>
            ))}
          </div>
        </div>
      </section>
    </AppShell>
  );
}
