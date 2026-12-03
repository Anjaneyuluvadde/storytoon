"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useRouter } from "next/navigation";
import React, { useMemo, useState } from "react";
import { AlertBanner } from "@/components/AlertBanner";
import { AppShell } from "@/components/AppShell";
import { ApiError, apiClient } from "@/lib/api/client";
import type { ProjectLanguage } from "@/lib/api/types";
import { getMaxScriptWords } from "@/lib/config";
import { validateScriptText } from "@/lib/validators/scene";

export default function NewProjectPage() {
  const router = useRouter();
  const maxScriptWords = getMaxScriptWords();

  const [title, setTitle] = useState("");
  const [language, setLanguage] = useState<ProjectLanguage>("auto");
  const [selectedCharacters, setSelectedCharacters] = useState<string[]>([]);
  const [script, setScript] = useState("");
  const [phaseLabel, setPhaseLabel] = useState<string | null>(null);
  const [submitError, setSubmitError] = useState<string | null>(null);

  const charactersQuery = useQuery({
    queryKey: ["assets", "characters"],
    queryFn: () => apiClient.assets.listCharacters(),
  });

  const scriptStats = useMemo(
    () => validateScriptText(script, maxScriptWords),
    [script, maxScriptWords],
  );

  function toggleCharacter(charId: string) {
    setSelectedCharacters((prev) =>
      prev.includes(charId) ? prev.filter((id) => id !== charId) : [...prev, charId],
    );
  }

  async function handleSubmit(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    setSubmitError(null);

    if (!title.trim()) {
      setSubmitError("Please enter a project title.");
      return;
    }
    if (selectedCharacters.length === 0) {
      setSubmitError("Select at least one character for this story.");
      return;
    }
    if (!scriptStats.valid) {
      setSubmitError(scriptStats.error ?? "Script validation failed.");
      return;
    }

    try {
      setPhaseLabel("Creating project...");
      const created = await apiClient.projects.create({
        title: title.trim(),
        script: script.trim(),
        selected_characters: selectedCharacters,
        language,
      });

      setPhaseLabel("Analyzing script into scenes...");
      await apiClient.projects.analyze(created.id);
      router.push(`/projects/${created.id}/editor`);
    } catch (err) {
      setPhaseLabel(null);
      setSubmitError(
        err instanceof ApiError ? err.message : "Failed to create or analyze project.",
      );
    }
  }

  const isBusy = phaseLabel !== null;

  return (
    <AppShell
      title="New Cartoon Project"
      subtitle="Pick your cast, paste a Hindi or English script, and analyze it into animated scenes."
    >
      <form onSubmit={handleSubmit} className="space-y-8" noValidate>
        {submitError ? <AlertBanner variant="error" message={submitError} /> : null}

        <div className="grid gap-6 md:grid-cols-2">
          <div>
            <label htmlFor="project-title" className="block text-sm font-medium text-slate-200">
              Project title
            </label>
            <input
              id="project-title"
              type="text"
              maxLength={200}
              required
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              placeholder="e.g., रामू की गरम चाय"
              className="font-devanagari mt-1.5 w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-sm text-white placeholder-slate-500 focus-visible:outline-2 focus-visible:outline-sky-400"
            />
          </div>

          <div>
            <label htmlFor="project-language" className="block text-sm font-medium text-slate-200">
              Script &amp; narration language
            </label>
            <select
              id="project-language"
              value={language}
              onChange={(e) => setLanguage(e.target.value as ProjectLanguage)}
              className="mt-1.5 w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-sm text-white focus-visible:outline-2 focus-visible:outline-sky-400"
            >
              <option value="auto">Auto-detect per line (Hindi / English)</option>
              <option value="hi">Hindi (hi)</option>
              <option value="en">English (en)</option>
            </select>
          </div>
        </div>

        <section aria-labelledby="picker-heading">
          <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 id="picker-heading" className="text-base font-semibold text-white">
                Select characters ({selectedCharacters.length} chosen)
              </h2>
              <p className="text-xs text-slate-400">
                Choose the cast allowed in scene breakdown. Need another character?{" "}
                <Link href="/studio" className="text-sky-400 hover:underline">
                  Add one in Character Studio
                </Link>
                .
              </p>
            </div>
          </div>

          {charactersQuery.isLoading ? (
            <div className="grid gap-3 sm:grid-cols-2 md:grid-cols-3 lg:grid-cols-4">
              {[1, 2].map((n) => (
                <div
                  key={n}
                  className="h-36 animate-pulse rounded-xl border border-slate-800 bg-slate-900"
                />
              ))}
            </div>
          ) : charactersQuery.isError ? (
            <AlertBanner
              variant="error"
              message={
                charactersQuery.error instanceof ApiError
                  ? charactersQuery.error.message
                  : "Could not load characters."
              }
              actionLabel="Retry"
              onAction={() => void charactersQuery.refetch()}
            />
          ) : charactersQuery.data && charactersQuery.data.length === 0 ? (
            <AlertBanner
              variant="info"
              message="No characters found in library. Upload one in Character Studio."
            />
          ) : (
            <div className="grid gap-3 sm:grid-cols-2 md:grid-cols-3 lg:grid-cols-4">
              {charactersQuery.data?.map((char) => {
                const selected = selectedCharacters.includes(char.id);
                const posePath =
                  char.poses[char.default_pose] ?? Object.values(char.poses)[0] ?? "";
                const voiceLabels = Object.entries(char.voices ?? {}).map(
                  ([prov, cfg]) => `${prov}: ${cfg.voice_id}`,
                );
                return (
                  <button
                    key={char.id}
                    type="button"
                    aria-pressed={selected}
                    onClick={() => toggleCharacter(char.id)}
                    className={`flex items-center gap-3 rounded-xl border p-3 text-left transition focus-visible:outline-2 focus-visible:outline-sky-400 ${
                      selected
                        ? "border-sky-400 bg-sky-950/50 ring-1 ring-sky-400/50"
                        : "border-slate-800 bg-slate-900 hover:border-slate-700"
                    }`}
                  >
                    {posePath ? (
                      // eslint-disable-next-line @next/next/no-img-element
                      <img
                        src={apiClient.mediaUrl(posePath)}
                        alt={`${char.display_name} preview`}
                        className="h-20 w-14 shrink-0 rounded bg-slate-950 object-contain p-1"
                      />
                    ) : null}
                    <div className="min-w-0 flex-1">
                      <p className="truncate text-sm font-semibold text-white">
                        {char.display_name}
                      </p>
                      <p className="text-xs text-slate-400">@{char.id}</p>
                      <p className="mt-1 truncate text-[11px] text-slate-300">
                        {voiceLabels.length > 0 ? voiceLabels.join(" | ") : "Fake/Offline voice"}
                      </p>
                      <span className="mt-1.5 inline-block text-[11px] font-semibold text-sky-400">
                        {selected ? "Selected" : "Click to select"}
                      </span>
                    </div>
                  </button>
                );
              })}
            </div>
          )}
        </section>

        <section>
          <div className="mb-1.5 flex flex-wrap items-center justify-between gap-2">
            <label htmlFor="story-script" className="text-sm font-medium text-slate-200">
              Story script
            </label>
            <div className="flex flex-wrap gap-3 text-xs text-slate-300">
              <span>
                Words:{" "}
                <strong
                  className={
                    scriptStats.wordCount > maxScriptWords ? "text-rose-400" : "text-slate-100"
                  }
                >
                  {scriptStats.wordCount.toLocaleString()}
                </strong>{" "}
                / {maxScriptWords.toLocaleString()}
              </span>
              <span>Estimated runtime: {scriptStats.estimatedMinutesLabel}</span>
            </div>
          </div>

          <textarea
            id="story-script"
            rows={10}
            value={script}
            onChange={(e) => setScript(e.target.value)}
            placeholder="Write or paste your story script here (Devanagari or English supported)..."
            className="font-devanagari w-full rounded-lg border border-slate-700 bg-slate-900 p-3 text-base leading-relaxed text-white placeholder-slate-500 focus-visible:outline-2 focus-visible:outline-sky-400"
          />
          {script.length > 0 && !scriptStats.valid && scriptStats.error ? (
            <p className="mt-1.5 text-xs text-rose-400" role="alert">
              {scriptStats.error}
            </p>
          ) : null}
        </section>

        <div className="flex flex-wrap items-center gap-4">
          <button
            type="submit"
            disabled={
              isBusy || !title.trim() || selectedCharacters.length === 0 || !scriptStats.valid
            }
            className="rounded-lg bg-sky-500 px-5 py-2.5 text-sm font-semibold text-slate-950 transition hover:bg-sky-400 focus-visible:outline-2 focus-visible:outline-sky-300 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {phaseLabel ?? "Analyze Script & Create Project"}
          </button>
          <Link
            href="/"
            className="text-sm text-slate-300 hover:text-white focus-visible:outline-2 focus-visible:outline-sky-400"
          >
            Cancel
          </Link>
        </div>
      </form>
    </AppShell>
  );
}
