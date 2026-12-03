"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useParams } from "next/navigation";
import React from "react";
import { AlertBanner } from "@/components/AlertBanner";
import { AppShell } from "@/components/AppShell";
import { GeneratePanel } from "@/components/GeneratePanel";
import { ApiError, apiClient } from "@/lib/api/client";

export default function ProjectGeneratePage() {
  const params = useParams<{ id: string }>();
  const projectId = params.id;

  const projectQuery = useQuery({
    queryKey: ["projects", "detail", projectId],
    queryFn: () => apiClient.projects.get(projectId),
  });

  const statusQuery = useQuery({
    queryKey: ["projects", "status", projectId],
    queryFn: () => apiClient.projects.getStatus(projectId),
  });

  const isLoading = projectQuery.isLoading || statusQuery.isLoading;
  const error = projectQuery.error ?? statusQuery.error;

  return (
    <AppShell
      title={projectQuery.data ? `Generate Video — ${projectQuery.data.title}` : "Generate Video"}
      subtitle="Run voice synthesis, timeline assembly, and Remotion MP4 rendering with live progress."
    >
      <div className="mb-4 flex flex-wrap gap-4 text-xs">
        <Link href="/" className="font-medium text-sky-400 hover:underline">
          &larr; Back to Projects
        </Link>
        <Link
          href={`/projects/${projectId}/editor`}
          className="font-medium text-slate-300 hover:text-white hover:underline"
        >
          Open Scene Editor
        </Link>
      </div>

      {isLoading ? (
        <div className="h-64 animate-pulse rounded-xl border border-slate-800 bg-slate-900" />
      ) : error ? (
        <AlertBanner
          variant="error"
          title="Could not load project render status"
          message={error instanceof ApiError ? error.message : "Failed to fetch project status."}
          actionLabel="Retry"
          onAction={() => {
            void projectQuery.refetch();
            void statusQuery.refetch();
          }}
        />
      ) : projectQuery.data && statusQuery.data ? (
        <GeneratePanel
          projectId={projectId}
          projectTitle={projectQuery.data.title}
          projectStatus={projectQuery.data.status}
          initialStatus={statusQuery.data}
        />
      ) : null}
    </AppShell>
  );
}
