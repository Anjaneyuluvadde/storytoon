"use client";

import Link from "next/link";
import React, { useEffect, useMemo, useState } from "react";
import { apiClient } from "@/lib/api/client";
import type {
  AssetCatalog,
  CameraPreset,
  Emotion,
  Position,
  ProjectResponse,
  SceneDocumentData,
  SceneItem,
  TimeOfDay,
  TimelineDocumentSchema,
} from "@/lib/api/types";
import { MAX_CHARACTERS_PER_SCENE, NARRATOR_SPEAKER } from "@/lib/config";
import {
  ALLOWED_CAMERAS,
  ALLOWED_EMOTIONS,
  ALLOWED_POSITIONS,
  ALLOWED_TIME_OF_DAY,
  validateSceneDocumentClient,
} from "@/lib/validators/scene";
import { AlertBanner } from "./AlertBanner";
import { ScenePreviewPlayer } from "./ScenePreviewPlayer";

function normalizeSceneDocument(project: ProjectResponse): SceneDocumentData {
  const raw = project.scene_json as Record<string, unknown> | null;
  if (!raw || !Array.isArray(raw.scenes)) {
    return { title: project.title, scenes: [] };
  }
  const rawScenes = raw.scenes as SceneItem[];
  return {
    title: typeof raw.title === "string" && raw.title.trim() ? raw.title : project.title,
    scenes: rawScenes.map((s, idx) => ({
      id: typeof s.id === "number" ? s.id : idx + 1,
      background: s.background ?? "",
      time_of_day: s.time_of_day ?? "day",
      camera: s.camera ?? "static",
      music: s.music ?? null,
      sfx: Array.isArray(s.sfx) ? [...s.sfx] : [],
      characters: Array.isArray(s.characters) ? s.characters.map((c) => ({ ...c })) : [],
      dialogue: Array.isArray(s.dialogue)
        ? s.dialogue.map((d) => ({
            speaker: d.speaker,
            text: d.text,
            emotion: d.emotion ?? "neutral",
            action: d.action ?? null,
            audio_path: d.audio_path ?? null,
            duration_sec: d.duration_sec ?? null,
          }))
        : [],
    })),
  };
}

function renumberScenes(scenes: SceneItem[]): SceneItem[] {
  return scenes.map((scene, idx) => ({ ...scene, id: idx + 1 }));
}

export interface SceneEditorProps {
  project: ProjectResponse;
  catalog: AssetCatalog;
  serverTimeline?: TimelineDocumentSchema | null;
  onSaveScenes: (payload: SceneDocumentData) => Promise<void>;
  saving?: boolean;
  saveError?: string | null;
  PreviewComponent?: React.ComponentType<{
    projectId: string;
    scene: SceneItem;
    catalog: AssetCatalog;
    audioUrls: Readonly<Record<string, string>>;
    voiceStatus: string | null;
    serverTimeline?: TimelineDocumentSchema | null;
    hasUnsavedEdits: boolean;
  }>;
}

export function SceneEditor({
  project,
  catalog,
  serverTimeline,
  onSaveScenes,
  saving = false,
  saveError = null,
  PreviewComponent = ScenePreviewPlayer,
}: SceneEditorProps) {
  const [doc, setDoc] = useState<SceneDocumentData>(() => normalizeSceneDocument(project));
  const [activeSceneIndex, setActiveSceneIndex] = useState(0);
  const [isDirty, setIsDirty] = useState(false);
  const [savedNotice, setSavedNotice] = useState(false);
  const [previewOpen, setPreviewOpen] = useState(false);

  const charById = useMemo(
    () => new Map(catalog.characters.map((c) => [c.id, c])),
    [catalog.characters],
  );
  const bgByTag = useMemo(
    () => new Map(catalog.backgrounds.map((b) => [b.tag, b])),
    [catalog.backgrounds],
  );

  const validationErrors = useMemo(() => validateSceneDocumentClient(doc, catalog), [doc, catalog]);

  useEffect(() => {
    if (!isDirty) {
      return;
    }
    const onBeforeUnload = (e: BeforeUnloadEvent) => {
      e.preventDefault();
      e.returnValue = "";
    };
    window.addEventListener("beforeunload", onBeforeUnload);
    return () => window.removeEventListener("beforeunload", onBeforeUnload);
  }, [isDirty]);

  function mutateDoc(updater: (prev: SceneDocumentData) => SceneDocumentData) {
    setDoc((prev) => updater(prev));
    setIsDirty(true);
    setSavedNotice(false);
  }

  function addScene() {
    const defaultBg = catalog.backgrounds[0]?.tag ?? "village_road_day";
    const defaultChar = catalog.characters[0];
    const newScene: SceneItem = {
      id: doc.scenes.length + 1,
      background: defaultBg,
      time_of_day: catalog.backgrounds[0]?.time_of_day ?? "day",
      camera: "static",
      music: catalog.music[0]?.tag ?? null,
      sfx: [],
      characters: defaultChar
        ? [
            {
              id: defaultChar.id,
              position: "left",
              pose: defaultChar.default_pose,
              expression: "neutral",
            },
          ]
        : [],
      dialogue: [
        {
          speaker: defaultChar?.id ?? NARRATOR_SPEAKER,
          text: "",
          emotion: "neutral",
          action: null,
        },
      ],
    };
    mutateDoc((prev) => ({
      ...prev,
      scenes: renumberScenes([...prev.scenes, newScene]),
    }));
    setActiveSceneIndex(doc.scenes.length);
  }

  function deleteScene(index: number) {
    if (doc.scenes.length <= 1) {
      return;
    }
    mutateDoc((prev) => ({
      ...prev,
      scenes: renumberScenes(prev.scenes.filter((_, idx) => idx !== index)),
    }));
    setActiveSceneIndex((prevIdx) => Math.max(0, Math.min(prevIdx, doc.scenes.length - 2)));
  }

  function moveScene(index: number, direction: -1 | 1) {
    const target = index + direction;
    if (target < 0 || target >= doc.scenes.length) {
      return;
    }
    mutateDoc((prev) => {
      const next = [...prev.scenes];
      const moved = next[index]!;
      next[index] = next[target]!;
      next[target] = moved;
      return { ...prev, scenes: renumberScenes(next) };
    });
    setActiveSceneIndex(target);
  }

  function updateScene(index: number, patch: Partial<SceneItem>) {
    mutateDoc((prev) => ({
      ...prev,
      scenes: prev.scenes.map((s, idx) => (idx === index ? { ...s, ...patch } : s)),
    }));
  }

  async function handleSave() {
    if (validationErrors.length > 0) {
      return;
    }
    await onSaveScenes(doc);
    setIsDirty(false);
    setSavedNotice(true);
  }

  const activeScene = doc.scenes[activeSceneIndex];

  if (!activeScene) {
    return (
      <div className="space-y-4">
        <AlertBanner
          variant="info"
          message="No analyzed scenes exist yet for this project. Run analysis first or add a scene manually."
        />
        <button
          type="button"
          onClick={addScene}
          className="rounded-lg bg-sky-500 px-4 py-2 text-sm font-semibold text-slate-950 hover:bg-sky-400"
        >
          + Add Scene 1
        </button>
      </div>
    );
  }

  const activeBg = bgByTag.get(activeScene.background);

  const warnings = project.warnings ?? [];

  return (
    <div className="space-y-6">
      {warnings.length > 0 ? (
        <AlertBanner
          variant="warning"
          title="Analyzer review warnings"
          message={warnings.join(" | ")}
        />
      ) : null}

      {saveError ? <AlertBanner variant="error" message={saveError} /> : null}
      {savedNotice ? (
        <AlertBanner
          variant="success"
          message="Scenes saved. Previous audio/timeline were cleared so Generate builds fresh timing."
        />
      ) : null}

      {validationErrors.length > 0 ? (
        <div
          role="alert"
          className="rounded-lg border border-rose-500/60 bg-rose-950/60 p-4 text-sm text-rose-100"
        >
          <p className="font-semibold">Fix validation issues before saving:</p>
          <ul className="mt-2 list-disc space-y-1 pl-5 text-xs">
            {validationErrors.map((err, i) => (
              <li key={i}>{err}</li>
            ))}
          </ul>
        </div>
      ) : null}

      <div className="flex flex-wrap items-center justify-between gap-4 rounded-xl border border-slate-800 bg-slate-900 p-4">
        <div className="min-w-60 flex-1">
          <label
            htmlFor="editor-project-title"
            className="block text-xs font-medium text-slate-300"
          >
            Story title
          </label>
          <input
            id="editor-project-title"
            type="text"
            value={doc.title}
            onChange={(e) => mutateDoc((prev) => ({ ...prev, title: e.target.value }))}
            className="font-devanagari mt-1 w-full rounded-md border border-slate-700 bg-slate-950 px-3 py-1.5 text-sm text-white focus-visible:outline-2 focus-visible:outline-sky-400"
          />
        </div>

        <div className="flex flex-wrap items-center gap-3">
          {isDirty ? (
            <span className="rounded-full bg-amber-500/20 px-3 py-1 text-xs font-medium text-amber-300">
              Unsaved changes
            </span>
          ) : null}
          <button
            type="button"
            onClick={() => setPreviewOpen((prev) => !prev)}
            className="rounded-lg border border-slate-700 bg-slate-800 px-3.5 py-2 text-xs font-semibold text-slate-100 hover:bg-slate-700 focus-visible:outline-2 focus-visible:outline-sky-400"
          >
            {previewOpen ? "Hide Preview" : "Preview Scene"}
          </button>
          <button
            type="button"
            disabled={saving || validationErrors.length > 0}
            onClick={() => void handleSave()}
            className="rounded-lg bg-sky-500 px-4 py-2 text-xs font-semibold text-slate-950 hover:bg-sky-400 focus-visible:outline-2 focus-visible:outline-sky-300 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {saving ? "Saving..." : "Save Edits"}
          </button>
          <Link
            href={`/projects/${project.id}/generate`}
            className="rounded-lg border border-emerald-600/50 bg-emerald-950/60 px-3.5 py-2 text-xs font-semibold text-emerald-200 hover:bg-emerald-900/60"
          >
            Go to Generate &rarr;
          </Link>
        </div>
      </div>

      {previewOpen ? (
        <PreviewComponent
          projectId={project.id}
          scene={activeScene}
          catalog={catalog}
          audioUrls={project.audio_urls ?? {}}
          voiceStatus={project.voice_status ?? null}
          serverTimeline={serverTimeline}
          hasUnsavedEdits={isDirty}
        />
      ) : null}

      <div className="grid gap-6 lg:grid-cols-12">
        <aside className="space-y-3 lg:col-span-3" aria-label="Scene list">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-semibold text-white">Scenes ({doc.scenes.length})</h2>
            <button
              type="button"
              onClick={addScene}
              className="rounded-md bg-slate-800 px-2.5 py-1 text-xs font-semibold text-sky-300 hover:bg-slate-700"
            >
              + Add Scene
            </button>
          </div>
          <div className="space-y-2">
            {doc.scenes.map((scene, idx) => {
              const active = idx === activeSceneIndex;
              return (
                <div
                  key={`${scene.id}-${idx}`}
                  className={`rounded-lg border p-3 ${
                    active
                      ? "border-sky-400 bg-sky-950/40"
                      : "border-slate-800 bg-slate-900 hover:border-slate-700"
                  }`}
                >
                  <button
                    type="button"
                    onClick={() => setActiveSceneIndex(idx)}
                    className="w-full text-left"
                  >
                    <p className="text-sm font-semibold text-white">Scene {scene.id}</p>
                    <p className="truncate text-xs text-slate-400">
                      {scene.background} &middot; {scene.dialogue.length} line(s)
                    </p>
                  </button>
                  <div className="mt-2 flex flex-wrap gap-1.5 text-[11px]">
                    <button
                      type="button"
                      disabled={idx === 0}
                      onClick={() => moveScene(idx, -1)}
                      aria-label={`Move Scene ${scene.id} up`}
                      className="rounded border border-slate-700 px-2 py-0.5 text-slate-300 disabled:opacity-40"
                    >
                      Up
                    </button>
                    <button
                      type="button"
                      disabled={idx === doc.scenes.length - 1}
                      onClick={() => moveScene(idx, 1)}
                      aria-label={`Move Scene ${scene.id} down`}
                      className="rounded border border-slate-700 px-2 py-0.5 text-slate-300 disabled:opacity-40"
                    >
                      Down
                    </button>
                    <button
                      type="button"
                      disabled={doc.scenes.length <= 1}
                      onClick={() => deleteScene(idx)}
                      aria-label={`Delete Scene ${scene.id}`}
                      className="rounded border border-rose-700/60 px-2 py-0.5 text-rose-300 disabled:opacity-40"
                    >
                      Delete
                    </button>
                  </div>
                </div>
              );
            })}
          </div>
        </aside>

        <section className="space-y-6 rounded-xl border border-slate-800 bg-slate-900 p-5 lg:col-span-9">
          <h2 className="text-lg font-semibold text-white">Editing Scene {activeScene.id}</h2>

          <div className="grid gap-4 md:grid-cols-2">
            <div>
              <label htmlFor="scene-bg-select" className="block text-xs font-medium text-slate-300">
                Background
              </label>
              <div className="mt-1 flex items-center gap-3">
                {activeBg ? (
                  // eslint-disable-next-line @next/next/no-img-element
                  <img
                    src={apiClient.mediaUrl(activeBg.url)}
                    alt={activeBg.description}
                    className="h-12 w-20 shrink-0 rounded border border-slate-700 object-cover"
                  />
                ) : null}
                <select
                  id="scene-bg-select"
                  value={activeScene.background}
                  onChange={(e) => {
                    const chosen = bgByTag.get(e.target.value);
                    updateScene(activeSceneIndex, {
                      background: e.target.value,
                      time_of_day: chosen?.time_of_day ?? activeScene.time_of_day,
                    });
                  }}
                  className="w-full rounded-md border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white"
                >
                  {catalog.backgrounds.map((bg) => (
                    <option key={bg.tag} value={bg.tag}>
                      {bg.tag} ({bg.time_of_day})
                    </option>
                  ))}
                </select>
              </div>
            </div>

            <div className="grid grid-cols-2 gap-3">
              <div>
                <label
                  htmlFor="scene-camera-select"
                  className="block text-xs font-medium text-slate-300"
                >
                  Camera
                </label>
                <select
                  id="scene-camera-select"
                  value={activeScene.camera}
                  onChange={(e) =>
                    updateScene(activeSceneIndex, { camera: e.target.value as CameraPreset })
                  }
                  className="mt-1 w-full rounded-md border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white"
                >
                  {ALLOWED_CAMERAS.map((cam) => (
                    <option key={cam} value={cam}>
                      {cam}
                    </option>
                  ))}
                </select>
              </div>

              <div>
                <label
                  htmlFor="scene-tod-select"
                  className="block text-xs font-medium text-slate-300"
                >
                  Time of day
                </label>
                <select
                  id="scene-tod-select"
                  value={activeScene.time_of_day}
                  onChange={(e) =>
                    updateScene(activeSceneIndex, { time_of_day: e.target.value as TimeOfDay })
                  }
                  className="mt-1 w-full rounded-md border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white"
                >
                  {ALLOWED_TIME_OF_DAY.map((tod) => (
                    <option key={tod} value={tod}>
                      {tod}
                    </option>
                  ))}
                </select>
              </div>
            </div>

            <div>
              <label
                htmlFor="scene-music-select"
                className="block text-xs font-medium text-slate-300"
              >
                Background music
              </label>
              <select
                id="scene-music-select"
                value={activeScene.music ?? ""}
                onChange={(e) =>
                  updateScene(activeSceneIndex, {
                    music: e.target.value === "" ? null : e.target.value,
                  })
                }
                className="mt-1 w-full rounded-md border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white"
              >
                <option value="">None (silent)</option>
                {catalog.music.map((m) => (
                  <option key={m.tag} value={m.tag}>
                    {m.tag} ({m.mood})
                  </option>
                ))}
              </select>
            </div>

            <div>
              <span className="block text-xs font-medium text-slate-300">Sound effects (SFX)</span>
              <div className="mt-1.5 flex flex-wrap gap-2">
                {catalog.sfx.map((s) => {
                  const active = activeScene.sfx.includes(s.tag);
                  return (
                    <label
                      key={s.tag}
                      className={`inline-flex cursor-pointer items-center gap-1.5 rounded-md border px-2.5 py-1 text-xs ${
                        active
                          ? "border-sky-400 bg-sky-950/60 text-sky-200"
                          : "border-slate-700 bg-slate-950 text-slate-300"
                      }`}
                    >
                      <input
                        type="checkbox"
                        checked={active}
                        onChange={(e) => {
                          const nextSfx = e.target.checked
                            ? [...activeScene.sfx, s.tag]
                            : activeScene.sfx.filter((x) => x !== s.tag);
                          updateScene(activeSceneIndex, { sfx: nextSfx });
                        }}
                      />
                      {s.tag}
                    </label>
                  );
                })}
              </div>
            </div>
          </div>

          <div>
            <div className="mb-2 flex items-center justify-between">
              <h3 className="text-sm font-semibold text-white">
                Characters in scene ({activeScene.characters.length} / {MAX_CHARACTERS_PER_SCENE})
              </h3>
              <button
                type="button"
                disabled={activeScene.characters.length >= MAX_CHARACTERS_PER_SCENE}
                onClick={() => {
                  const unused =
                    catalog.characters.find(
                      (c) => !activeScene.characters.some((placed) => placed.id === c.id),
                    ) ?? catalog.characters[0];
                  if (!unused) {
                    return;
                  }
                  const usedPositions = new Set(activeScene.characters.map((c) => c.position));
                  const nextPos = ALLOWED_POSITIONS.find((p) => !usedPositions.has(p)) ?? "center";
                  updateScene(activeSceneIndex, {
                    characters: [
                      ...activeScene.characters,
                      {
                        id: unused.id,
                        position: nextPos,
                        pose: unused.default_pose,
                        expression: "neutral",
                      },
                    ],
                  });
                }}
                className="rounded-md bg-slate-800 px-2.5 py-1 text-xs font-semibold text-sky-300 hover:bg-slate-700 disabled:cursor-not-allowed disabled:opacity-40"
              >
                + Add Character
              </button>
            </div>

            <div className="space-y-2">
              {activeScene.characters.map((ch, charIdx) => {
                const manifest = charById.get(ch.id);
                const poses = manifest ? Object.keys(manifest.poses) : [ch.pose];
                const expressions = manifest ? Object.keys(manifest.expressions) : [ch.expression];
                return (
                  <div
                    key={`${ch.id}-${charIdx}`}
                    className="grid items-end gap-2 rounded-lg border border-slate-800 bg-slate-950 p-3 sm:grid-cols-4"
                  >
                    <div>
                      <label
                        htmlFor={`char-id-${charIdx}`}
                        className="block text-[11px] text-slate-400"
                      >
                        Character
                      </label>
                      <select
                        id={`char-id-${charIdx}`}
                        value={ch.id}
                        onChange={(e) => {
                          const nextManifest = charById.get(e.target.value);
                          const nextChars = activeScene.characters.map((item, idx) =>
                            idx === charIdx
                              ? {
                                  ...item,
                                  id: e.target.value,
                                  pose: nextManifest?.default_pose ?? item.pose,
                                  expression:
                                    nextManifest && "neutral" in nextManifest.expressions
                                      ? "neutral"
                                      : (Object.keys(nextManifest?.expressions ?? {})[0] ??
                                        item.expression),
                                }
                              : item,
                          );
                          updateScene(activeSceneIndex, { characters: nextChars });
                        }}
                        className="mt-1 w-full rounded border border-slate-700 bg-slate-900 px-2 py-1.5 text-xs text-white"
                      >
                        {catalog.characters.map((c) => (
                          <option key={c.id} value={c.id}>
                            {c.display_name} ({c.id})
                          </option>
                        ))}
                      </select>
                    </div>

                    <div>
                      <label
                        htmlFor={`char-pos-${charIdx}`}
                        className="block text-[11px] text-slate-400"
                      >
                        Position
                      </label>
                      <select
                        id={`char-pos-${charIdx}`}
                        value={ch.position}
                        onChange={(e) => {
                          const nextChars = activeScene.characters.map((item, idx) =>
                            idx === charIdx
                              ? { ...item, position: e.target.value as Position }
                              : item,
                          );
                          updateScene(activeSceneIndex, { characters: nextChars });
                        }}
                        className="mt-1 w-full rounded border border-slate-700 bg-slate-900 px-2 py-1.5 text-xs text-white"
                      >
                        {ALLOWED_POSITIONS.map((p) => (
                          <option key={p} value={p}>
                            {p}
                          </option>
                        ))}
                      </select>
                    </div>

                    <div>
                      <label
                        htmlFor={`char-pose-${charIdx}`}
                        className="block text-[11px] text-slate-400"
                      >
                        Pose
                      </label>
                      <select
                        id={`char-pose-${charIdx}`}
                        value={ch.pose}
                        onChange={(e) => {
                          const nextChars = activeScene.characters.map((item, idx) =>
                            idx === charIdx ? { ...item, pose: e.target.value } : item,
                          );
                          updateScene(activeSceneIndex, { characters: nextChars });
                        }}
                        className="mt-1 w-full rounded border border-slate-700 bg-slate-900 px-2 py-1.5 text-xs text-white"
                      >
                        {poses.map((pose) => (
                          <option key={pose} value={pose}>
                            {pose}
                          </option>
                        ))}
                      </select>
                    </div>

                    <div className="flex items-end gap-2">
                      <div className="flex-1">
                        <label
                          htmlFor={`char-expr-${charIdx}`}
                          className="block text-[11px] text-slate-400"
                        >
                          Expression
                        </label>
                        <select
                          id={`char-expr-${charIdx}`}
                          value={ch.expression}
                          onChange={(e) => {
                            const nextChars = activeScene.characters.map((item, idx) =>
                              idx === charIdx ? { ...item, expression: e.target.value } : item,
                            );
                            updateScene(activeSceneIndex, { characters: nextChars });
                          }}
                          className="mt-1 w-full rounded border border-slate-700 bg-slate-900 px-2 py-1.5 text-xs text-white"
                        >
                          {expressions.map((expr) => (
                            <option key={expr} value={expr}>
                              {expr}
                            </option>
                          ))}
                        </select>
                      </div>
                      <button
                        type="button"
                        onClick={() =>
                          updateScene(activeSceneIndex, {
                            characters: activeScene.characters.filter((_, i) => i !== charIdx),
                          })
                        }
                        aria-label={`Remove ${ch.id} from scene`}
                        className="rounded border border-rose-700/60 px-2 py-1.5 text-xs text-rose-300 hover:bg-rose-950/60"
                      >
                        Remove
                      </button>
                    </div>
                  </div>
                );
              })}
            </div>
          </div>

          <div>
            <div className="mb-2 flex items-center justify-between">
              <h3 className="text-sm font-semibold text-white">
                Dialogue lines ({activeScene.dialogue.length})
              </h3>
              <button
                type="button"
                onClick={() => {
                  const defaultSpeaker = activeScene.characters[0]?.id ?? NARRATOR_SPEAKER;
                  updateScene(activeSceneIndex, {
                    dialogue: [
                      ...activeScene.dialogue,
                      {
                        speaker: defaultSpeaker,
                        text: "",
                        emotion: "neutral",
                        action: null,
                      },
                    ],
                  });
                }}
                className="rounded-md bg-slate-800 px-2.5 py-1 text-xs font-semibold text-sky-300 hover:bg-slate-700"
              >
                + Add Line
              </button>
            </div>

            <div className="space-y-3">
              {activeScene.dialogue.map((line, lineIdx) => {
                const speakerOptions = [
                  NARRATOR_SPEAKER,
                  ...activeScene.characters.map((c) => c.id),
                ];
                if (!speakerOptions.includes(line.speaker)) {
                  speakerOptions.push(line.speaker);
                }
                const speakerManifest = charById.get(line.speaker);
                const actionPoses =
                  line.speaker !== NARRATOR_SPEAKER && speakerManifest
                    ? Object.keys(speakerManifest.poses)
                    : [];

                return (
                  <div
                    key={lineIdx}
                    className="space-y-2 rounded-lg border border-slate-800 bg-slate-950 p-3"
                  >
                    <div className="grid gap-2 sm:grid-cols-3">
                      <div>
                        <label
                          htmlFor={`line-speaker-${lineIdx}`}
                          className="block text-[11px] text-slate-400"
                        >
                          Speaker
                        </label>
                        <select
                          id={`line-speaker-${lineIdx}`}
                          value={line.speaker}
                          onChange={(e) => {
                            const nextSpeaker = e.target.value;
                            const nextLines = activeScene.dialogue.map((item, idx) =>
                              idx === lineIdx
                                ? {
                                    ...item,
                                    speaker: nextSpeaker,
                                    action: nextSpeaker === NARRATOR_SPEAKER ? null : item.action,
                                  }
                                : item,
                            );
                            updateScene(activeSceneIndex, { dialogue: nextLines });
                          }}
                          className="mt-1 w-full rounded border border-slate-700 bg-slate-900 px-2 py-1.5 text-xs text-white"
                        >
                          {speakerOptions.map((sp) => (
                            <option key={sp} value={sp}>
                              {sp}
                            </option>
                          ))}
                        </select>
                      </div>

                      <div>
                        <label
                          htmlFor={`line-emotion-${lineIdx}`}
                          className="block text-[11px] text-slate-400"
                        >
                          Emotion
                        </label>
                        <select
                          id={`line-emotion-${lineIdx}`}
                          value={line.emotion}
                          onChange={(e) => {
                            const nextLines = activeScene.dialogue.map((item, idx) =>
                              idx === lineIdx
                                ? { ...item, emotion: e.target.value as Emotion }
                                : item,
                            );
                            updateScene(activeSceneIndex, { dialogue: nextLines });
                          }}
                          className="mt-1 w-full rounded border border-slate-700 bg-slate-900 px-2 py-1.5 text-xs text-white"
                        >
                          {ALLOWED_EMOTIONS.map((em) => (
                            <option key={em} value={em}>
                              {em}
                            </option>
                          ))}
                        </select>
                      </div>

                      <div>
                        <label
                          htmlFor={`line-action-${lineIdx}`}
                          className="block text-[11px] text-slate-400"
                        >
                          Action pose (optional)
                        </label>
                        <select
                          id={`line-action-${lineIdx}`}
                          disabled={line.speaker === NARRATOR_SPEAKER}
                          value={line.action ?? ""}
                          onChange={(e) => {
                            const nextLines = activeScene.dialogue.map((item, idx) =>
                              idx === lineIdx
                                ? { ...item, action: e.target.value === "" ? null : e.target.value }
                                : item,
                            );
                            updateScene(activeSceneIndex, { dialogue: nextLines });
                          }}
                          className="mt-1 w-full rounded border border-slate-700 bg-slate-900 px-2 py-1.5 text-xs text-white disabled:opacity-40"
                        >
                          <option value="">Default scene pose</option>
                          {actionPoses.map((pose) => (
                            <option key={pose} value={pose}>
                              {pose}
                            </option>
                          ))}
                        </select>
                      </div>
                    </div>

                    <div>
                      <label
                        htmlFor={`line-text-${lineIdx}`}
                        className="block text-[11px] text-slate-400"
                      >
                        Dialogue text
                      </label>
                      <textarea
                        id={`line-text-${lineIdx}`}
                        rows={2}
                        value={line.text}
                        onChange={(e) => {
                          const nextLines = activeScene.dialogue.map((item, idx) =>
                            idx === lineIdx ? { ...item, text: e.target.value } : item,
                          );
                          updateScene(activeSceneIndex, { dialogue: nextLines });
                        }}
                        className="font-devanagari mt-1 w-full rounded border border-slate-700 bg-slate-900 p-2 text-sm text-white"
                      />
                    </div>

                    <div className="flex flex-wrap gap-2 text-[11px]">
                      <button
                        type="button"
                        disabled={lineIdx === 0}
                        onClick={() => {
                          const nextLines = [...activeScene.dialogue];
                          const moved = nextLines[lineIdx]!;
                          nextLines[lineIdx] = nextLines[lineIdx - 1]!;
                          nextLines[lineIdx - 1] = moved;
                          updateScene(activeSceneIndex, { dialogue: nextLines });
                        }}
                        className="rounded border border-slate-700 px-2 py-0.5 text-slate-300 disabled:opacity-40"
                      >
                        Move Up
                      </button>
                      <button
                        type="button"
                        disabled={lineIdx === activeScene.dialogue.length - 1}
                        onClick={() => {
                          const nextLines = [...activeScene.dialogue];
                          const moved = nextLines[lineIdx]!;
                          nextLines[lineIdx] = nextLines[lineIdx + 1]!;
                          nextLines[lineIdx + 1] = moved;
                          updateScene(activeSceneIndex, { dialogue: nextLines });
                        }}
                        className="rounded border border-slate-700 px-2 py-0.5 text-slate-300 disabled:opacity-40"
                      >
                        Move Down
                      </button>
                      <button
                        type="button"
                        disabled={activeScene.dialogue.length <= 1}
                        onClick={() =>
                          updateScene(activeSceneIndex, {
                            dialogue: activeScene.dialogue.filter((_, i) => i !== lineIdx),
                          })
                        }
                        className="rounded border border-rose-700/60 px-2 py-0.5 text-rose-300 disabled:opacity-40"
                      >
                        Delete Line
                      </button>
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        </section>
      </div>
    </div>
  );
}
