// Browser-safe shared entrypoint consumed by both renderer and frontend @remotion/player.
// Never import Node APIs (fs, path, child_process) in this file or its transitive imports.
export { SceneComposition, type SceneCompositionProps } from "./compositions/SceneComposition.tsx";
export { ANIMATION_CONFIG, RENDER_SAFETY_LIMITS } from "./config/animation.ts";
export type { AssetResolver } from "./lib/assets.ts";
export {
  validateTimelineDocument,
  TimelineValidationError,
  type AllowedFps,
  type CameraType,
  type Emotion,
  type Position,
  type RenderQuality,
  type TimeOfDay,
  type TimelineCharacter,
  type TimelineDocument,
  type TimelineLine,
  type TimelineScene,
} from "./lib/timeline.ts";
