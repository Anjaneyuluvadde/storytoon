export const DEFAULT_API_BASE_URL = "http://localhost:8000";
export const DEFAULT_MAX_SCRIPT_WORDS = 20_000;
export const MAX_CHARACTERS_PER_SCENE = 3;
export const NARRATOR_SPEAKER = "narrator";
export const PREVIEW_FPS = 30;
export const PREVIEW_WIDTH = 1920;
export const PREVIEW_HEIGHT = 1080;

export function getApiBaseUrl(): string {
  const raw = process.env.NEXT_PUBLIC_API_URL?.trim();
  const base = raw && raw.length > 0 ? raw : DEFAULT_API_BASE_URL;
  return base.replace(/\/+$/, "");
}

export function getMaxScriptWords(): number {
  const raw = process.env.NEXT_PUBLIC_MAX_SCRIPT_WORDS?.trim();
  if (!raw) {
    return DEFAULT_MAX_SCRIPT_WORDS;
  }
  const parsed = Number(raw);
  if (!Number.isInteger(parsed) || parsed < 1) {
    return DEFAULT_MAX_SCRIPT_WORDS;
  }
  return parsed;
}

export function buildApiMediaUrl(relativePath: string): string {
  const trimmed = relativePath.trim();
  if (
    !trimmed.startsWith("/") ||
    trimmed.startsWith("//") ||
    trimmed.includes("..") ||
    trimmed.includes("\\") ||
    trimmed.includes("://")
  ) {
    throw new Error(`Unsafe relative media URL: '${relativePath}'.`);
  }
  return `${getApiBaseUrl()}${trimmed}`;
}
