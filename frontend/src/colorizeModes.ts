import type { ColorizeMode, UploadCheckItem } from "./types";

export interface ColorizeModeMeta {
  value: ColorizeMode;
  label: string;
  shortLabel: string;
  speed: string;
  desc: string;
}

export const COLORIZE_MODE_OPTIONS: ColorizeModeMeta[] = [
  {
    value: "fast",
    label: "Fast",
    shortLabel: "Fast",
    speed: "~0.5s/page",
    desc: "MangaColorizationV2 U-Net (576px) — crisp flats, lowest GPU cost",
  },
  {
    value: "balanced",
    label: "Balanced",
    shortLabel: "Balanced",
    speed: "~0.8s/page",
    desc: "Hi-Res U-Net (768px) + CIE LAB palette transfer from the comic's own color pages",
  },
  {
    value: "rich",
    label: "Rich",
    shortLabel: "Rich",
    speed: "~1.5–2s/page",
    desc: "Draft Painted Diffusion (ControlNet + IP-Adapter, 640px, 12 steps)",
  },
  {
    value: "style",
    label: "Style-Matched",
    shortLabel: "Style",
    speed: "~3–4s/page",
    desc: "Full Painted Diffusion (ControlNet + IP-Adapter, 768px, 22 steps, highest fidelity)",
  },
];

export function getColorizeModeMeta(mode: ColorizeMode | string | null | undefined): ColorizeModeMeta {
  return (
    COLORIZE_MODE_OPTIONS.find((m) => m.value === mode) ??
    COLORIZE_MODE_OPTIONS[COLORIZE_MODE_OPTIONS.length - 1]
  );
}

export async function buildUploadCheckItems(files: File[]): Promise<UploadCheckItem[]> {
  const canHash = typeof crypto !== "undefined" && Boolean(crypto.subtle?.digest);
  const items: UploadCheckItem[] = [];
  for (const file of files) {
    let sha256: string | null = null;
    if (canHash && file.size <= 250 * 1024 * 1024) {
      try {
        const buf = await file.arrayBuffer();
        const digest = await crypto.subtle.digest("SHA-256", buf);
        sha256 = Array.from(new Uint8Array(digest))
          .map((b) => b.toString(16).padStart(2, "0"))
          .join("");
      } catch {
        sha256 = null;
      }
    }
    items.push({
      filename: file.name,
      file_size: file.size,
      sha256,
    });
  }
  return items;
}
