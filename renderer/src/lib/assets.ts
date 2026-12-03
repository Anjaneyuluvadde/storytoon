import { staticFile } from "remotion";

export type AssetResolver = (key: string) => string;

export const defaultResolveAsset: AssetResolver = (key: string) => staticFile(key);
