"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import React, { useState } from "react";
import { AlertBanner } from "@/components/AlertBanner";
import { AppShell } from "@/components/AppShell";
import { ApiError, apiClient } from "@/lib/api/client";
import type { ProjectResponse } from "@/lib/api/types";

function StatusBadge({ label, value }: { label: string; value: string | null | undefined }) {
  const display = value ?? "pending";
  const tone =
    display === "done" || display === "analyzed" || display === "voiced"
      ? "bg-emerald-950 text-emerald-200 border-emerald-600/50"
      : display === "failed" || display === "voice_failed" || display === "cancelled"
        ? "bg-rose-950 text-rose-200 border-rose-600/50"
        : display === "needs_review"
          ? "bg-amber-950 text-amber-200 border-amber-600/50"
          : "bg-slate-800 text-slate-300 border-slate-700";

  return (
    <span
      className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-xs ${tone}`}
    >
      <span className="text-slate-400">{label}:</span>
      <span className="font-medium">{display}</span>
    </span>
  );
}

export default function ProjectsHomePage() {
  const queryClient = useQueryClient();
  const [confirmDeleteProject, setConfirmDeleteProject] = useState<ProjectResponse | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  const projectsQuery = useQuery({
    queryKey: ["projects", "list"],
    queryFn: () => apiClient.projects.list({ limit: 50, offset: 0 }),
  });

  const deleteMutation = useMutation({
    mutationFn: (projectId: string) => apiClient.projects.delete(projectId),
    onSuccess: async () => {
      setConfirmDeleteProject(null);
      setActionError(null);
      await queryClient.invalidateQueries({ queryKey: ["projects", "list"] });
    },
    onError: (err) => {
      setActionError(err instanceof ApiError ? err.message : "Failed to delete project.");
    },
  });

  return (
    <AppShell
      title="Your Cartoon Projects"
      subtitle="Create a script project, review scenes & live preview, and render final MP4 episodes."
    >
      <div className="mb-6 flex flex-wrap items-center justify-between gap-3">
        <p className="text-sm text-slate-300">
          {projectsQuery.data ? `${projectsQuery.data.total} project(s)` : "Loading projects..."}
        </p>
        <Link
          href="/projects/new"
          className="rounded-lg bg-sky-500 px-4 py-2 text-sm font-semibold text-slate-950 transition hover:bg-sky-400 focus-visible:outline-2 focus-visible:outline-sky-300"
        >
          + New Project
        </Link>
      </div>

      {actionError ? (
        <div className="mb-4">
          <AlertBanner variant="error" message={actionError} />
        </div>
      ) : null}

      {confirmDeleteProject ? (
        <div
          role="dialog"
          aria-modal="true"
          aria-labelledby="delete-dialog-title"
          className="mb-6 rounded-xl border border-rose-500/60 bg-slate-900 p-5"
        >
          <h2 id="delete-dialog-title" className="text-base font-semibold text-white">
            Delete &ldquo;{confirmDeleteProject.title}&rdquo;?
          </h2>
          <p className="mt-1 text-sm text-slate-300">
            This permanently removes the project record, timelines, and rendered outputs.
          </p>
          <div className="mt-4 flex flex-wrap gap-3">
            <button
              type="button"
              disabled={deleteMutation.isPending}
              onClick={() => deleteMutation.mutate(confirmDeleteProject.id)}
              className="rounded-md bg-rose-600 px-4 py-2 text-xs font-semibold text-white hover:bg-rose-500 focus-visible:outline-2 focus-visible:outline-rose-300 disabled:opacity-60"
            >
              {deleteMutation.isPending ? "Deleting..." : "Confirm Delete"}
            </button>
            <button
              type="button"
              onClick={() => setConfirmDeleteProject(null)}
              className="rounded-md border border-slate-700 bg-slate-800 px-4 py-2 text-xs font-semibold text-slate-200 hover:bg-slate-700 focus-visible:outline-2 focus-visible:outline-sky-400"
            >
              Cancel
            </button>
          </div>
        </div>
      ) : null}

      {projectsQuery.isLoading ? (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {[1, 2, 3].map((n) => (
            <div
              key={n}
              className="h-44 animate-pulse rounded-xl border border-slate-800 bg-slate-900/60"
            />
          ))}
        </div>
      ) : projectsQuery.isError ? (
        <AlertBanner
          variant="error"
          title="Could not load projects"
          message={
            projectsQuery.error instanceof ApiError
              ? projectsQuery.error.message
              : "Unexpected error fetching project list."
          }
          actionLabel="Retry"
          onAction={() => void projectsQuery.refetch()}
        />
      ) : projectsQuery.data && projectsQuery.data.items.length === 0 ? (
        <div className="rounded-xl border border-dashed border-slate-700 bg-slate-900/50 p-10 text-center">
          <h2 className="text-lg font-semibold text-white">No projects yet</h2>
          <p className="mt-1 text-sm text-slate-300">
            Start by picking your cast and pasting a Hindi or English story script.
          </p>
          <Link
            href="/projects/new"
            className="mt-4 inline-block rounded-lg bg-sky-500 px-4 py-2 text-sm font-semibold text-slate-950 hover:bg-sky-400 focus-visible:outline-2 focus-visible:outline-sky-300"
          >
            Create First Project
          </Link>
        </div>
      ) : (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {projectsQuery.data?.items.map((project) => (
            <article
              key={project.id}
              className="flex flex-col justify-between rounded-xl border border-slate-800 bg-slate-900 p-5 shadow-sm"
            >
              <div>
                <div className="flex items-start justify-between gap-2">
                  <h2 className="line-clamp-2 text-lg font-semibold text-white">{project.title}</h2>
                  <span className="shrink-0 rounded bg-slate-800 px-2 py-0.5 text-xs uppercase text-slate-300">
                    {project.language}
                  </span>
                </div>
                <p className="mt-2 line-clamp-2 text-xs text-slate-400">{project.script}</p>

                <div className="mt-3 flex flex-wrap gap-1.5">
                  <StatusBadge label="Analysis" value={project.status} />
                  <StatusBadge label="Voice" value={project.voice_status} />
                  <StatusBadge label="Render" value={project.render_status} />
                </div>
              </div>

              <div className="mt-5 flex flex-wrap items-center justify-between gap-2 border-t border-slate-800 pt-3">
                <div className="flex flex-wrap gap-2">
                  <Link
                    href={`/projects/${project.id}/editor`}
                    className="rounded-md bg-slate-800 px-3 py-1.5 text-xs font-semibold text-sky-300 hover:bg-slate-700 focus-visible:outline-2 focus-visible:outline-sky-400"
                  >
                    Scene Editor
                  </Link>
                  <Link
                    href={`/projects/${project.id}/generate`}
                    className="rounded-md bg-sky-500/20 px-3 py-1.5 text-xs font-semibold text-sky-200 ring-1 ring-sky-500/40 hover:bg-sky-500/30 focus-visible:outline-2 focus-visible:outline-sky-400"
                  >
                    Generate Video
                  </Link>
                </div>
                <button
                  type="button"
                  onClick={() => setConfirmDeleteProject(project)}
                  aria-label={`Delete ${project.title}`}
                  className="rounded-md px-2.5 py-1.5 text-xs font-medium text-rose-300 hover:bg-rose-950/60 focus-visible:outline-2 focus-visible:outline-rose-400"
                >
                  Delete
                </button>
              </div>
            </article>
          ))}
        </div>
      )}
    </AppShell>
  );
}
