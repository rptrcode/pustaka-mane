#!/usr/bin/env python3
"""Self-contained Colab GPU comic colorization worker for Pustaka Mane.

Supports four progressive richness stages (fast -> style-matched):
  - `fast`: MangaColorizationV2 U-Net (576px) with FFDNet denoising (~0.5s/page).
  - `balanced`: Hi-Res MangaColorizationV2 U-Net (768px) with its natural colors.
  - `rich`: Draft reference-guided diffusion (SD1.5 DreamShaper-8 + ControlNet
    Lineart Anime + IP-Adapter Plus, 640px, 12 steps, ~1.5-2s/page).
  - `style` (default): Full reference-guided diffusion (DreamShaper-8 + ControlNet
    Lineart Anime + IP-Adapter Plus, 768px, 22 steps, ~3-4s/page) automatically
    conditioned on the comic's own native color pages with ink-line, speech-bubble,
    and margin preservation.

Usage (executed inside a Google Colab GPU runtime via `colab exec`):
    python3 /content/colorize_comic.py \
        --input /content/input_comic.cbr \
        --output /content/output_comic.cbz \
        --mode style
"""

from __future__ import annotations

import argparse
import io
import os
import re
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".avif"}
NATURAL_SORT_RE = re.compile(r"(\d+)")
REPO_DIR = Path("/content/manga-colorization-v2")
WEIGHTS_DIR = REPO_DIR / "networks"
HF_BASE = "https://huggingface.co/vergil1000/manga-colorization-v2/resolve/main"

DEFAULT_STYLE_PROMPT = (
    "hand-painted 1990s anime manga comic page, soft watercolor and gouache illustration, "
    "natural skin tones, balanced muted colors, subtle painted shading, clean ink lineart"
)
DEFAULT_NEGATIVE_PROMPT = (
    "monochrome, grayscale, black and white, sepia, washed out, muddy, "
    "neon, oversaturated, harsh contrast, red skin, green hair, blue skin, clown makeup, "
    "blurry text, lowres, deformed, watermark"
)

RICHNESS_PRESETS: dict[str, dict[str, object]] = {
    "fast": {
        "engine": "unet",
        "label": "Fast (MangaColorizationV2)",
        "max_size": 576,
        "denoise_sigma": 25,
        "palette_transfer": False,
        "palette_strength": 0.0,
    },
    "balanced": {
        "engine": "unet",
        "label": "Balanced (Hi-Res U-Net)",
        "max_size": 768,
        "denoise_sigma": 25,
        "palette_transfer": False,
        "palette_strength": 0.0,
    },
    "rich": {
        "engine": "diffusion",
        "label": "Rich (U-Net Base + Watercolor Img2Img)",
        "max_size": 768,
        "denoise_sigma": 25,
        "palette_transfer": False,
        "palette_strength": 0.0,
        "style_width": 640,
        "steps": 18,
        "strength": 0.35,
        "guidance": 4.0,
        "ip_scale": 0.25,
        "control_scale": 1.0,
    },
    "style": {
        "engine": "diffusion",
        "label": "Style-Matched (U-Net Base + Full Watercolor Img2Img)",
        "max_size": 768,
        "denoise_sigma": 25,
        "palette_transfer": False,
        "palette_strength": 0.0,
        "style_width": 768,
        "steps": 24,
        "strength": 0.42,
        "guidance": 4.5,
        "ip_scale": 0.30,
        "control_scale": 1.0,
    },
}


def get_richness_preset(mode: str) -> dict[str, object]:
    return RICHNESS_PRESETS.get(mode, RICHNESS_PRESETS["style"])


def emit(line: str) -> None:
    print(line, flush=True)


def natural_sort_key(name: str) -> list[int | str]:
    return [int(part) if part.isdigit() else part.lower() for part in NATURAL_SORT_RE.split(name)]


def is_comic_image(entry_name: str) -> bool:
    normalized = entry_name.replace("\\", "/")
    if normalized.endswith("/"):
        return False
    parts = [p for p in normalized.split("/") if p]
    if not parts:
        return False
    if any(p == "__MACOSX" or p.startswith(".") for p in parts):
        return False
    return Path(parts[-1]).suffix.lower() in IMAGE_EXTENSIONS


def run_cmd(cmd: list[str], *, cwd: Path | None = None) -> None:
    proc = subprocess.run(cmd, cwd=str(cwd) if cwd else None, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"Command failed (exit {proc.returncode}): {' '.join(cmd)}")


def ensure_dependencies(fmt: str, mode: str) -> None:
    emit("PUSTAKA_STAGE Checking Colab GPU dependencies...")
    pkgs: list[str] = []
    for mod, pkg in (("PIL", "Pillow"), ("numpy", "numpy")):
        try:
            __import__(mod)
        except ImportError:
            pkgs.append(pkg)

    preset = get_richness_preset(mode)
    if preset["engine"] == "unet":
        try:
            import matplotlib  # noqa: F401
        except ImportError:
            pkgs.append("matplotlib")
    else:
        for mod, pkg in (
            ("diffusers", "diffusers>=0.29.0"),
            ("transformers", "transformers>=4.41.0"),
            ("accelerate", "accelerate>=0.30.0"),
            ("safetensors", "safetensors"),
        ):
            try:
                __import__(mod)
            except ImportError:
                pkgs.append(pkg)

    if fmt == "cbr":
        try:
            import rarfile  # noqa: F401
        except ImportError:
            pkgs.append("rarfile")
    elif fmt == "cb7":
        try:
            import py7zr  # noqa: F401
        except ImportError:
            pkgs.append("py7zr")

    if pkgs:
        emit(f"PUSTAKA_STAGE Installing Python packages: {', '.join(pkgs)}...")
        run_cmd([sys.executable, "-m", "pip", "install", "-q", *pkgs])

    if fmt == "cbr":
        if subprocess.run(["which", "unrar"], capture_output=True).returncode != 0:
            emit("PUSTAKA_STAGE Installing unrar system package...")
            run_cmd(["apt-get", "update", "-qq"])
            run_cmd(["apt-get", "install", "-y", "-qq", "unrar"])


def ensure_fast_model_repo() -> None:
    if not REPO_DIR.is_dir():
        emit("PUSTAKA_STAGE Cloning MangaColorizationV2...")
        run_cmd(["git", "clone", "--depth", "1", "https://github.com/qweasdd/manga-colorization-v2.git", str(REPO_DIR)])

    WEIGHTS_DIR.mkdir(parents=True, exist_ok=True)
    generator_path = WEIGHTS_DIR / "generator.zip"
    if not generator_path.is_file() or generator_path.stat().st_size < 1_000_000:
        emit("PUSTAKA_STAGE Downloading MangaColorizationV2 generator weights...")
        urllib.request.urlretrieve(f"{HF_BASE}/generator.zip", str(generator_path))

    denoiser_dir = REPO_DIR / "denoising" / "models"
    denoiser_dir.mkdir(parents=True, exist_ok=True)
    denoiser_path = denoiser_dir / "net_rgb.pth"
    if not denoiser_path.is_file() or denoiser_path.stat().st_size < 100_000:
        emit("PUSTAKA_STAGE Downloading FFDNet denoiser weights...")
        urllib.request.urlretrieve(f"{HF_BASE}/net_rgb.pth", str(denoiser_path))


def color_richness_score(im) -> tuple[bool, float]:
    """Return (is_grayscale, richness_score) for a comic page using perceptual CIE LAB chroma.

    Uses CIE LAB chroma instead of HSV saturation because HSV divides by brightness,
    causing tiny 2-4 level JPEG/scanner chroma noise on near-black manga ink to register
    as high saturation and falsely mark B&W pages as already colorized.
    """
    import numpy as np

    if im.mode in ("L", "1", "LA"):
        return True, 0.0
    rgb = im.convert("RGB")
    rgb.thumbnail((256, 256))
    lab = _rgb_to_lab(rgb)
    chroma = np.sqrt(lab[..., 1] ** 2 + lab[..., 2] ** 2)
    mean_chroma = float(np.mean(chroma))
    vivid_ratio = float(np.mean(chroma >= 10.0))
    is_gray = mean_chroma < 4.0 and vivid_ratio < 0.03
    return is_gray, float(mean_chroma * vivid_ratio)


def is_grayscale_image(im) -> bool:
    is_gray, _ = color_richness_score(im)
    return is_gray


def pick_best_color_reference(pages: list[tuple[str, bytes]]) -> tuple[str, bytes] | None:
    """Select the richest painted interior color page from the comic as style reference."""
    from PIL import Image

    interior: list[tuple[float, str, bytes]] = []
    covers: list[tuple[float, str, bytes]] = []
    for idx, (name, raw) in enumerate(pages):
        try:
            with Image.open(io.BytesIO(raw)) as im:
                is_gray, score = color_richness_score(im)
                if is_gray:
                    continue
                bucket = covers if idx == 0 else interior
                bucket.append((score, name, raw))
        except Exception:
            continue

    pool = interior if interior else covers
    if not pool:
        return None
    pool.sort(key=lambda item: item[0], reverse=True)
    _, best_name, best_raw = pool[0]
    return best_name, best_raw


def extract_archive(input_path: Path, fmt: str, extract_dir: Path) -> tuple[list[tuple[str, bytes]], bytes | None]:
    pages: list[tuple[str, bytes]] = []
    comic_info: bytes | None = None

    if fmt == "cbz":
        with zipfile.ZipFile(input_path, "r") as zf:
            names = zf.namelist()
            img_names = sorted((n for n in names if is_comic_image(n)), key=natural_sort_key)
            for name in img_names:
                pages.append((name, zf.read(name)))
            for name in names:
                if Path(name).name.lower() == "comicinfo.xml":
                    comic_info = zf.read(name)
                    break
    elif fmt == "cbr":
        import rarfile

        with rarfile.RarFile(input_path, "r") as rf:
            names = rf.namelist()
            img_names = sorted((n for n in names if is_comic_image(n)), key=natural_sort_key)
            for name in img_names:
                pages.append((name, rf.read(name)))
            for name in names:
                if Path(name).name.lower() == "comicinfo.xml":
                    comic_info = rf.read(name)
                    break
    elif fmt == "cb7":
        import py7zr

        with py7zr.SevenZipFile(input_path, "r") as sz:
            sz.extractall(path=extract_dir)
        all_files = [p for p in extract_dir.rglob("*") if p.is_file()]
        rel_pairs = [(p.relative_to(extract_dir).as_posix(), p) for p in all_files]
        img_pairs = sorted(((r, p) for r, p in rel_pairs if is_comic_image(r)), key=lambda x: natural_sort_key(x[0]))
        for rel, path in img_pairs:
            pages.append((rel, path.read_bytes()))
        for rel, path in rel_pairs:
            if Path(rel).name.lower() == "comicinfo.xml":
                comic_info = path.read_bytes()
                break
    else:
        raise ValueError(f"Unsupported comic format: {fmt}")

    return pages, comic_info


def round_to_multiple(val: int, mult: int, min_val: int, max_val: int) -> int:
    clamped = max(min_val, min(max_val, val))
    return max(mult, (clamped // mult) * mult)


def build_outer_margin_mask(orig_gray):
    """Detect border-connected pure-white page margins/gutters without touching panel interiors."""
    from collections import deque

    import numpy as np
    from PIL import Image

    w, h = orig_gray.size
    work_w = min(w, 256)
    work_h = max(1, int(round(h * (work_w / max(1, w)))))
    small = orig_gray.resize((work_w, work_h), Image.Resampling.BILINEAR)
    is_white = np.asarray(small, dtype=np.uint8) >= 242
    visited = np.zeros((work_h, work_w), dtype=bool)
    q: deque[tuple[int, int]] = deque()

    for x in range(work_w):
        if is_white[0, x] and not visited[0, x]:
            visited[0, x] = True
            q.append((0, x))
        if is_white[work_h - 1, x] and not visited[work_h - 1, x]:
            visited[work_h - 1, x] = True
            q.append((work_h - 1, x))
    for y in range(work_h):
        if is_white[y, 0] and not visited[y, 0]:
            visited[y, 0] = True
            q.append((y, 0))
        if is_white[y, work_w - 1] and not visited[y, work_w - 1]:
            visited[y, work_w - 1] = True
            q.append((y, work_w - 1))

    while q:
        cy, cx = q.popleft()
        for ny, nx in ((cy - 1, cx), (cy + 1, cx), (cy, cx - 1), (cy, cx + 1)):
            if 0 <= ny < work_h and 0 <= nx < work_w and not visited[ny, nx] and is_white[ny, nx]:
                visited[ny, nx] = True
                q.append((ny, nx))

    margin_small = (visited.astype(np.uint8)) * 255
    margin_full = Image.fromarray(margin_small, mode="L").resize((w, h), Image.Resampling.BILINEAR)
    return np.asarray(margin_full, dtype=np.float32) / 255.0


def _fill_binary_holes(mask_2d):
    """Fill all interior holes of a 2D boolean mask via exterior flood-fill."""
    from collections import deque

    import numpy as np

    h, w = mask_2d.shape
    padded = np.zeros((h + 2, w + 2), dtype=bool)
    padded[1:-1, 1:-1] = mask_2d
    ext = np.zeros_like(padded, dtype=bool)
    q: deque[tuple[int, int]] = deque([(0, 0)])
    ext[0, 0] = True
    while q:
        cy, cx = q.popleft()
        for ny, nx in ((cy - 1, cx), (cy + 1, cx), (cy, cx - 1), (cy, cx + 1)):
            if 0 <= ny < h + 2 and 0 <= nx < w + 2 and not ext[ny, nx] and not padded[ny, nx]:
                ext[ny, nx] = True
                q.append((ny, nx))
    return ~ext[1:-1, 1:-1]


def build_speech_bubble_mask(orig_gray):
    """Detect dialogue text blocks and closed speech-bubble interiors without leaking onto faces.

    Validates horizontal rows of uniform-height comic lettering (rejecting facial features,
    shading, and line art). For clean closed bubbles whose white interior stays compact around
    the text block, fills the bubble interior (including hollow letter counters O/A/B/D/P/R).
    For open/borderless bubbles that merge into panel backgrounds, restricts the mask strictly
    to the tightly padded text-line region so faces and backgrounds are never whitened.
    """
    from collections import deque

    import numpy as np
    from PIL import Image, ImageFilter

    w, h = orig_gray.size
    work_w = min(w, 512)
    work_h = max(1, int(round(h * (work_w / max(1, w)))))
    small = orig_gray.resize((work_w, work_h), Image.Resampling.BILINEAR)
    arr = np.asarray(small, dtype=np.uint8)

    is_white = arr >= 215
    is_dark = arr < 145
    total_px = work_w * work_h

    # 1. Label connected components of white pixels (for compact closed-bubble lookup)
    w_labels = np.zeros((work_h, work_w), dtype=np.int32)
    w_areas: dict[int, int] = {}
    w_edges: dict[int, int] = {}
    w_bboxes: dict[int, tuple[int, int, int, int]] = {}
    cur_label = 0
    for y in range(work_h):
        for x in range(work_w):
            if is_white[y, x] and w_labels[y, x] == 0:
                cur_label += 1
                q: deque[tuple[int, int]] = deque([(y, x)])
                w_labels[y, x] = cur_label
                area = 0
                edge_bits = 0
                min_y = max_y = y
                min_x = max_x = x
                while q:
                    cy, cx = q.popleft()
                    area += 1
                    if cy == 0:
                        edge_bits |= 1
                    if cy == work_h - 1:
                        edge_bits |= 2
                    if cx == 0:
                        edge_bits |= 4
                    if cx == work_w - 1:
                        edge_bits |= 8
                    if cy < min_y:
                        min_y = cy
                    if cy > max_y:
                        max_y = cy
                    if cx < min_x:
                        min_x = cx
                    if cx > max_x:
                        max_x = cx
                    for ny, nx in ((cy - 1, cx), (cy + 1, cx), (cy, cx - 1), (cy, cx + 1)):
                        if 0 <= ny < work_h and 0 <= nx < work_w and is_white[ny, nx] and w_labels[ny, nx] == 0:
                            w_labels[ny, nx] = cur_label
                            q.append((ny, nx))
                w_areas[cur_label] = area
                w_edges[cur_label] = edge_bits
                w_bboxes[cur_label] = (min_y, max_y, min_x, max_x)

    # 2. Extract letter-like dark connected components surrounded by white
    d_visited = np.zeros((work_h, work_w), dtype=bool)
    # Each glyph: (y0, y1, x0, x1, bh, bw, area, white_label)
    glyphs: list[tuple[int, int, int, int, int, int, int, int]] = []
    for y in range(work_h):
        for x in range(work_w):
            if is_dark[y, x] and not d_visited[y, x]:
                q = deque([(y, x)])
                d_visited[y, x] = True
                area = 0
                adj_white: dict[int, int] = {}
                min_y = max_y = y
                min_x = max_x = x
                while q:
                    cy, cx = q.popleft()
                    area += 1
                    if cy < min_y:
                        min_y = cy
                    if cy > max_y:
                        max_y = cy
                    if cx < min_x:
                        min_x = cx
                    if cx > max_x:
                        max_x = cx
                    for ny, nx in ((cy - 1, cx), (cy + 1, cx), (cy, cx - 1), (cy, cx + 1)):
                        if 0 <= ny < work_h and 0 <= nx < work_w:
                            if is_dark[ny, nx] and not d_visited[ny, nx]:
                                d_visited[ny, nx] = True
                                q.append((ny, nx))
                            elif w_labels[ny, nx] > 0:
                                lbl = int(w_labels[ny, nx])
                                adj_white[lbl] = adj_white.get(lbl, 0) + 1
                bw = max_x - min_x + 1
                bh = max_y - min_y + 1
                if not (4 <= bh <= 22 and 1 <= bw <= 26 and 4 <= area <= 260):
                    continue
                if (bw / bh) > 2.4 or not adj_white:
                    continue
                # Verify the glyph sits on a predominantly white local background
                by0 = max(0, min_y - 1)
                by1 = min(work_h - 1, max_y + 1)
                bx0 = max(0, min_x - 1)
                bx1 = min(work_w - 1, max_x + 1)
                top_w = is_white[by0, bx0 : bx1 + 1]
                bot_w = is_white[by1, bx0 : bx1 + 1]
                left_w = is_white[by0 : by1 + 1, bx0]
                right_w = is_white[by0 : by1 + 1, bx1]
                border_total = top_w.size + bot_w.size + left_w.size + right_w.size
                border_white = int(top_w.sum() + bot_w.sum() + left_w.sum() + right_w.sum())
                if border_white / max(1, border_total) < 0.55:
                    continue
                wl = max(adj_white, key=lambda lbl: w_areas.get(lbl, 0))
                if w_areas.get(wl, 0) < 120:
                    continue
                glyphs.append((min_y, max_y, min_x, max_x, bh, bw, area, wl))

    if len(glyphs) < 5:
        return np.zeros((h, w), dtype=np.float32)

    # 3. Group glyphs into horizontal text lines via Union-Find
    n = len(glyphs)
    parent = list(range(n))

    def _find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def _union(a: int, b: int) -> None:
        ra, rb = _find(a), _find(b)
        if ra != rb:
            parent[rb] = ra

    for i in range(n):
        y0_i, y1_i, x0_i, x1_i, bh_i, _, _, wl_i = glyphs[i]
        cy_i = 0.5 * (y0_i + y1_i)
        for j in range(i + 1, n):
            y0_j, y1_j, x0_j, x1_j, bh_j, _, _, wl_j = glyphs[j]
            if wl_i != wl_j:
                continue
            max_h = max(bh_i, bh_j)
            min_h = min(bh_i, bh_j)
            if min_h / max_h < 0.55:
                continue
            cy_j = 0.5 * (y0_j + y1_j)
            if abs(cy_i - cy_j) > 0.50 * max_h:
                continue
            h_gap = max(0, max(x0_i, x0_j) - min(x1_i, x1_j))
            if h_gap <= 1.55 * max_h:
                _union(i, j)

    line_groups: dict[int, list[int]] = {}
    for idx in range(n):
        line_groups.setdefault(_find(idx), []).append(idx)

    # Split into strong lines (>= 3 glyphs, tight height consistency) and short lines (1-2 glyphs)
    strong_lines: list[dict[str, object]] = []
    short_lines: list[dict[str, object]] = []
    for idxs in line_groups.values():
        heights = sorted(glyphs[k][4] for k in idxs)
        med_h = float(heights[len(heights) // 2])
        if med_h < 4.5:
            continue
        ly0 = min(glyphs[k][0] for k in idxs)
        ly1 = max(glyphs[k][1] for k in idxs)
        lx0 = min(glyphs[k][2] for k in idxs)
        lx1 = max(glyphs[k][3] for k in idxs)
        wl = glyphs[idxs[0]][7]
        info = {
            "idxs": idxs,
            "count": len(idxs),
            "med_h": med_h,
            "y0": ly0,
            "y1": ly1,
            "x0": lx0,
            "x1": lx1,
            "wl": wl,
        }
        if len(idxs) >= 3 and (heights[-1] / max(1, heights[0])) <= 2.2:
            strong_lines.append(info)
        else:
            short_lines.append(info)

    if not strong_lines:
        return np.zeros((h, w), dtype=np.float32)

    # Attach short 1-2 glyph lines (e.g. "I" or "NO") only if vertically adjacent to a strong line
    all_lines = list(strong_lines)
    for sl in short_lines:
        sl_wl = sl["wl"]
        sl_h = float(sl["med_h"])
        for st in strong_lines:
            if st["wl"] != sl_wl:
                continue
            st_h = float(st["med_h"])
            if min(sl_h, st_h) / max(sl_h, st_h) < 0.55:
                continue
            v_gap = max(0, max(int(sl["y0"]), int(st["y0"])) - min(int(sl["y1"]), int(st["y1"])))
            if v_gap > 1.6 * max(sl_h, st_h):
                continue
            pad_x = max(8, int(round(max(sl_h, st_h))))
            if int(sl["x0"]) <= int(st["x1"]) + pad_x and int(sl["x1"]) >= int(st["x0"]) - pad_x:
                all_lines.append(sl)
                break

    # 4. Group validated lines into dialogue blocks (speech bubbles)
    m = len(all_lines)
    lparent = list(range(m))

    def _lfind(i: int) -> int:
        while lparent[i] != i:
            lparent[i] = lparent[lparent[i]]
            i = lparent[i]
        return i

    def _lunion(a: int, b: int) -> None:
        ra, rb = _lfind(a), _lfind(b)
        if ra != rb:
            lparent[rb] = ra

    for i in range(m):
        li = all_lines[i]
        for j in range(i + 1, m):
            lj = all_lines[j]
            if li["wl"] != lj["wl"]:
                continue
            mh = max(float(li["med_h"]), float(lj["med_h"]))
            v_gap = max(0, max(int(li["y0"]), int(lj["y0"])) - min(int(li["y1"]), int(lj["y1"])))
            pad_x = max(10, int(round(1.5 * mh)))
            h_overlap = int(li["x0"]) <= int(lj["x1"]) + pad_x and int(li["x1"]) >= int(lj["x0"]) - pad_x
            if v_gap <= 1.85 * mh and h_overlap:
                _lunion(i, j)

    blocks: dict[int, list[dict[str, object]]] = {}
    for idx in range(m):
        blocks.setdefault(_lfind(idx), []).append(all_lines[idx])

    # 5. Render leak-proof mask for each validated dialogue block (>= 5 total glyphs)
    bubble_small = np.zeros((work_h, work_w), dtype=bool)
    for blines in blocks.values():
        total_glyphs = sum(int(ln["count"]) for ln in blines)
        if total_glyphs < 5:
            continue
        wl = int(blines[0]["wl"])
        med_h = float(sorted(float(ln["med_h"]) for ln in blines)[len(blines) // 2])
        pad = max(3, int(round(0.45 * med_h)))

        by0 = max(0, min(int(ln["y0"]) for ln in blines) - pad)
        by1 = min(work_h - 1, max(int(ln["y1"]) for ln in blines) + pad)
        bx0 = max(0, min(int(ln["x0"]) for ln in blines) - pad)
        bx1 = min(work_w - 1, max(int(ln["x1"]) for ln in blines) + pad)
        text_box_area = max(1, (by1 - by0 + 1) * (bx1 - bx0 + 1))

        wl_area = w_areas.get(wl, 0)
        edges_touched = bin(w_edges.get(wl, 0)).count("1")
        wy0, wy1, wx0, wx1 = w_bboxes[wl]

        # Closed compact speech bubble: fill its entire interior cleanly (including O/A/B/D/P/R counters)
        is_compact_closed_bubble = (
            edges_touched < 3
            and wl_area <= (total_px * 0.065)
            and wl_area <= (text_box_area * 3.2)
            and (wy1 - wy0 + 1) <= int((by1 - by0 + 1) * 2.2 + 20)
            and (wx1 - wx0 + 1) <= int((bx1 - bx0 + 1) * 2.0 + 16)
        )
        if is_compact_closed_bubble:
            sub = w_labels[wy0 : wy1 + 1, wx0 : wx1 + 1] == wl
            filled = _fill_binary_holes(sub)
            bubble_small[wy0 : wy1 + 1, wx0 : wx1 + 1] |= filled
        else:
            # Open/borderless bubble: mask ONLY the tightly padded text-line boxes (never flood into panel)
            local_mask = np.zeros((by1 - by0 + 1, bx1 - bx0 + 1), dtype=bool)
            for ln in blines:
                ly0 = max(by0, int(ln["y0"]) - pad) - by0
                ly1 = min(by1, int(ln["y1"]) + pad) - by0
                lx0 = max(bx0, int(ln["x0"]) - pad) - bx0
                lx1 = min(bx1, int(ln["x1"]) + pad) - bx0
                local_mask[ly0 : ly1 + 1, lx0 : lx1 + 1] = True
            # Keep only pixels belonging to the white bubble or dark text inside those padded lines
            sub_valid = (w_labels[by0 : by1 + 1, bx0 : bx1 + 1] == wl) | is_dark[by0 : by1 + 1, bx0 : bx1 + 1]
            bubble_small[by0 : by1 + 1, bx0 : bx1 + 1] |= _fill_binary_holes(local_mask & sub_valid)

    # Slight 3x3 dilation (1px at 512w) eliminates anti-aliased edge bleed without spilling outside bubble
    bubble_im = Image.fromarray((bubble_small.astype(np.uint8)) * 255, mode="L")
    bubble_im = bubble_im.filter(ImageFilter.MaxFilter(3))
    bubble_full = bubble_im.resize((w, h), Image.Resampling.BILINEAR)
    return np.asarray(bubble_full, dtype=np.float32) / 255.0


def _rgb_to_lab(rgb_u8):
    """Vectorized sRGB uint8 -> CIE LAB float32 (D65 illuminant) using NumPy only."""
    import numpy as np

    rgb = np.asarray(rgb_u8, dtype=np.float32) / 255.0
    linear = np.where(rgb <= 0.04045, rgb / 12.92, ((rgb + 0.055) / 1.055) ** 2.4)
    x = linear[..., 0] * 0.4124564 + linear[..., 1] * 0.3575761 + linear[..., 2] * 0.1804375
    y = linear[..., 0] * 0.2126729 + linear[..., 1] * 0.7151522 + linear[..., 2] * 0.0721750
    z = linear[..., 0] * 0.0193339 + linear[..., 1] * 0.1191920 + linear[..., 2] * 0.9503041

    xn, yn, zn = x / 0.95047, y / 1.00000, z / 1.08883
    eps = 216.0 / 24389.0
    kappa = 24389.0 / 27.0

    def f(t):
        return np.where(t > eps, np.cbrt(np.maximum(t, 0.0)), (kappa * t + 16.0) / 116.0)

    fx, fy, fz = f(xn), f(yn), f(zn)
    L = 116.0 * fy - 16.0
    a = 500.0 * (fx - fy)
    b = 200.0 * (fy - fz)
    return np.stack([L, a, b], axis=-1)


def _lab_to_rgb(lab):
    """Vectorized CIE LAB float32 -> sRGB uint8 (D65 illuminant) using NumPy only."""
    import numpy as np

    L, a, b = lab[..., 0], lab[..., 1], lab[..., 2]
    fy = (L + 16.0) / 116.0
    fx = a / 500.0 + fy
    fz = fy - b / 200.0
    eps = 216.0 / 24389.0
    kappa = 24389.0 / 27.0

    xr = np.where(fx**3 > eps, fx**3, (116.0 * fx - 16.0) / kappa)
    yr = np.where(L > kappa * eps, ((L + 16.0) / 116.0) ** 3, L / kappa)
    zr = np.where(fz**3 > eps, fz**3, (116.0 * fz - 16.0) / kappa)

    x, y, z = xr * 0.95047, yr * 1.00000, zr * 1.08883
    r = x * 3.2404542 + y * -1.5371385 + z * -0.4985314
    g = x * -0.9692660 + y * 1.8760108 + z * 0.0415560
    bl = x * 0.0556434 + y * -0.2040259 + z * 1.0572252

    linear = np.clip(np.stack([r, g, bl], axis=-1), 0.0, 1.0)
    srgb = np.where(linear <= 0.0031308, 12.92 * linear, 1.055 * (linear ** (1.0 / 2.4)) - 0.055)
    return np.clip(np.round(srgb * 255.0), 0.0, 255.0).astype(np.uint8)


def transfer_color_palette(src_im, ref_im=None, *, strength: float = 0.65):
    """Transfer chromaticity palette from a native color comic page onto U-Net output in CIE LAB.

    Without a native color reference, preserve the semantic colorizer output. A global
    palette grade can tint every page when a comic has no color reference pages.
    """
    import numpy as np
    from PIL import Image

    strength = float(max(0.0, min(1.0, strength)))
    if strength <= 0.0:
        return src_im.convert("RGB")
    if ref_im is None:
        return src_im.convert("RGB")

    src_lab = _rgb_to_lab(src_im.convert("RGB"))
    out_lab = src_lab.copy()

    if ref_im is not None:
        ref_small = ref_im.convert("RGB").copy()
        ref_small.thumbnail((384, 384))
        ref_lab = _rgb_to_lab(ref_small)

        src_mask = (src_lab[..., 0] > 12.0) & (src_lab[..., 0] < 94.0)
        ref_mask = (ref_lab[..., 0] > 12.0) & (ref_lab[..., 0] < 94.0)
        if np.any(src_mask) and np.any(ref_mask):
            for ch in (1, 2):
                s_vals = src_lab[..., ch][src_mask]
                r_vals = ref_lab[..., ch][ref_mask]
                s_mean, s_std = float(np.mean(s_vals)), max(1.0, float(np.std(s_vals)))
                r_mean, r_std = float(np.mean(r_vals)), max(1.0, float(np.std(r_vals)))
                scale = float(np.clip(r_std / s_std, 0.65, 1.55))
                transferred = (src_lab[..., ch] - s_mean) * scale + r_mean
                out_lab[..., ch] = src_lab[..., ch] * (1.0 - strength) + transferred * strength
            # Subtle luminance richness alignment
            l_strength = strength * 0.20
            s_l = src_lab[..., 0][src_mask]
            r_l = ref_lab[..., 0][ref_mask]
            s_lm, s_ls = float(np.mean(s_l)), max(1.0, float(np.std(s_l)))
            r_lm, r_ls = float(np.mean(r_l)), max(1.0, float(np.std(r_l)))
            l_scale = float(np.clip(r_ls / s_ls, 0.85, 1.2))
            l_trans = (src_lab[..., 0] - s_lm) * l_scale + r_lm
            out_lab[..., 0] = np.clip(
                src_lab[..., 0] * (1.0 - l_strength) + l_trans * l_strength, 0.0, 100.0
            )
    return Image.fromarray(_lab_to_rgb(out_lab), mode="RGB")


def composite_painted_with_ink(
    orig_gray,
    painted_im,
    *,
    keep_margins: bool = True,
    keep_bubbles: bool = True,
):
    """Composite painted RGB output with razor-sharp ink lines, speech bubbles & clean outer margins.

    Unlike pure YCbCr chroma-only compositing (which clips color to white on white manga fills),
    this preserves the painted luminance inside panels so skin, clothes, vehicles, and skies
    take full watercolor/gouache color while keeping black ink lines and speech-bubble dialogue
    razor sharp.
    """
    import numpy as np
    from PIL import Image

    orig_w, orig_h = orig_gray.size
    if painted_im.size != (orig_w, orig_h):
        painted_im = painted_im.resize((orig_w, orig_h), Image.Resampling.LANCZOS)

    orig_y = np.asarray(orig_gray, dtype=np.float32)
    painted = np.asarray(painted_im.convert("RGB"), dtype=np.float32)

    # Preserve crisp black ink lines & lettering by multiplying/darkening where orig_y is dark
    ink_factor = np.clip((orig_y - 25.0) / 115.0, 0.0, 1.0)[..., None]
    orig_rgb = np.repeat(orig_y[..., None], 3, axis=-1)
    blended = painted * ink_factor + np.minimum(painted, orig_rgb) * (1.0 - ink_factor)

    # The colorizer runs at a smaller inference size than many source scans. Restore
    # high-frequency source detail in luminance so thin ink and screentone texture survive
    # the upscale while the model's color channels remain intact.
    from PIL import ImageFilter

    orig_luma = np.asarray(orig_gray, dtype=np.float32)
    smooth_luma = np.asarray(orig_gray.filter(ImageFilter.GaussianBlur(radius=1.0)), dtype=np.float32)
    source_detail = orig_luma - smooth_luma
    blended_ycbcr = np.asarray(Image.fromarray(
        np.clip(blended, 0.0, 255.0).astype(np.uint8), mode="RGB"
    ).convert("YCbCr"), dtype=np.float32)
    blended_ycbcr[..., 0] = np.clip(blended_ycbcr[..., 0] + source_detail * 0.85, 0.0, 255.0)
    blended = np.asarray(Image.fromarray(blended_ycbcr.astype(np.uint8), mode="YCbCr").convert("RGB"),
                         dtype=np.float32)

    if keep_bubbles:
        bubble_w = build_speech_bubble_mask(orig_gray)[..., None]
        blended = blended * (1.0 - bubble_w) + orig_rgb * bubble_w

    if keep_margins:
        margin_w = build_outer_margin_mask(orig_gray)[..., None]
        white_page = np.full_like(orig_rgb, 255.0)
        blended = blended * (1.0 - margin_w) + white_page * margin_w

    return Image.fromarray(np.clip(blended, 0.0, 255.0).astype(np.uint8), mode="RGB")


def load_style_pipeline(device: str, style_ref_im, *, ip_scale: float):
    import torch
    from diffusers import (
        ControlNetModel,
        DPMSolverMultistepScheduler,
        StableDiffusionControlNetImg2ImgPipeline,
    )

    dtype = torch.float16 if device == "cuda" else torch.float32
    emit("PUSTAKA_STAGE Loading ControlNet Lineart Anime...")
    controlnet = ControlNetModel.from_pretrained(
        "lllyasviel/control_v11p_sd15s2_lineart_anime",
        torch_dtype=dtype,
    )

    emit("PUSTAKA_STAGE Loading DreamShaper-8 watercolor/comic img2img model...")
    pipe = StableDiffusionControlNetImg2ImgPipeline.from_pretrained(
        "Lykon/dreamshaper-8",
        controlnet=controlnet,
        torch_dtype=dtype,
        safety_checker=None,
        requires_safety_checker=False,
    )
    pipe.scheduler = DPMSolverMultistepScheduler.from_config(
        pipe.scheduler.config,
        algorithm_type="dpmsolver++",
        final_sigmas_type="sigma_min",
        use_karras_sigmas=True,
    )

    has_ip_adapter = False
    if style_ref_im is not None:
        emit("PUSTAKA_STAGE Loading IP-Adapter Plus for comic style matching...")
        pipe.load_ip_adapter(
            "h94/IP-Adapter",
            subfolder="models",
            weight_name="ip-adapter-plus_sd15.bin",
        )
        pipe.set_ip_adapter_scale(float(ip_scale))
        has_ip_adapter = True

    pipe.to(device)
    if device == "cuda":
        try:
            # Never call enable_attention_slicing() after load_ip_adapter():
            # it overwrites IPAdapterAttnProcessor and breaks tuple encoder_hidden_states.
            pipe.enable_vae_slicing()
        except Exception:
            pass
    pipe.set_progress_bar_config(disable=True)
    return pipe, has_ip_adapter


def colorize_page_style(
    pipe,
    orig_gray,
    base_color_im,
    *,
    style_ref_im,
    has_ip_adapter: bool,
    device: str,
    max_width: int,
    steps: int,
    strength: float,
    guidance: float,
    control_scale: float,
    seed: int,
    prompt: str,
):
    import numpy as np
    import torch
    from PIL import Image, ImageOps

    orig_w, orig_h = orig_gray.size
    target_w = round_to_multiple(orig_w, 8, min_val=512, max_val=max_width)
    scale = target_w / max(1, orig_w)
    target_h = round_to_multiple(int(round(orig_h * scale)), 8, min_val=512, max_val=1280)

    # control_v11p_sd15s2_lineart_anime expects white lines on black background
    resized_gray = orig_gray.resize((target_w, target_h), Image.Resampling.LANCZOS)
    lineart = ImageOps.invert(resized_gray).convert("RGB")
    # Boost line contrast slightly so faint pencil/ink stays locked
    arr = np.asarray(lineart, dtype=np.float32)
    arr = np.clip((arr - 12.0) * 1.15, 0.0, 255.0).astype(np.uint8)
    lineart = Image.fromarray(arr, mode="RGB")

    # Stage-1 U-Net semantic color base anchors skin tones, hair, and clothes before watercolor polish
    init_rgb = base_color_im.convert("RGB").resize((target_w, target_h), Image.Resampling.LANCZOS)

    gen = torch.Generator(device=device).manual_seed(seed)
    kwargs = dict(
        prompt=prompt,
        negative_prompt=DEFAULT_NEGATIVE_PROMPT,
        image=init_rgb,
        control_image=lineart,
        strength=float(max(0.1, min(0.85, strength))),
        num_inference_steps=steps,
        guidance_scale=guidance,
        controlnet_conditioning_scale=control_scale,
        generator=gen,
    )
    if has_ip_adapter and style_ref_im is not None:
        kwargs["ip_adapter_image"] = style_ref_im

    result = pipe(**kwargs).images[0]
    return composite_painted_with_ink(orig_gray, result, keep_margins=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Colorize grayscale comic pages on Colab GPU")
    parser.add_argument("--input", required=True, help="Path to input .cbz/.cbr/.cb7 archive")
    parser.add_argument("--output", required=True, help="Path to output .cbz archive")
    parser.add_argument(
        "--mode",
        choices=("fast", "balanced", "rich", "style"),
        default="style",
        help=(
            "Colorization richness stage: "
            "'fast' (U-Net 576px), "
            "'balanced' (Hi-Res U-Net 768px + LAB palette transfer), "
            "'rich' (Draft Diffusion 640px/12 steps), "
            "'style' (Full Style-Matched Diffusion 768px/22 steps)"
        ),
    )
    parser.add_argument("--style-ref", default="", help="Optional explicit style reference image path")
    parser.add_argument("--ip-scale", type=float, default=None, help="Override IP-Adapter style strength")
    parser.add_argument("--control-scale", type=float, default=None, help="Override ControlNet lineart lock")
    parser.add_argument("--steps", type=int, default=None, help="Override diffusion steps per page")
    parser.add_argument("--strength", type=float, default=None, help="Override img2img denoising strength (0.1-0.85)")
    parser.add_argument("--guidance", type=float, default=None, help="Override CFG guidance scale")
    parser.add_argument("--style-width", type=int, default=None, help="Override max inference width for diffusion")
    parser.add_argument("--prompt", default=DEFAULT_STYLE_PROMPT, help="Prompt for diffusion modes")
    parser.add_argument(
        "--max-size",
        type=int,
        default=None,
        help="Override target inference width for U-Net modes (multiple of 32)",
    )
    parser.add_argument(
        "--palette-strength",
        type=float,
        default=None,
        help="Override LAB palette transfer strength for balanced mode (0.0-1.0)",
    )
    parser.add_argument("--no-denoise", dest="denoise", action="store_false")
    parser.add_argument("--denoise-sigma", type=int, default=25)
    parser.set_defaults(denoise=True)
    args = parser.parse_args()

    preset = get_richness_preset(args.mode)
    engine = str(preset["engine"])
    mode_label = str(preset["label"])
    eff_max_size = int(args.max_size if args.max_size is not None else preset.get("max_size", 576))
    eff_palette_transfer = bool(preset.get("palette_transfer", False))
    eff_palette_strength = float(
        args.palette_strength
        if args.palette_strength is not None
        else preset.get("palette_strength", 0.0)
    )
    eff_style_width = int(
        args.style_width if args.style_width is not None else preset.get("style_width", 768)
    )
    eff_steps = int(args.steps if args.steps is not None else preset.get("steps", 24))
    eff_strength = float(args.strength if args.strength is not None else preset.get("strength", 0.42))
    eff_guidance = float(args.guidance if args.guidance is not None else preset.get("guidance", 4.5))
    eff_ip_scale = float(args.ip_scale if args.ip_scale is not None else preset.get("ip_scale", 0.50))
    eff_control_scale = float(
        args.control_scale if args.control_scale is not None else preset.get("control_scale", 1.0)
    )

    input_path = Path(args.input)
    output_path = Path(args.output)
    fmt = input_path.suffix.lower().lstrip(".")
    if fmt not in {"cbz", "cbr", "cb7"}:
        raise ValueError(f"Unsupported format: .{fmt}")

    ensure_dependencies(fmt, args.mode)

    import numpy as np
    import torch
    from PIL import Image

    device = "cuda" if torch.cuda.is_available() else "cpu"

    emit("PUSTAKA_STAGE Extracting comic archive...")
    with tempfile.TemporaryDirectory(prefix="pustaka_extract_") as tmp_dir:
        pages, comic_info = extract_archive(input_path, fmt, Path(tmp_dir))

    total = len(pages)
    if total == 0:
        raise RuntimeError("No comic image pages found in archive")

    style_pipe = None
    has_ip_adapter = False
    style_ref_im = None
    fast_colorizer = None

    needs_color_ref = engine == "diffusion" or eff_palette_transfer
    if needs_color_ref:
        if args.style_ref and Path(args.style_ref).is_file():
            style_ref_im = Image.open(args.style_ref).convert("RGB")
            emit(f"PUSTAKA_STAGE Using explicit style reference: {Path(args.style_ref).name}")
        else:
            picked = pick_best_color_reference(pages)
            if picked is not None:
                ref_name, ref_bytes = picked
                style_ref_im = Image.open(io.BytesIO(ref_bytes)).convert("RGB")
                style_ref_im.thumbnail((768, 768))
                emit(f"PUSTAKA_STAGE Using comic color page '{ref_name}' as color/style reference")
            elif engine == "diffusion":
                emit("PUSTAKA_STAGE No native color pages found; using default watercolor/gouache style prompt")
            else:
                emit("PUSTAKA_STAGE No native color pages found; preserving the colorizer's natural palette")

    # Always load MangaColorizationV2: used directly for fast/balanced and as Stage-1 semantic base for rich/style
    ensure_fast_model_repo()
    emit(f"PUSTAKA_STAGE Loading MangaColorizationV2 on {device.upper()}...")
    sys.path.insert(0, str(REPO_DIR))
    os.chdir(str(REPO_DIR))
    from colorizator import MangaColorizator  # type: ignore[import-not-found]

    fast_colorizer = MangaColorizator(
        device,
        generator_path=str(WEIGHTS_DIR / "generator.zip"),
    )

    if engine == "diffusion":
        style_pipe, has_ip_adapter = load_style_pipeline(
            device,
            style_ref_im,
            ip_scale=eff_ip_scale,
        )

    emit(f"PUSTAKA_STAGE Processing {total} pages on {device.upper()} [{mode_label}]...")
    emit(f"PUSTAKA_PROGRESS 0 {total} 0")

    skipped_color = 0
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output_path, "w", compression=zipfile.ZIP_DEFLATED) as out_zf:
        if comic_info is not None:
            out_zf.writestr("ComicInfo.xml", comic_info)

        for idx, (orig_name, raw_bytes) in enumerate(pages, start=1):
            with Image.open(io.BytesIO(raw_bytes)) as im:
                if not is_grayscale_image(im):
                    skipped_color += 1
                    out_zf.writestr(orig_name, raw_bytes)
                    emit(f"PUSTAKA_PROGRESS {idx} {total} {skipped_color}")
                    continue

                orig_w, orig_h = im.size
                orig_gray = im.convert("L")

            # Stage 1: MangaColorizationV2 semantic color base (+ optional LAB palette transfer)
            rgb = orig_gray.convert("RGB")
            arr = np.array(rgb)
            infer_size = round_to_multiple(min(orig_w, orig_h), 32, min_val=256, max_val=eff_max_size)
            fast_colorizer.set_image(
                arr,
                size=infer_size,
                apply_denoise=args.denoise,
                denoise_sigma=args.denoise_sigma,
            )
            colorized_arr = fast_colorizer.colorize()
            if colorized_arr.dtype != np.uint8:
                colorized_arr = np.clip(colorized_arr * 255.0, 0, 255).astype(np.uint8)
            painted_im = Image.fromarray(colorized_arr)
            if eff_palette_transfer and eff_palette_strength > 0.0:
                painted_im = transfer_color_palette(
                    painted_im,
                    style_ref_im,
                    strength=eff_palette_strength,
                )

            if engine == "diffusion":
                # Stage 2: ControlNet Img2Img watercolor refinement anchored on Stage-1 semantic colors
                out_im = colorize_page_style(
                    style_pipe,
                    orig_gray,
                    painted_im,
                    style_ref_im=style_ref_im,
                    has_ip_adapter=has_ip_adapter,
                    device=device,
                    max_width=eff_style_width,
                    steps=eff_steps,
                    strength=eff_strength,
                    guidance=eff_guidance,
                    control_scale=eff_control_scale,
                    seed=42 + idx,
                    prompt=args.prompt,
                )
            else:
                out_im = composite_painted_with_ink(orig_gray, painted_im, keep_margins=True)

            buf = io.BytesIO()
            out_ext = Path(orig_name).suffix.lower()
            out_name = orig_name
            if out_ext == ".png":
                out_im.save(buf, format="PNG", optimize=True)
            elif out_ext == ".webp":
                out_im.save(buf, format="WEBP", quality=90)
            else:
                if out_ext not in (".jpg", ".jpeg"):
                    out_name = str(Path(orig_name).with_suffix(".jpg"))
                out_im.save(buf, format="JPEG", quality=92, optimize=True)

            out_zf.writestr(out_name, buf.getvalue())
            emit(f"PUSTAKA_PROGRESS {idx} {total} {skipped_color}")

    emit(f"PUSTAKA_STAGE Completed {total} pages ({total - skipped_color} colorized, {skipped_color} kept original color)")
    emit(f"PUSTAKA_DONE {output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
