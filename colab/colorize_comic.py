#!/usr/bin/env python3
"""Self-contained Colab L4 GPU comic colorization worker for Pustaka Mane.

Usage (executed inside a Google Colab GPU runtime via `colab exec`):
    python3 /content/colorize_comic.py \
        --input /content/input_comic.cbr \
        --output /content/output_comic.cbz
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


def ensure_dependencies(fmt: str) -> None:
    emit("PUSTAKA_STAGE Checking Colab GPU dependencies...")
    pkgs: list[str] = []
    try:
        import PIL  # noqa: F401
    except ImportError:
        pkgs.append("Pillow")
    try:
        import numpy  # noqa: F401
    except ImportError:
        pkgs.append("numpy")
    try:
        import matplotlib  # noqa: F401
    except ImportError:
        pkgs.append("matplotlib")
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


def ensure_model_repo() -> None:
    if not REPO_DIR.is_dir():
        emit("PUSTAKA_STAGE Cloning MangaColorizationV2...")
        run_cmd(["git", "clone", "--depth", "1", "https://github.com/qweasdd/manga-colorization-v2.git", str(REPO_DIR)])

    WEIGHTS_DIR.mkdir(parents=True, exist_ok=True)
    generator_path = WEIGHTS_DIR / "generator.zip"
    if not generator_path.is_file() or generator_path.stat().st_size < 1_000_000:
        emit("PUSTAKA_STAGE Downloading MangaColorizationV2 generator weights...")
        urllib.request.urlretrieve(f"{HF_BASE}/generator.zip", str(generator_path))

    extractor_path = WEIGHTS_DIR / "extractor.pth"
    if not extractor_path.is_file() or extractor_path.stat().st_size < 1_000_000:
        try:
            emit("PUSTAKA_STAGE Downloading feature extractor weights...")
            urllib.request.urlretrieve(f"{HF_BASE}/extractor.pth", str(extractor_path))
        except Exception as exc:
            emit(f"[worker] Optional extractor.pth download skipped: {exc}")


def is_grayscale_image(im) -> bool:
    from PIL import ImageStat

    if im.mode in ("L", "1", "LA"):
        return True
    rgb = im.convert("RGB")
    rgb.thumbnail((256, 256))
    hsv = rgb.convert("HSV")
    mean_sat = ImageStat.Stat(hsv).mean[1]
    hist = hsv.split()[1].histogram()
    total_px = max(1, sum(hist))
    high_sat_ratio = sum(hist[40:]) / total_px
    return mean_sat < 12.0 and high_sat_ratio < 0.03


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


def round_to_32(val: int, min_val: int = 256, max_val: int = 1280) -> int:
    clamped = max(min_val, min(max_val, val))
    return max(32, (clamped // 32) * 32)


def main() -> int:
    parser = argparse.ArgumentParser(description="Colorize grayscale comic pages on Colab GPU")
    parser.add_argument("--input", required=True, help="Path to input .cbz/.cbr/.cb7 archive")
    parser.add_argument("--output", required=True, help="Path to output .cbz archive")
    parser.add_argument("--max-size", type=int, default=1280, help="Max inference dimension (multiple of 32)")
    args = parser.parse_args()

    input_path = Path(args.input)
    output_path = Path(args.output)
    fmt = input_path.suffix.lower().lstrip(".")
    if fmt not in {"cbz", "cbr", "cb7"}:
        raise ValueError(f"Unsupported format: .{fmt}")

    ensure_dependencies(fmt)
    ensure_model_repo()

    import numpy as np
    import torch
    from PIL import Image

    device = "cuda" if torch.cuda.is_available() else "cpu"
    emit(f"PUSTAKA_STAGE Loading MangaColorizationV2 on {device.upper()}...")

    sys.path.insert(0, str(REPO_DIR))
    os.chdir(str(REPO_DIR))
    from colorizator import MangaColorizator  # type: ignore[import-not-found]

    colorizer = MangaColorizator(
        device,
        generator_path=str(WEIGHTS_DIR / "generator.zip"),
        extractor_path=str(WEIGHTS_DIR / "extractor.pth"),
    )

    emit("PUSTAKA_STAGE Extracting comic archive...")
    with tempfile.TemporaryDirectory(prefix="pustaka_extract_") as tmp_dir:
        pages, comic_info = extract_archive(input_path, fmt, Path(tmp_dir))

    total = len(pages)
    if total == 0:
        raise RuntimeError("No comic image pages found in archive")

    emit(f"PUSTAKA_STAGE Processing {total} pages on {device.upper()}...")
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
                rgb = im.convert("RGB")
                arr = np.array(rgb)

            infer_size = round_to_32(max(orig_w, orig_h), max_val=args.max_size)
            colorizer.set_image(arr, size=infer_size, apply_denoise=False)
            colorized_arr = colorizer.colorize()
            if colorized_arr.dtype != np.uint8:
                colorized_arr = np.clip(colorized_arr * 255.0, 0, 255).astype(np.uint8)

            out_im = Image.fromarray(colorized_arr)
            if out_im.size != (orig_w, orig_h):
                out_im = out_im.resize((orig_w, orig_h), Image.Resampling.LANCZOS)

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
