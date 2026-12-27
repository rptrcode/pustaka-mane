from __future__ import annotations

import mimetypes
import re
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass
from pathlib import Path

import py7zr
import rarfile

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".avif"}
NATURAL_SORT_RE = re.compile(r"(\d+)")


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


def guess_image_media_type(filename: str) -> str:
    ext = Path(filename).suffix.lower()
    if ext in (".jpg", ".jpeg"):
        return "image/jpeg"
    if ext == ".png":
        return "image/png"
    if ext == ".webp":
        return "image/webp"
    if ext == ".gif":
        return "image/gif"
    if ext == ".bmp":
        return "image/bmp"
    if ext == ".avif":
        return "image/avif"
    guessed, _ = mimetypes.guess_type(filename)
    return guessed or "application/octet-stream"


@dataclass
class ComicInfo:
    title: str = ""
    author: str = ""
    description: str = ""
    series_name: str = ""
    series_index: float | None = None


def _parse_comic_info_xml(raw_xml: bytes) -> ComicInfo:
    info = ComicInfo()
    try:
        root = ET.fromstring(raw_xml)
        values: dict[str, str] = {}
        for child in root:
            tag = child.tag.rsplit("}", 1)[-1]
            if child.text and child.text.strip():
                values[tag.lower()] = child.text.strip()
        info.title = values.get("title", "")
        authors = [values[k] for k in ("writer", "penciller", "author") if values.get(k)]
        info.author = ", ".join(dict.fromkeys(authors))
        info.description = values.get("summary", "")[:400]
        info.series_name = values.get("series", "")
        if num := values.get("number"):
            try:
                info.series_index = float(num)
            except ValueError:
                pass
    except Exception:
        pass
    return info


def list_comic_pages(file_path: Path, fmt: str) -> list[str]:
    if fmt == "cbz":
        with zipfile.ZipFile(file_path, "r") as zf:
            names = [n for n in zf.namelist() if is_comic_image(n)]
    elif fmt == "cbr":
        with rarfile.RarFile(file_path, "r") as rf:
            names = [n for n in rf.namelist() if is_comic_image(n)]
    elif fmt == "cb7":
        with py7zr.SevenZipFile(file_path, "r") as sz:
            names = [n for n in sz.getnames() if is_comic_image(n)]
    else:
        raise ValueError(f"Unsupported comic format: {fmt}")
    return sorted(names, key=natural_sort_key)


def _read_cb7_entries(file_path: Path, targets: list[str]) -> dict[str, bytes]:
    if not targets:
        return {}
    result: dict[str, bytes] = {}
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_root = Path(tmpdir)
        with py7zr.SevenZipFile(file_path, "r") as sz:
            sz.extract(path=tmp_root, targets=targets)
        for target in targets:
            candidate = tmp_root / target
            if candidate.is_file():
                result[target] = candidate.read_bytes()
    return result


def read_comic_page(file_path: Path, fmt: str, page_index: int) -> tuple[bytes, str, str]:
    pages = list_comic_pages(file_path, fmt)
    if page_index < 0 or page_index >= len(pages):
        raise IndexError(f"Page {page_index} out of range (0..{len(pages) - 1})")
    target = pages[page_index]

    if fmt == "cbz":
        with zipfile.ZipFile(file_path, "r") as zf:
            data = zf.read(target)
    elif fmt == "cbr":
        with rarfile.RarFile(file_path, "r") as rf:
            data = rf.read(target)
    elif fmt == "cb7":
        extracted = _read_cb7_entries(file_path, [target])
        if target not in extracted:
            raise FileNotFoundError(f"Missing page '{target}' in cb7 archive")
        data = extracted[target]
    else:
        raise ValueError(f"Unsupported comic format: {fmt}")

    return data, guess_image_media_type(target), Path(target).name


def inspect_comic_archive(file_path: Path, fmt: str) -> tuple[ComicInfo, int, bytes | None]:
    info = ComicInfo()
    cover_bytes: bytes | None = None
    page_count = 0

    try:
        if fmt == "cbz":
            with zipfile.ZipFile(file_path, "r") as zf:
                all_names = zf.namelist()
                pages = sorted((n for n in all_names if is_comic_image(n)), key=natural_sort_key)
                page_count = len(pages)
                if pages:
                    cover_bytes = zf.read(pages[0])
                for n in all_names:
                    if Path(n).name.lower() == "comicinfo.xml":
                        info = _parse_comic_info_xml(zf.read(n))
                        break
        elif fmt == "cbr":
            with rarfile.RarFile(file_path, "r") as rf:
                all_names = rf.namelist()
                pages = sorted((n for n in all_names if is_comic_image(n)), key=natural_sort_key)
                page_count = len(pages)
                if pages:
                    cover_bytes = rf.read(pages[0])
                for n in all_names:
                    if Path(n).name.lower() == "comicinfo.xml":
                        info = _parse_comic_info_xml(rf.read(n))
                        break
        elif fmt == "cb7":
            with py7zr.SevenZipFile(file_path, "r") as sz:
                all_names = sz.getnames()
                pages = sorted((n for n in all_names if is_comic_image(n)), key=natural_sort_key)
                page_count = len(pages)
                to_read: list[str] = []
                if pages:
                    to_read.append(pages[0])
                xml_name = next((n for n in all_names if Path(n).name.lower() == "comicinfo.xml"), None)
                if xml_name:
                    to_read.append(xml_name)
                if to_read:
                    extracted = _read_cb7_entries(file_path, to_read)
                    if pages and pages[0] in extracted:
                        cover_bytes = extracted[pages[0]]
                    if xml_name and xml_name in extracted:
                        info = _parse_comic_info_xml(extracted[xml_name])
    except Exception:
        pass

    return info, page_count, cover_bytes
