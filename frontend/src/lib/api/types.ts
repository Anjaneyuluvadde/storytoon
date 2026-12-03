import type { components } from "./schema";

export type UserResponse = components["schemas"]["UserResponse"];
export type LogoutResponse = components["schemas"]["LogoutResponse"];
export type RegisterRequest = components["schemas"]["RegisterRequest"];
export type LoginRequest = components["schemas"]["LoginRequest"];
export interface ErrorEnvelope {
  error: {
    code: string;
    message: string;
  };
}

export type CharacterResponse = components["schemas"]["CharacterResponse"];
export type BackgroundResponse = components["schemas"]["BackgroundResponse"];
export type MusicResponse = components["schemas"]["MusicResponse"];
export type SfxResponse = components["schemas"]["SfxResponse"];

export type ProjectResponse = components["schemas"]["ProjectResponse"];
export type ProjectListResponse = components["schemas"]["ProjectListResponse"];
export type ProjectCreate = components["schemas"]["ProjectCreate"];
export type ProjectUpdate = components["schemas"]["ProjectUpdate"];
export type ProjectScenesUpdate = components["schemas"]["ProjectScenesUpdate"];
export type TimelineResponse = components["schemas"]["TimelineResponse"];
export type TimelineDocumentSchema = components["schemas"]["TimelineDocument"];
export type RenderProjectRequest = components["schemas"]["RenderProjectRequest"];
export type GenerateProjectRequest = components["schemas"]["GenerateProjectRequest"];
export type RenderStatusResponse = components["schemas"]["RenderStatusResponse"];
export type ProjectStatusResponse = components["schemas"]["ProjectStatusResponse"];

export type ProjectLanguage = "auto" | "hi" | "en";
export type RenderQuality = "draft" | "final";
export type Position = "left" | "center" | "right";
export type CameraPreset = "static" | "slow_zoom_in" | "slow_zoom_out" | "pan_left" | "pan_right";
export type TimeOfDay = "day" | "evening" | "night" | "indoor";
export type Emotion = "neutral" | "happy" | "angry" | "sad" | "surprised";

export interface SceneDialogueLine {
  speaker: string;
  text: string;
  emotion: Emotion;
  action: string | null;
  audio_path?: string | null;
  duration_sec?: number | null;
  start_sec?: number | null;
  start_frame?: number | null;
  end_frame?: number | null;
}

export interface SceneCharacterPlacement {
  id: string;
  position: Position;
  pose: string;
  expression: string;
}

export interface SceneItem {
  id: number;
  background: string;
  time_of_day: TimeOfDay;
  camera: CameraPreset;
  music: string | null;
  sfx: string[];
  characters: SceneCharacterPlacement[];
  dialogue: SceneDialogueLine[];
}

export interface SceneDocumentData {
  title: string;
  scenes: SceneItem[];
}

export interface AssetCatalog {
  characters: CharacterResponse[];
  backgrounds: BackgroundResponse[];
  music: MusicResponse[];
  sfx: SfxResponse[];
}
