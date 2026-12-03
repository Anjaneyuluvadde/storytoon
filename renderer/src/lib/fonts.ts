import { ANIMATION_CONFIG } from "../config/animation.ts";
import type { AssetResolver } from "./assets.ts";

let loadedPromise: Promise<void> | null = null;

export function ensureFontsLoaded(resolveAsset: AssetResolver): Promise<void> {
  if (typeof document === "undefined" || typeof FontFace === "undefined") {
    return Promise.resolve();
  }
  if (loadedPromise !== null) {
    return loadedPromise;
  }

  loadedPromise = (async () => {
    const loads = ANIMATION_CONFIG.fonts.subsets.map(async (subset) => {
      const fontUrl = resolveAsset(subset.stagedKey);
      if (!fontUrl) {
        return;
      }
      const face = new FontFace(subset.family, `url("${fontUrl}")`, {
        weight: subset.weight,
        style: subset.style,
        unicodeRange: subset.unicodeRange,
      });
      const loaded = await face.load();
      document.fonts.add(loaded);
    });
    await Promise.all(loads);
    await document.fonts.ready;
  })();

  return loadedPromise;
}
