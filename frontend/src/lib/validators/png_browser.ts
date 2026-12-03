import type { PngLayerMetric } from "./scene";

const PNG_MAGIC = [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a] as const;

export interface InspectedPng extends PngLayerMetric {
  previewUrl: string;
}

export async function inspectPngFile(file: File, label: string): Promise<InspectedPng> {
  const header = new Uint8Array(await file.slice(0, 8).arrayBuffer());
  const isPng = header.length === 8 && PNG_MAGIC.every((byte, idx) => header[idx] === byte);
  if (!isPng) {
    throw new Error(`${label} must be a valid PNG file.`);
  }

  const previewUrl = URL.createObjectURL(file);
  try {
    const img = await new Promise<HTMLImageElement>((resolve, reject) => {
      const element = new Image();
      element.onload = () => resolve(element);
      element.onerror = () => reject(new Error(`Unable to decode PNG image '${label}'.`));
      element.src = previewUrl;
    });

    const width = img.naturalWidth;
    const height = img.naturalHeight;
    const canvas = document.createElement("canvas");
    canvas.width = width;
    canvas.height = height;
    const ctx = canvas.getContext("2d");
    let lowestOpaqueRow: number | null = null;
    if (ctx) {
      ctx.drawImage(img, 0, 0);
      const { data } = ctx.getImageData(0, 0, width, height);
      for (let y = height - 1; y >= 0 && lowestOpaqueRow === null; y -= 1) {
        const rowOffset = y * width * 4;
        for (let x = 0; x < width; x += 1) {
          if ((data[rowOffset + x * 4 + 3] ?? 0) > 0) {
            lowestOpaqueRow = y;
            break;
          }
        }
      }
    }

    return { label, width, height, lowestOpaqueRow, previewUrl };
  } catch (err) {
    URL.revokeObjectURL(previewUrl);
    throw err;
  }
}
