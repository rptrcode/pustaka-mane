#!/usr/bin/env python3
"""Self-contained Colab L4 GPU comic colorization worker for Pustaka Mane.

Supports two colorization engines:
  - `style` (default): Reference-guided diffusion (SD1.5 DreamShaper-8 +
    ControlNet Lineart Anime + IP-Adapter Plus) automatically conditioned on
    the comic's own native color pages (e.g. Shirow's hand-painted watercolor/
    gouache pages) with ink-line and margin preservation.
  - `fast`: MangaColorizationV2 U-Net with FFDNet denoising and ink-preserving
    luminance compositing (~0.5s/page).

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
    "hand-painted 1990s anime manga comic page, watercolor and gouache illustration, "
    "rich natural colors, detailed painted shading, vibrant ink and watercolor art"
)
DEFAULT_NEGATIVE_PROMPT = (
    "monochrome, grayscale, black and white, sepia, washed out, muddy, "
    "blurry text, lowres, deformed, watermark"
)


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

    if mode == "fast":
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
    """Return (is_grayscale, richness_score) for a comic page."""
    from PIL import ImageStat

    if im.mode in ("L", "1", "LA"):
        return True, 0.0
    rgb = im.convert("RGB")
    rgb.thumbnail((256, 256))
    hsv = rgb.convert("HSV")
    mean_sat = ImageStat.Stat(hsv).mean[1]
    hist = hsv.split()[1].histogram()
    total_px = max(1, sum(hist))
    high_sat_ratio = sum(hist[40:]) / total_px
    is_gray = mean_sat < 12.0 and high_sat_ratio < 0.03
    return is_gray, float(mean_sat * high_sat_ratio)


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
    """Detect closed white speech-bubble interiors enclosing small dark text glyphs.

    Fills all interior holes (letters, touching words, and closed letter counters like O/A/B/D/P/R)
    so 100% of each speech bubble restores crisp original black-on-white lettering verbatim.
    """
    from collections import deque

    import numpy as np
    from PIL import Image, ImageFilter

    w, h = orig_gray.size
    work_w = min(w, 512)
    work_h = max(1, int(round(h * (work_w / max(1, w)))))
    small = orig_gray.resize((work_w, work_h), Image.Resampling.BILINEAR)
    arr = np.asarray(small, dtype=np.uint8)

    is_white = arr >= 220
    is_dark = arr < 145
    total_px = work_w * work_h

    # 1. Label connected components of white pixels and track bbox + which edges they touch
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

    # 2. Label small dark components (candidate text glyphs) and check if enclosed by one white label
    d_visited = np.zeros((work_h, work_w), dtype=bool)
    glyph_counts: dict[int, int] = {}
    glyph_area_sum: dict[int, int] = {}
    for y in range(work_h):
        for x in range(work_w):
            if is_dark[y, x] and not d_visited[y, x]:
                q = deque([(y, x)])
                d_visited[y, x] = True
                area = 0
                adj_white: set[int] = set()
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
                                adj_white.add(int(w_labels[ny, nx]))
                bw = max_x - min_x + 1
                bh = max_y - min_y + 1
                # Text glyph heuristic: small dark stroke surrounded by a candidate bubble white region
                if 3 <= area <= 450 and bw <= 60 and bh <= 48 and len(adj_white) >= 1:
                    # Pick the largest adjacent white component (ignores tiny counter-holes inside O/A/B/R)
                    wl = max(adj_white, key=lambda lbl: w_areas.get(lbl, 0))
                    wl_area = w_areas.get(wl, 0)
                    edges_touched = bin(w_edges.get(wl, 0)).count("1")
                    # Reject outer page margin (touches 3+ edges or > 18% of full page)
                    if edges_touched < 3 and 220 <= wl_area <= (total_px * 0.18):
                        glyph_counts[wl] = glyph_counts.get(wl, 0) + 1
                        glyph_area_sum[wl] = glyph_area_sum.get(wl, 0) + area

    # 3. For each speech bubble (>= 5 enclosed glyphs & >= 3% ink density), solidly fill ALL interior holes
    bubble_small = np.zeros((work_h, work_w), dtype=bool)
    for wl, count in glyph_counts.items():
        wl_area = max(1, w_areas.get(wl, 1))
        ink_density = glyph_area_sum.get(wl, 0) / wl_area
        if count >= 5 and ink_density >= 0.03:
            y0, y1, x0, x1 = w_bboxes[wl]
            sub = w_labels[y0 : y1 + 1, x0 : x1 + 1] == wl
            filled = _fill_binary_holes(sub)
            bubble_small[y0 : y1 + 1, x0 : x1 + 1] |= filled

    # Slight 3x3 dilation (1px at 512w) eliminates anti-aliased edge bleed without spilling outside bubble
    bubble_im = Image.fromarray((bubble_small.astype(np.uint8)) * 255, mode="L")
    bubble_im = bubble_im.filter(ImageFilter.MaxFilter(3))
    bubble_full = bubble_im.resize((w, h), Image.Resampling.BILINEAR)
    return np.asarray(bubble_full, dtype=np.float32) / 255.0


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

    if keep_bubbles:
        bubble_w = build_speech_bubble_mask(orig_gray)[..., None]
        blended = blended * (1.0 - bubble_w) + orig_rgb * bubble_w

    if keep_margins:
        margin_w = build_outer_margin_mask(orig_gray)[..., None]
        blended = blended * (1.0 - margin_w) + orig_rgb * margin_w

    return Image.fromarray(np.clip(blended, 0.0, 255.0).astype(np.uint8), mode="RGB")


def load_style_pipeline(device: str, style_ref_im, *, ip_scale: float):
    import torch
    from diffusers import ControlNetModel, DPMSolverMultistepScheduler, StableDiffusionControlNetPipeline

    dtype = torch.float16 if device == "cuda" else torch.float32
    emit("PUSTAKA_STAGE Loading ControlNet Lineart Anime...")
    controlnet = ControlNetModel.from_pretrained(
        "lllyasviel/control_v11p_sd15s2_lineart_anime",
        torch_dtype=dtype,
    )

    emit("PUSTAKA_STAGE Loading DreamShaper-8 watercolor/comic model...")
    pipe = StableDiffusionControlNetPipeline.from_pretrained(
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
    *,
    style_ref_im,
    has_ip_adapter: bool,
    device: str,
    max_width: int,
    steps: int,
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

    gen = torch.Generator(device=device).manual_seed(seed)
    kwargs = dict(
        prompt=prompt,
        negative_prompt=DEFAULT_NEGATIVE_PROMPT,
        image=lineart,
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
        choices=("style", "fast"),
        default="style",
        help="Colorization engine: 'style' (ControlNet+IP-Adapter) or 'fast' (MangaColorizationV2)",
    )
    parser.add_argument("--style-ref", default="", help="Optional explicit style reference image path")
    parser.add_argument("--ip-scale", type=float, default=0.50, help="IP-Adapter style strength (default: 0.50)")
    parser.add_argument("--control-scale", type=float, default=1.0, help="ControlNet lineart lock (default: 1.0)")
    parser.add_argument("--steps", type=int, default=22, help="Diffusion steps per page in style mode (default: 22)")
    parser.add_argument("--guidance", type=float, default=5.5, help="CFG guidance scale (default: 5.5)")
    parser.add_argument("--style-width", type=int, default=768, help="Max inference width for style mode (default: 768)")
    parser.add_argument("--prompt", default=DEFAULT_STYLE_PROMPT, help="Prompt for style-matched diffusion")
    parser.add_argument(
        "--max-size",
        type=int,
        default=576,
        help="Target inference width for fast mode (multiple of 32; default: 576)",
    )
    parser.add_argument("--no-denoise", dest="denoise", action="store_false")
    parser.add_argument("--denoise-sigma", type=int, default=25)
    parser.set_defaults(denoise=True)
    args = parser.parse_args()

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

    if args.mode == "style":
        if args.style_ref and Path(args.style_ref).is_file():
            style_ref_im = Image.open(args.style_ref).convert("RGB")
            emit(f"PUSTAKA_STAGE Using explicit style reference: {Path(args.style_ref).name}")
        else:
            picked = pick_best_color_reference(pages)
            if picked is not None:
                ref_name, ref_bytes = picked
                style_ref_im = Image.open(io.BytesIO(ref_bytes)).convert("RGB")
                style_ref_im.thumbnail((768, 768))
                emit(f"PUSTAKA_STAGE Using comic color page '{ref_name}' as watercolor/gouache style reference")
            else:
                emit("PUSTAKA_STAGE No native color pages found; using default watercolor/gouache style prompt")

        style_pipe, has_ip_adapter = load_style_pipeline(
            device,
            style_ref_im,
            ip_scale=args.ip_scale,
        )
    else:
        ensure_fast_model_repo()
        emit(f"PUSTAKA_STAGE Loading MangaColorizationV2 on {device.upper()}...")
        sys.path.insert(0, str(REPO_DIR))
        os.chdir(str(REPO_DIR))
        from colorizator import MangaColorizator  # type: ignore[import-not-found]

        fast_colorizer = MangaColorizator(
            device,
            generator_path=str(WEIGHTS_DIR / "generator.zip"),
        )

    mode_label = "Style-Matched (ControlNet+IP-Adapter)" if args.mode == "style" else "Fast (MangaColorizationV2)"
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

            if args.mode == "style":
                out_im = colorize_page_style(
                    style_pipe,
                    orig_gray,
                    style_ref_im=style_ref_im,
                    has_ip_adapter=has_ip_adapter,
                    device=device,
                    max_width=args.style_width,
                    steps=args.steps,
                    guidance=args.guidance,
                    control_scale=args.control_scale,
                    seed=42 + idx,
                    prompt=args.prompt,
                )
            else:
                rgb = orig_gray.convert("RGB")
                arr = np.array(rgb)
                infer_size = round_to_multiple(min(orig_w, orig_h), 32, min_val=256, max_val=args.max_size)
                fast_colorizer.set_image(
                    arr,
                    size=infer_size,
                    apply_denoise=args.denoise,
                    denoise_sigma=args.denoise_sigma,
                )
                colorized_arr = fast_colorizer.colorize()
                if colorized_arr.dtype != np.uint8:
                    colorized_arr = np.clip(colorized_arr * 255.0, 0, 255).astype(np.uint8)
                out_im = composite_painted_with_ink(orig_gray, Image.fromarray(colorized_arr), keep_margins=True)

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
