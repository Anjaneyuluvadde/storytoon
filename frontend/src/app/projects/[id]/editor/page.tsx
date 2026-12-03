"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useParams } from "next/navigation";
import React from "react";
import { AlertBanner } from "@/components/AlertBanner";
import { AppShell } from "@/components/AppShell";
import { SceneEditor } from "@/components/SceneEditor";
import { ApiError, apiClient } from "@/lib/api/client";
import type { SceneDocumentData } from "@/lib/api/types";

export default function ProjectEditorPage() {
  const params = useParams<{ id: string }>();
  const projectId = params.id;
  const queryClient = useQueryClient();

  const projectQuery = useQuery({
    queryKey: ["projects", "detail", projectId],
    queryFn: () => apiClient.projects.get(projectId),
  });

  const timelineQuery = useQuery({
    queryKey: ["projects", "timeline", projectId],
    queryFn: () => apiClient.projects.getTimeline(projectId),
    enabled:
      projectQuery.data?.timeline_json !== null && projectQuery.data?.voice_status === "voiced",
    retry: false,
  });

  const catalogQuery = useQuery({
    queryKey: ["assets", "catalog"],
    queryFn: async () => {
      const [characters, backgrounds, music, sfx] = await Promise.all([
        apiClient.assets.listCharacters(),
        apiClient.assets.listBackgrounds(),
        apiClient.assets.listMusic(),
        apiClient.assets.listSfx(),
      ]);
      return { characters, backgrounds, music, sfx };
    },
  });

  const saveMutation = useMutation({
    mutationFn: (payload: SceneDocumentData) =>
      apiClient.projects.saveScenes(projectId, {
        title: payload.title,
        scenes: payload.scenes as unknown as Array<Record<string, unknown>>,
      }),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ["projects", "detail", projectId] });
      await queryClient.invalidateQueries({ queryKey: ["projects", "timeline", projectId] });
    },
  });

  const isLoading = projectQuery.isLoading || catalogQuery.isLoading;
  const error = projectQuery.error ?? catalogQuery.error;

  return (
    <AppShell
      title={projectQuery.data ? `Scene Editor — ${projectQuery.data.title}` : "Scene Editor"}
      subtitle="Review background, cast, dialogue, camera & audio before voice synthesis and MP4 render."
    >
      <div className="mb-4">
        <Link href="/" className="text-xs font-medium text-sky-400 hover:underline">
          &larr; Back to Projects
        </Link>
      </div>

      {isLoading ? (
        <div className="h-72 animate-pulse rounded-xl border border-slate-800 bg-slate-900" />
      ) : error ? (
        <AlertBanner
          variant="error"
          title="Could not load scene editor"
          message={error instanceof ApiError ? error.message : "Failed to load project or catalog."}
          actionLabel="Retry"
          onAction={() => {
            void projectQuery.refetch();
            void catalogQuery.refetch();
          }}
        />
      ) : projectQuery.data && catalogQuery.data ? (
        <SceneEditor
          key={`${projectQuery.data.id}-${projectQuery.data.updated_at}`}
          project={projectQuery.data}
          catalog={catalogQuery.data}
          serverTimeline={timelineQuery.data?.timeline ?? null}
          saving={saveMutation.isPending}
          saveError={
            saveMutation.isError
              ? saveMutation.error instanceof ApiError
                ? saveMutation.error.message
                : "Failed to save scenes."
              : null
          }
          onSaveScenes={async (payload) => {
            await saveMutation.mutateAsync(payload);
          }}
        />
      ) : null}
    </AppShell>
  );
}
