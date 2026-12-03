export interface FontSubsetSpec {
  readonly family: string;
  readonly weight: string;
  readonly style: string;
  readonly sourceFileName: string;
  readonly stagedKey: string;
  readonly unicodeRange: string;
}

export const RENDER_SAFETY_LIMITS = {
  defaultConcurrency: 1,
  maxConcurrency: 2,
  defaultWorkers: 1,
  maxWorkers: 2,
  defaultQuality: "draft" as const,
  draftWidth: 854,
  draftHeight: 480,
  defaultTimeoutMs: 180_000,
  defaultCooldownSec: 5,
  maxCooldownSec: 60,
  defaultSceneCacheMaxMb: 2048,
  defaultMinFreeDiskMb: 1024,
  defaultOutputRetentionPerProject: 5,
  maxFinalEstimateWithoutAllowLongSec: 3600,
  // Measured on this machine: 287 draft frames = 43.94s (0.153s/f), 105 final 1080p frames = 42.66s (0.406s/f).
  measuredBundleSec: 57,
  measuredDraftSecPerFrame: 0.153,
  measuredFinalSecPerFrame: 0.406,
} as const;

export const ANIMATION_CONFIG = {
  // Character manifests currently omit blink layers; blink runs only if a manifest adds them.
  idleBreathing: {
    scaleAmplitude: 0.014,
    yAmplitudePx: 3,
    cycleSeconds: 3.2,
  },
  talking: {
    bobAmplitudePx: 6,
    bobCycleFrames: 10,
    mouthSwapFrames: 4,
  },
  camera: {
    baseScale: 1.08,
    zoomInEndScale: 1.16,
    zoomOutStartScale: 1.16,
    zoomOutEndScale: 1.08,
    panTravelPercent: 3.5,
  },
  audio: {
    musicVolume: 0.15,
    sfxVolume: 0.7,
  },
  fade: {
    defaultStartPadSec: 0.5,
    defaultEndPadSec: 0.7,
  },
  subtitle: {
    bottomOffsetPx: 56,
    maxWidthPercent: 82,
    fontSizePx: 42,
    lineHeight: 1.35,
    paddingX: 28,
    paddingY: 14,
    borderRadiusPx: 14,
    backgroundColor: "rgba(15, 23, 42, 0.82)",
    textColor: "#f8fafc",
  },
  watermark: {
    defaultText: "StoryToon",
    logoPath: null as string | null,
    topOffsetPx: 28,
    rightOffsetPx: 36,
    fontSizePx: 24,
    opacity: 0.72,
  },
  fonts: {
    primaryFamily: "Noto Sans Devanagari",
    fallbackStack: '"Noto Sans Devanagari", sans-serif',
    subsets: [
      {
        family: "Noto Sans Devanagari",
        weight: "400",
        style: "normal",
        sourceFileName: "noto-sans-devanagari-devanagari-400-normal.woff2",
        stagedKey: "fonts/noto-sans-devanagari-devanagari-400-normal.woff2",
        unicodeRange:
          "U+0900-097F,U+1CD0-1CF9,U+200C-200D,U+20A8,U+20B9,U+20F0,U+25CC,U+A830-A839,U+A8E0-A8FF,U+11B00-11B09",
      },
      {
        family: "Noto Sans Devanagari",
        weight: "400",
        style: "normal",
        sourceFileName: "noto-sans-devanagari-latin-ext-400-normal.woff2",
        stagedKey: "fonts/noto-sans-devanagari-latin-ext-400-normal.woff2",
        unicodeRange:
          "U+0100-02BA,U+02BD-02C5,U+02C7-02CC,U+02CE-02D7,U+02DD-02FF,U+0304,U+0308,U+0329,U+1D00-1DBF,U+1E00-1E9F,U+1EF2-1EFF,U+2020,U+20A0-20AB,U+20AD-20C0,U+2113,U+2C60-2C7F,U+A720-A7FF",
      },
      {
        family: "Noto Sans Devanagari",
        weight: "400",
        style: "normal",
        sourceFileName: "noto-sans-devanagari-latin-400-normal.woff2",
        stagedKey: "fonts/noto-sans-devanagari-latin-400-normal.woff2",
        unicodeRange:
          "U+0000-00FF,U+0131,U+0152-0153,U+02BB-02BC,U+02C6,U+02DA,U+02DC,U+0304,U+0308,U+0329,U+2000-206F,U+20AC,U+2122,U+2191,U+2193,U+2212,U+2215,U+FEFF,U+FFFD",
      },
      {
        family: "Noto Sans Devanagari",
        weight: "700",
        style: "normal",
        sourceFileName: "noto-sans-devanagari-devanagari-700-normal.woff2",
        stagedKey: "fonts/noto-sans-devanagari-devanagari-700-normal.woff2",
        unicodeRange:
          "U+0900-097F,U+1CD0-1CF9,U+200C-200D,U+20A8,U+20B9,U+20F0,U+25CC,U+A830-A839,U+A8E0-A8FF,U+11B00-11B09",
      },
      {
        family: "Noto Sans Devanagari",
        weight: "700",
        style: "normal",
        sourceFileName: "noto-sans-devanagari-latin-ext-700-normal.woff2",
        stagedKey: "fonts/noto-sans-devanagari-latin-ext-700-normal.woff2",
        unicodeRange:
          "U+0100-02BA,U+02BD-02C5,U+02C7-02CC,U+02CE-02D7,U+02DD-02FF,U+0304,U+0308,U+0329,U+1D00-1DBF,U+1E00-1E9F,U+1EF2-1EFF,U+2020,U+20A0-20AB,U+20AD-20C0,U+2113,U+2C60-2C7F,U+A720-A7FF",
      },
      {
        family: "Noto Sans Devanagari",
        weight: "700",
        style: "normal",
        sourceFileName: "noto-sans-devanagari-latin-700-normal.woff2",
        stagedKey: "fonts/noto-sans-devanagari-latin-700-normal.woff2",
        unicodeRange:
          "U+0000-00FF,U+0131,U+0152-0153,U+02BB-02BC,U+02C6,U+02DA,U+02DC,U+0304,U+0308,U+0329,U+2000-206F,U+20AC,U+2122,U+2191,U+2193,U+2212,U+2215,U+FEFF,U+FFFD",
      },
    ] satisfies readonly FontSubsetSpec[],
  },
} as const;
