import { describe, expect, it, vi } from "vitest";
import { ApiError, apiClient, configureApiClient } from "@/lib/api/client";
import type { AssetCatalog, SceneDocumentData } from "@/lib/api/types";
import { buildApiMediaUrl } from "@/lib/config";
import {
  buildPreviewTimelineForScene,
  createPreviewAssetResolver,
  validateCharacterUploadMetrics,
  validateSceneDocumentClient,
  validateScriptText,
} from "@/lib/validators/scene";

const SAMPLE_CATALOG: AssetCatalog = {
  characters: [
    {
      id: "ramu",
      display_name: "Ramu",
      voices: {
        azure: { voice_id: "hi-IN-MadhurNeural", language: "hi" },
      },
      default_pose: "standing",
      poses: {
        standing: "/media/assets/characters/ramu/poses/standing.png",
        pointing: "/media/assets/characters/ramu/poses/pointing.png",
      },
      expressions: {
        neutral: "/media/assets/characters/ramu/expressions/neutral.png",
        happy: "/media/assets/characters/ramu/expressions/happy.png",
      },
      mouth_open: "/media/assets/characters/ramu/expressions/mouth_open.png",
      mouth_closed: "/media/assets/characters/ramu/expressions/mouth_closed.png",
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
  sfx: [
    {
      tag: "birds",
      description: "Bird chirps",
      url: "/media/assets/sfx/birds.wav",
    },
  ],
};

describe("apiClient", () => {
  it("sends credentials, CSRF header on mutations, maps structured errors, and redirects on 401", async () => {
    const fetchMock = vi.fn(async () => {
      return new Response(
        JSON.stringify({
          error: { code: "validation_error", message: "Script too short." },
        }),
        { status: 422, headers: { "Content-Type": "application/json" } },
      );
    });
    const redirectMock = vi.fn();

    configureApiClient({
      baseUrl: "http://localhost:8000",
      fetchFn: fetchMock,
      onUnauthorized: redirectMock,
    });

    await expect(
      apiClient.projects.create({
        title: "Demo",
        script: "A script",
        selected_characters: ["ramu"],
        language: "hi",
      }),
    ).rejects.toMatchObject({
      status: 422,
      code: "validation_error",
      message: "Script too short.",
    });

    const firstCall = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(firstCall[0]).toBe("http://localhost:8000/projects");
    expect(firstCall[1].credentials).toBe("include");
    const headers = firstCall[1].headers as Headers;
    expect(headers.get("X-Requested-With")).toBe("XMLHttpRequest");

    // 401 triggers unauthorized callback cleanly.
    const unauthMock = vi.fn(async () => {
      return new Response(
        JSON.stringify({ error: { code: "unauthenticated", message: "Not logged in" } }),
        { status: 401, headers: { "Content-Type": "application/json" } },
      );
    });
    configureApiClient({
      baseUrl: "http://localhost:8000",
      fetchFn: unauthMock,
      onUnauthorized: redirectMock,
    });
    await expect(apiClient.projects.list()).rejects.toBeInstanceOf(ApiError);
    expect(redirectMock).toHaveBeenCalledTimes(1);
  });

  it("rejects unsafe media relative paths", () => {
    expect(buildApiMediaUrl("/media/assets/bg.png")).toBe(
      "http://localhost:8000/media/assets/bg.png",
    );
    expect(() => buildApiMediaUrl("http://evil.com/x.png")).toThrow();
    expect(() => buildApiMediaUrl("/media/../etc/passwd")).toThrow();
  });
});

describe("script & scene validators", () => {
  it("validates word counts and MAX_SCRIPT_WORDS", () => {
    const emptyRes = validateScriptText("   ", 10);
    expect(emptyRes.valid).toBe(false);

    const okRes = validateScriptText("नमस्ते दोस्त आज मौसम सुहावना है", 10);
    expect(okRes.valid).toBe(true);
    expect(okRes.wordCount).toBe(6);

    const tooLong = validateScriptText("word ".repeat(11), 10);
    expect(tooLong.valid).toBe(false);
    expect(tooLong.error).toContain("exceeding limit");
  });

  it("enforces max 3 characters, narrator exception, and asset consistency", () => {
    const validDoc: SceneDocumentData = {
      title: "Story",
      scenes: [
        {
          id: 1,
          background: "village_road_day",
          time_of_day: "day",
          camera: "static",
          music: "light_village",
          sfx: ["birds"],
          characters: [
            { id: "ramu", position: "left", pose: "standing", expression: "happy" },
            { id: "sita", position: "right", pose: "standing", expression: "neutral" },
          ],
          dialogue: [
            { speaker: "narrator", text: "सुबह हो गई।", emotion: "neutral", action: null },
            { speaker: "ramu", text: "सुप्रभात!", emotion: "happy", action: "pointing" },
          ],
        },
      ],
    };
    expect(validateSceneDocumentClient(validDoc, SAMPLE_CATALOG)).toEqual([]);

    const fourChars: SceneDocumentData = {
      ...validDoc,
      scenes: [
        {
          ...validDoc.scenes[0]!,
          characters: [
            { id: "ramu", position: "left", pose: "standing", expression: "neutral" },
            { id: "sita", position: "center", pose: "standing", expression: "neutral" },
            { id: "mohan", position: "right", pose: "standing", expression: "neutral" },
            { id: "rekha", position: "left", pose: "standing", expression: "neutral" },
          ],
        },
      ],
    };
    expect(validateSceneDocumentClient(fourChars, SAMPLE_CATALOG).join("\n")).toContain(
      "max allowed is 3",
    );

    const missingSpeaker: SceneDocumentData = {
      ...validDoc,
      scenes: [
        {
          ...validDoc.scenes[0]!,
          dialogue: [{ speaker: "mohan", text: "Hi", emotion: "neutral", action: null }],
        },
      ],
    };
    expect(validateSceneDocumentClient(missingSpeaker, SAMPLE_CATALOG).join("\n")).toContain(
      "must be present in scene characters",
    );
  });

  it("builds preview timeline with silent sentinel when unvoiced and project URL when voiced", () => {
    const scene = {
      id: 1,
      background: "village_road_day",
      time_of_day: "day" as const,
      camera: "static" as const,
      music: "light_village",
      sfx: ["birds"],
      characters: [
        { id: "ramu", position: "left" as const, pose: "standing", expression: "happy" },
      ],
      dialogue: [{ speaker: "ramu", text: "Hello world", emotion: "happy" as const, action: null }],
    };

    const unvoiced = buildPreviewTimelineForScene({
      scene,
      catalog: SAMPLE_CATALOG,
      hasUnsavedEdits: true,
    });
    expect(unvoiced.isEstimatedDuration).toBe(true);
    expect(unvoiced.hasVoiceAudio).toBe(false);
    expect(unvoiced.timeline.total_frames).toBeGreaterThan(36);

    const silentResolver = createPreviewAssetResolver("proj-1", {}, false);
    expect(silentResolver(unvoiced.timeline.scenes[0]!.lines[0]!.audio_path)).toBe("");
    expect(silentResolver("backgrounds/village_road_day.png")).toBe(
      "http://localhost:8000/media/assets/backgrounds/village_road_day.png",
    );

    const wavKey = `audio/${"a".repeat(64)}.wav`;
    const voicedResolver = createPreviewAssetResolver(
      "proj-1",
      { [wavKey]: `/projects/proj-1/media/audio/${"a".repeat(64)}.wav` },
      true,
    );
    expect(voicedResolver(wavKey)).toBe(
      `http://localhost:8000/projects/proj-1/media/audio/${"a".repeat(64)}.wav`,
    );
  });

  it("validates Character Studio PNG canvas dimensions and foot anchor tolerance", () => {
    expect(
      validateCharacterUploadMetrics([
        { label: "standing", width: 256, height: 384, lowestOpaqueRow: 370 },
        { label: "walking", width: 256, height: 384, lowestOpaqueRow: 372 },
      ]),
    ).toEqual([]);

    const errs = validateCharacterUploadMetrics([
      { label: "standing", width: 256, height: 384, lowestOpaqueRow: 370 },
      { label: "walking", width: 256, height: 384, lowestOpaqueRow: 375 },
    ]);
    expect(errs[0]).toContain("foot anchor");
  });
});
