import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import React from "react";
import { describe, expect, it, vi } from "vitest";
import { GeneratePanel } from "@/components/GeneratePanel";
import { SceneEditor } from "@/components/SceneEditor";
import { configureApiClient } from "@/lib/api/client";
import type { AssetCatalog, ProjectResponse, ProjectStatusResponse } from "@/lib/api/types";

const MOCK_CATALOG: AssetCatalog = {
  characters: [
    {
      id: "ramu",
      display_name: "Ramu",
      voices: {},
      default_pose: "standing",
      poses: {
        standing: "/media/assets/characters/ramu/poses/standing.png",
        pointing: "/media/assets/characters/ramu/poses/pointing.png",
      },
      expressions: {
        neutral: "/media/assets/characters/ramu/expressions/neutral.png",
        happy: "/media/assets/characters/ramu/expressions/happy.png",
      },
      mouth_open: null,
      mouth_closed: null,
    },
    {
      id: "sita",
      display_name: "Sita",
      voices: {},
      default_pose: "standing",
      poses: { standing: "/media/assets/characters/sita/poses/standing.png" },
      expressions: { neutral: "/media/assets/characters/sita/expressions/neutral.png" },
      mouth_open: null,
      mouth_closed: null,
    },
    {
      id: "mohan",
      display_name: "Mohan",
      voices: {},
      default_pose: "standing",
      poses: { standing: "/media/assets/characters/mohan/poses/standing.png" },
      expressions: { neutral: "/media/assets/characters/mohan/expressions/neutral.png" },
      mouth_open: null,
      mouth_closed: null,
    },
    {
      id: "rekha",
      display_name: "Rekha",
      voices: {},
      default_pose: "standing",
      poses: { standing: "/media/assets/characters/rekha/poses/standing.png" },
      expressions: { neutral: "/media/assets/characters/rekha/expressions/neutral.png" },
      mouth_open: null,
      mouth_closed: null,
    },
  ],
  backgrounds: [
    {
      tag: "village_road_day",
      description: "Village road",
      time_of_day: "day",
      indoor_outdoor: "outdoor",
      url: "/media/assets/backgrounds/village_road_day.png",
    },
  ],
  music: [
    {
      tag: "light_village",
      description: "Light loop",
      mood: "warm",
      url: "/media/assets/music/light_village.wav",
    },
  ],
  sfx: [{ tag: "birds", description: "Birds", url: "/media/assets/sfx/birds.wav" }],
};

const BASE_PROJECT: ProjectResponse = {
  id: "11111111-1111-1111-1111-111111111111",
  user_id: "22222222-2222-2222-2222-222222222222",
  title: "Hindi Test Story",
  script: "रामू और सीता",
  language: "hi",
  selected_characters: ["ramu", "sita"],
  status: "analyzed",
  voice_status: null,
  render_status: null,
  render_quality: null,
  render_scenes_done: 0,
  render_scenes_total: 0,
  render_output_key: null,
  render_error: null,
  job_type: null,
  job_stage: null,
  job_percent: 0,
  job_error: null,
  scene_json: {
    title: "Hindi Test Story",
    scenes: [
      {
        id: 1,
        background: "village_road_day",
        time_of_day: "day",
        camera: "static",
        music: "light_village",
        sfx: ["birds"],
        characters: [{ id: "ramu", position: "left", pose: "standing", expression: "happy" }],
        dialogue: [
          { speaker: "narrator", text: "सुबह हो गई।", emotion: "neutral", action: null },
          { speaker: "ramu", text: "सुप्रभात!", emotion: "happy", action: null },
        ],
      },
    ],
  },
  audio_urls: {},
  timeline_json: null,
  warnings: [],
  error_message: null,
  created_at: "2026-12-03T00:00:00Z",
  updated_at: "2026-12-03T00:00:00Z",
};

describe("SceneEditor component", () => {
  it("validates max 3 characters, allows narrator, blocks empty text, and calls onSaveScenes", async () => {
    const onSave = vi.fn(async () => {});
    render(
      <SceneEditor
        project={BASE_PROJECT}
        catalog={MOCK_CATALOG}
        onSaveScenes={onSave}
        PreviewComponent={({ scene }) => (
          <div data-testid="mock-player">Preview Scene {scene.id}</div>
        )}
      />,
    );

    const saveBtn = screen.getByRole("button", { name: /save edits/i });
    expect(saveBtn).toBeEnabled();

    // Add 2 more characters (total 3): Add Character button disables at 3/3.
    const addCharBtn = screen.getByRole("button", { name: /\+ add character/i });
    fireEvent.click(addCharBtn);
    fireEvent.click(addCharBtn);
    expect(screen.getByText(/characters in scene \(3 \/ 3\)/i)).toBeInTheDocument();
    expect(addCharBtn).toBeDisabled();

    // Clear line text -> validation alert appears and Save disables.
    const textInput = screen.getByLabelText("Dialogue text", {
      selector: "#line-text-0",
    });
    fireEvent.change(textInput, { target: { value: "   " } });
    expect(screen.getByRole("alert")).toHaveTextContent("dialogue text must not be empty");
    expect(saveBtn).toBeDisabled();

    // Fix text -> Unsaved changes badge + Save enabled -> Preview toggle renders mock player.
    fireEvent.change(textInput, { target: { value: "नई सुबह!" } });
    expect(screen.getByText(/unsaved changes/i)).toBeInTheDocument();
    expect(saveBtn).toBeEnabled();

    fireEvent.click(screen.getByRole("button", { name: /preview scene/i }));
    expect(screen.getByTestId("mock-player")).toHaveTextContent("Preview Scene 1");

    fireEvent.click(saveBtn);
    await waitFor(() => expect(onSave).toHaveBeenCalledTimes(1));
  });
});

describe("GeneratePanel component with mocked fetch", () => {
  it("starts generation, polls status to done, renders video & handles failure retry + cancel", async () => {
    let pollStep = 0;
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/generate") && init?.method === "POST") {
        const body: ProjectStatusResponse = {
          project_id: BASE_PROJECT.id,
          job_type: "generate",
          stage: "queued",
          percent: 5,
          scenes_done: 0,
          scenes_total: 2,
          analysis_status: "analyzed",
          voice_status: null,
          render_status: "queued",
          error: null,
          download_url: null,
          is_stale: false,
        };
        return new Response(JSON.stringify(body), {
          status: 202,
          headers: { "Content-Type": "application/json" },
        });
      }
      if (url.endsWith("/status")) {
        pollStep += 1;
        const body: ProjectStatusResponse =
          pollStep === 1
            ? {
                project_id: BASE_PROJECT.id,
                job_type: "generate",
                stage: "rendering_scenes",
                percent: 70,
                scenes_done: 1,
                scenes_total: 2,
                analysis_status: "analyzed",
                voice_status: "voiced",
                render_status: "rendering",
                error: null,
                download_url: null,
                is_stale: false,
              }
            : {
                project_id: BASE_PROJECT.id,
                job_type: "generate",
                stage: "done",
                percent: 100,
                scenes_done: 2,
                scenes_total: 2,
                analysis_status: "analyzed",
                voice_status: "voiced",
                render_status: "done",
                error: null,
                download_url: `/projects/${BASE_PROJECT.id}/render/download`,
                is_stale: false,
              };
        return new Response(JSON.stringify(body), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      if (url.endsWith("/cancel") && init?.method === "POST") {
        const body: ProjectStatusResponse = {
          project_id: BASE_PROJECT.id,
          job_type: "generate",
          stage: "cancelled",
          percent: 50,
          scenes_done: 1,
          scenes_total: 2,
          analysis_status: "analyzed",
          voice_status: "voiced",
          render_status: "cancelled",
          error: "Cancelled by user.",
          download_url: null,
          is_stale: false,
        };
        return new Response(JSON.stringify(body), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      throw new Error(`Unexpected fetch URL: ${url}`);
    });

    configureApiClient({
      baseUrl: "http://localhost:8000",
      fetchFn: fetchMock,
      onUnauthorized: vi.fn(),
    });

    const initialStatus: ProjectStatusResponse = {
      project_id: BASE_PROJECT.id,
      job_type: null,
      stage: null,
      percent: 0,
      scenes_done: 0,
      scenes_total: 0,
      analysis_status: "analyzed",
      voice_status: null,
      render_status: null,
      error: null,
      download_url: null,
      is_stale: false,
    };

    render(
      <GeneratePanel
        projectId={BASE_PROJECT.id}
        projectTitle={BASE_PROJECT.title}
        projectStatus="analyzed"
        initialStatus={initialStatus}
        pollIntervalMs={20}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: /generate video/i }));

    await waitFor(() => {
      expect(screen.getByRole("link", { name: /download mp4/i })).toBeInTheDocument();
    });
    expect(screen.getByRole("progressbar")).toHaveAttribute("aria-valuenow", "100");
    expect(pollStep).toBeGreaterThanOrEqual(2);
  });

  it("displays failed error and allows retry", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/generate") && init?.method === "POST") {
        const body: ProjectStatusResponse = {
          project_id: BASE_PROJECT.id,
          job_type: "generate",
          stage: "queued",
          percent: 5,
          scenes_done: 0,
          scenes_total: 1,
          analysis_status: "analyzed",
          voice_status: null,
          render_status: "queued",
          error: null,
          download_url: null,
          is_stale: false,
        };
        return new Response(JSON.stringify(body), { status: 202 });
      }
      const body: ProjectStatusResponse = {
        project_id: BASE_PROJECT.id,
        job_type: "generate",
        stage: "done",
        percent: 100,
        scenes_done: 1,
        scenes_total: 1,
        analysis_status: "analyzed",
        voice_status: "voiced",
        render_status: "done",
        error: null,
        download_url: `/projects/${BASE_PROJECT.id}/render/download`,
        is_stale: false,
      };
      return new Response(JSON.stringify(body), { status: 200 });
    });

    configureApiClient({ baseUrl: "http://localhost:8000", fetchFn: fetchMock });

    const failedInitial: ProjectStatusResponse = {
      project_id: BASE_PROJECT.id,
      job_type: "generate",
      stage: "failed",
      percent: 40,
      scenes_done: 0,
      scenes_total: 1,
      analysis_status: "analyzed",
      voice_status: "voice_failed",
      render_status: "failed",
      error: "Scene 1 audio synthesis failed.",
      download_url: null,
      is_stale: false,
    };

    render(
      <GeneratePanel
        projectId={BASE_PROJECT.id}
        projectTitle={BASE_PROJECT.title}
        projectStatus="analyzed"
        initialStatus={failedInitial}
        pollIntervalMs={20}
      />,
    );

    expect(screen.getByRole("alert")).toHaveTextContent("Scene 1 audio synthesis failed.");
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    await waitFor(() => {
      expect(screen.getByRole("link", { name: /download mp4/i })).toBeInTheDocument();
    });
  });

  it("applies backoff on polling errors and cancels active jobs", async () => {
    let statusCalls = 0;
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/status")) {
        statusCalls += 1;
        return new Response(
          JSON.stringify({
            error: { code: "service_unavailable", message: "Temporary outage" },
          }),
          { status: 503, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.endsWith("/cancel") && init?.method === "POST") {
        const body: ProjectStatusResponse = {
          project_id: BASE_PROJECT.id,
          job_type: "generate",
          stage: "cancelled",
          percent: 30,
          scenes_done: 1,
          scenes_total: 3,
          analysis_status: "analyzed",
          voice_status: "voiced",
          render_status: "cancelled",
          error: "Cancelled by user.",
          download_url: null,
          is_stale: false,
        };
        return new Response(JSON.stringify(body), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      throw new Error(`Unexpected URL: ${url}`);
    });

    configureApiClient({ baseUrl: "http://localhost:8000", fetchFn: fetchMock });

    const runningInitial: ProjectStatusResponse = {
      project_id: BASE_PROJECT.id,
      job_type: "generate",
      stage: "rendering_scenes",
      percent: 30,
      scenes_done: 1,
      scenes_total: 3,
      analysis_status: "analyzed",
      voice_status: "voiced",
      render_status: "rendering",
      error: null,
      download_url: null,
      is_stale: false,
    };

    render(
      <GeneratePanel
        projectId={BASE_PROJECT.id}
        projectTitle={BASE_PROJECT.title}
        projectStatus="analyzed"
        initialStatus={runningInitial}
        pollIntervalMs={15}
      />,
    );

    await waitFor(() => expect(statusCalls).toBeGreaterThanOrEqual(1));
    expect(screen.getByRole("status")).toHaveTextContent(/retrying in/i);

    fireEvent.click(screen.getByRole("button", { name: /cancel render/i }));
    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "Cancelled" })).toBeInTheDocument();
    });
  });
});
