from __future__ import annotations

import base64
import io
import posixpath
import re
import struct
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass
from pathlib import Path

import yaml
from PIL import Image

from .comics import inspect_comic_archive

SUPPORTED_EXTENSIONS: dict[str, str] = {
    ".md": "md",
    ".markdown": "md",
    ".mdown": "md",
    ".txt": "txt",
    ".mmd": "mermaid",
    ".mermaid": "mermaid",
    ".epub": "epub",
    ".mobi": "mobi",
    ".azw3": "azw3",
    ".kf8": "azw3",
    ".fb2": "fb2",
    ".pdf": "pdf",
    ".cbz": "cbz",
    ".cbr": "cbr",
    ".cb7": "cb7",
}

FRONTMATTER_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*(?:\n|\Z)", re.DOTALL)
H1_RE = re.compile(r"^\s*#\s+(.+?)\s*$", re.MULTILINE)
HTML_TAG_RE = re.compile(r"<[^>]+>")


@dataclass
class ExtractedMetadata:
    title: str
    author: str = ""
    description: str = ""
    language: str = ""
    series_name: str = ""
    series_index: float | None = None
    page_count: int = 0
    word_count: int = 0
    cover_bytes: bytes | None = None


def _fallback_title(file_path: Path) -> str:
    return file_path.stem.replace("_", " ").replace("-", " ").strip() or file_path.name


def _clean_text(raw: str, max_len: int = 400) -> str:
    cleaned = HTML_TAG_RE.sub(" ", raw)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned[:max_len]


def save_cover_thumbnail(
    cover_bytes: bytes, dest_path: Path, max_width: int = 480
) -> Path | None:
    try:
        with Image.open(io.BytesIO(cover_bytes)) as img:
            if img.mode not in ("RGB", "RGBA"):
                img = img.convert("RGB")
            if img.width > max_width:
                ratio = max_width / float(img.width)
                new_height = max(1, int(img.height * ratio))
                img = img.resize((max_width, new_height), Image.Resampling.LANCZOS)
            dest_path.parent.mkdir(parents=True, exist_ok=True)
            img.save(dest_path, format="WEBP", quality=84)
            return dest_path
    except Exception:
        return None


def extract_text_metadata(file_path: Path) -> ExtractedMetadata:
    text = file_path.read_text(encoding="utf-8", errors="replace")
    title = ""
    author = ""
    description = ""
    body = text

    fm_match = FRONTMATTER_RE.match(text)
    if fm_match:
        body = text[fm_match.end() :]
        try:
            fm = yaml.safe_load(fm_match.group(1))
            if isinstance(fm, dict):
                if fm.get("title"):
                    title = str(fm["title"]).strip()
                if fm.get("author"):
                    author = str(fm["author"]).strip()
                elif isinstance(fm.get("authors"), list) and fm["authors"]:
                    author = ", ".join(str(a).strip() for a in fm["authors"])
                if fm.get("description"):
                    description = str(fm["description"]).strip()
                elif fm.get("summary"):
                    description = str(fm["summary"]).strip()
        except yaml.YAMLError:
            pass

    if not title:
        h1_match = H1_RE.search(body)
        if h1_match:
            title = h1_match.group(1).strip()

    if not title:
        title = _fallback_title(file_path)

    if not description:
        for line in body.splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith(("#", "```", "---", "![", ">")):
                continue
            description = stripped[:200]
            break

    words = re.findall(r"\b\w+\b", body)
    return ExtractedMetadata(
        title=title,
        author=author,
        description=description,
        word_count=len(words),
    )


def _local_tag(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def extract_epub_metadata(file_path: Path) -> ExtractedMetadata:
    title = ""
    authors: list[str] = []
    description = ""
    language = ""
    series_name = ""
    series_index: float | None = None
    cover_bytes: bytes | None = None

    try:
        with zipfile.ZipFile(file_path, "r") as zf:
            names = set(zf.namelist())
            opf_path: str | None = None

            if "META-INF/container.xml" in names:
                container = ET.fromstring(zf.read("META-INF/container.xml"))
                for elem in container.iter():
                    if _local_tag(elem.tag) == "rootfile" and elem.attrib.get("full-path"):
                        opf_path = elem.attrib["full-path"]
                        break

            if opf_path is None:
                for n in names:
                    if n.lower().endswith(".opf"):
                        opf_path = n
                        break

            if opf_path and opf_path in names:
                opf_root = ET.fromstring(zf.read(opf_path))
                opf_dir = posixpath.dirname(opf_path)

                cover_id: str | None = None
                manifest_by_id: dict[str, tuple[str, str]] = {}
                cover_href: str | None = None

                for elem in opf_root.iter():
                    tag = _local_tag(elem.tag)
                    text_val = (elem.text or "").strip()
                    if tag == "title" and text_val and not title:
                        title = text_val
                    elif tag == "creator" and text_val:
                        authors.append(text_val)
                    elif tag == "description" and text_val and not description:
                        description = _clean_text(text_val)
                    elif tag == "language" and text_val and not language:
                        language = text_val
                    elif tag == "meta":
                        name_attr = elem.attrib.get("name", "").lower()
                        prop_attr = elem.attrib.get("property", "").lower()
                        content_attr = elem.attrib.get("content", "").strip()
                        if name_attr == "cover" and content_attr:
                            cover_id = content_attr
                        elif name_attr == "calibre:series" and content_attr:
                            series_name = content_attr
                        elif name_attr == "calibre:series_index" and content_attr:
                            try:
                                series_index = float(content_attr)
                            except ValueError:
                                pass
                        elif prop_attr == "belongs-to-collection" and text_val and not series_name:
                            series_name = text_val
                        elif prop_attr == "group-position" and text_val and series_index is None:
                            try:
                                series_index = float(text_val)
                            except ValueError:
                                pass
                    elif tag == "item":
                        item_id = elem.attrib.get("id", "")
                        href = elem.attrib.get("href", "")
                        media_type = elem.attrib.get("media-type", "")
                        props = elem.attrib.get("properties", "").split()
                        if item_id and href:
                            manifest_by_id[item_id] = (href, media_type)
                        if "cover-image" in props and href:
                            cover_href = href

                if not cover_href and cover_id and cover_id in manifest_by_id:
                    href, media_type = manifest_by_id[cover_id]
                    if media_type.startswith("image/"):
                        cover_href = href

                if not cover_href:
                    for item_id, (href, media_type) in manifest_by_id.items():
                        if media_type.startswith("image/") and "cover" in (item_id + href).lower():
                            cover_href = href
                            break

                if cover_href:
                    resolved_cover = posixpath.normpath(
                        posixpath.join(opf_dir, cover_href) if opf_dir else cover_href
                    )
                    if resolved_cover in names:
                        cover_bytes = zf.read(resolved_cover)
    except Exception:
        pass

    return ExtractedMetadata(
        title=title or _fallback_title(file_path),
        author=", ".join(authors),
        description=description,
        language=language,
        series_name=series_name,
        series_index=series_index,
        cover_bytes=cover_bytes,
    )


def extract_mobi_metadata(file_path: Path) -> ExtractedMetadata:
    title = ""
    authors: list[str] = []
    description = ""
    cover_bytes: bytes | None = None

    try:
        data = file_path.read_bytes()
        if len(data) < 86:
            return ExtractedMetadata(title=_fallback_title(file_path))

        pdb_name = data[0:32].split(b"\x00", 1)[0].decode("utf-8", errors="ignore").strip()
        num_records = struct.unpack(">H", data[76:78])[0]
        if num_records < 1 or len(data) < 78 + num_records * 8:
            return ExtractedMetadata(title=pdb_name or _fallback_title(file_path))

        offsets: list[int] = []
        for i in range(num_records):
            off = struct.unpack(">I", data[78 + i * 8 : 82 + i * 8])[0]
            offsets.append(off)
        offsets.append(len(data))

        rec0 = data[offsets[0] : offsets[1]]
        if len(rec0) >= 132 and rec0[16:20] == b"MOBI":
            mobi_header_len = struct.unpack(">I", rec0[20:24])[0]
            encoding_code = struct.unpack(">I", rec0[28:32])[0]
            encoding = "utf-8" if encoding_code == 65001 else "cp1252"

            full_name_offset = struct.unpack(">I", rec0[84:88])[0]
            full_name_len = struct.unpack(">I", rec0[88:92])[0]
            if full_name_offset > 0 and full_name_offset + full_name_len <= len(rec0):
                title = rec0[full_name_offset : full_name_offset + full_name_len].decode(
                    encoding, errors="replace"
                ).strip()

            first_image_index = (
                struct.unpack(">I", rec0[108:112])[0] if len(rec0) >= 112 else 0xFFFFFFFF
            )
            exth_flags = struct.unpack(">I", rec0[128:132])[0]

            cover_offset: int | None = None
            thumb_offset: int | None = None

            if (exth_flags & 0x40) and (16 + mobi_header_len + 12 <= len(rec0)):
                exth_start = 16 + mobi_header_len
                if rec0[exth_start : exth_start + 4] == b"EXTH":
                    exth_count = struct.unpack(">I", rec0[exth_start + 8 : exth_start + 12])[0]
                    pos = exth_start + 12
                    for _ in range(exth_count):
                        if pos + 8 > len(rec0):
                            break
                        rec_type, rec_len = struct.unpack(">II", rec0[pos : pos + 8])
                        if rec_len < 8 or pos + rec_len > len(rec0):
                            break
                        val = rec0[pos + 8 : pos + rec_len]
                        if rec_type == 100:  # author
                            authors.append(val.decode(encoding, errors="replace").strip())
                        elif rec_type == 103 and not description:  # description
                            description = _clean_text(val.decode(encoding, errors="replace"))
                        elif rec_type == 503:  # updated title
                            updated_title = val.decode(encoding, errors="replace").strip()
                            if updated_title:
                                title = updated_title
                        elif rec_type == 201 and len(val) == 4:  # cover offset
                            cover_offset = struct.unpack(">I", val)[0]
                        elif rec_type == 202 and len(val) == 4:  # thumbnail offset
                            thumb_offset = struct.unpack(">I", val)[0]
                        pos += rec_len

            chosen_offset = cover_offset if cover_offset is not None else thumb_offset
            if (
                chosen_offset is not None
                and first_image_index != 0xFFFFFFFF
                and (first_image_index + chosen_offset) < num_records
            ):
                img_idx = first_image_index + chosen_offset
                cover_bytes = data[offsets[img_idx] : offsets[img_idx + 1]]

        if not title:
            title = pdb_name
    except Exception:
        pass

    return ExtractedMetadata(
        title=title or _fallback_title(file_path),
        author=", ".join(a for a in authors if a),
        description=description,
        cover_bytes=cover_bytes,
    )


def extract_fb2_metadata(file_path: Path) -> ExtractedMetadata:
    title = ""
    authors: list[str] = []
    description = ""
    language = ""
    series_name = ""
    series_index: float | None = None
    cover_bytes: bytes | None = None

    try:
        root = ET.fromstring(file_path.read_bytes())
        cover_ref: str | None = None
        binaries: dict[str, bytes] = {}

        for elem in root.iter():
            tag = _local_tag(elem.tag)
            if tag == "title-info":
                for child in elem:
                    ctag = _local_tag(child.tag)
                    if ctag == "book-title" and child.text and not title:
                        title = child.text.strip()
                    elif ctag == "author":
                        parts = [
                            (sub.text or "").strip()
                            for sub in child
                            if _local_tag(sub.tag) in ("first-name", "middle-name", "last-name")
                            and (sub.text or "").strip()
                        ]
                        if parts:
                            authors.append(" ".join(parts))
                    elif ctag == "annotation" and not description:
                        description = _clean_text(" ".join(child.itertext()))
                    elif ctag == "lang" and child.text and not language:
                        language = child.text.strip()
                    elif ctag == "sequence":
                        series_name = child.attrib.get("name", "").strip()
                        num = child.attrib.get("number", "").strip()
                        if num:
                            try:
                                series_index = float(num)
                            except ValueError:
                                pass
                    elif ctag == "coverpage":
                        for img in child.iter():
                            if _local_tag(img.tag) == "image":
                                for k, v in img.attrib.items():
                                    if k.endswith("href") and v:
                                        cover_ref = v.lstrip("#")
                                        break
            elif tag == "binary" and elem.attrib.get("id") and elem.text:
                try:
                    binaries[elem.attrib["id"]] = base64.b64decode(elem.text)
                except Exception:
                    pass

        if cover_ref and cover_ref in binaries:
            cover_bytes = binaries[cover_ref]
    except Exception:
        pass

    return ExtractedMetadata(
        title=title or _fallback_title(file_path),
        author=", ".join(authors),
        description=description,
        language=language,
        series_name=series_name,
        series_index=series_index,
        cover_bytes=cover_bytes,
    )


def extract_pdf_metadata(file_path: Path) -> ExtractedMetadata:
    title = ""
    author = ""
    description = ""
    page_count = 0
    cover_bytes: bytes | None = None

    try:
        import pymupdf

        with pymupdf.open(file_path) as doc:
            page_count = len(doc)
            meta = doc.metadata or {}
            title = (meta.get("title") or "").strip()
            author = (meta.get("author") or "").strip()
            description = _clean_text(meta.get("subject") or "")
            if page_count > 0:
                page = doc[0]
                rect = page.rect
                scale = min(1.5, 480.0 / max(rect.width, 1.0))
                pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
                cover_bytes = pix.tobytes("png")
    except Exception:
        pass

    return ExtractedMetadata(
        title=title or _fallback_title(file_path),
        author=author,
        description=description,
        page_count=page_count,
        cover_bytes=cover_bytes,
    )


_COLORIZED_TAG_RE = re.compile(
    r"\s*\[Colorized(?:\s*-\s*(?:Fast|Balanced|Rich|Style))?\](?:-[0-9a-f]{6})?",
    re.IGNORECASE,
)
_HEX_SUFFIX_RE = re.compile(r"-[0-9a-f]{6}$", re.IGNORECASE)
_TRAILING_TAGS_RE = re.compile(r"(?:\s*(?:\([^)]*\)|\[[^\]]*\]))+$")
_SERIES_VOL_ISSUE_RE = re.compile(r"^(.+?)\s+v(\d+)\s+0*(\d+(?:\.\d+)?)$", re.IGNORECASE)
_SERIES_LABELED_NUM_RE = re.compile(
    r"^(.+?)\s+(?:vol\.?|volume|v|ch\.?|chapter|c|book|bk\.?|part|pt\.?|#)\s*0*(\d+(?:\.\d+)?)$",
    re.IGNORECASE,
)
_SERIES_TRAILING_NUM_RE = re.compile(r"^(.+?)\s+0*(\d+(?:\.\d+)?)$")
_GENERIC_FOLDERS = {
    "uploads",
    "upload",
    "library",
    "comics",
    "comic",
    "manga",
    "books",
    "colorized",
    "data",
    "downloads",
    "tmp",
}
_COMIC_EXTS = {".cbz", ".cbr", ".cb7"}
_INVALID_DIR_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')


def is_colorized_filename(name: str) -> bool:
    """Return True if a filename carries a generated `[Colorized...]` tag."""
    return bool(_COLORIZED_TAG_RE.search(Path(name).stem))


def sanitize_collection_folder(name: str) -> str:
    """Return a single-segment, filesystem-safe collection folder name."""
    cleaned = _INVALID_DIR_CHARS_RE.sub(" ", name or "")
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .-_")
    if not cleaned or cleaned in {".", ".."}:
        return ""
    return cleaned[:100].strip(" .-_")


def resolve_collection_upload_dir(
    upload_root: Path,
    *,
    filename: str,
    series_name: str = "",
    is_generated: bool = False,
) -> Path:
    """Resolve the collection subdirectory inside `upload_root` for an uploaded or generated file.

    - Comics (`.cbz`, `.cbr`, `.cb7`) go under `<upload_root>/<Collection>/` (or `Comics/` if standalone),
      and generated colorized comics go under `<upload_root>/<Collection>/Colorized/`.
    - Non-comic books go under `<upload_root>/<Collection>/` (or `Books/` if no series).
    """
    ext = Path(filename).suffix.lower()
    is_comic = ext in _COMIC_EXTS
    raw_collection = (series_name or "").strip()
    if not raw_collection and is_comic:
        raw_collection = infer_comic_series(Path(filename))[0]

    folder = sanitize_collection_folder(raw_collection)
    if not folder or folder.lower() in _GENERIC_FOLDERS:
        folder = "Comics" if is_comic else "Books"

    target_dir = upload_root / folder
    if is_comic and (is_generated or is_colorized_filename(filename)):
        target_dir = target_dir / "Colorized"
    return target_dir


def prune_empty_upload_dirs(file_path: Path, upload_root: Path) -> None:
    """Remove empty collection subdirectories under `upload_root` without removing `upload_root`."""
    try:
        root_resolved = upload_root.resolve()
        cur = file_path.resolve().parent
    except OSError:
        return
    while cur != root_resolved and root_resolved in cur.parents:
        try:
            cur.rmdir()
        except OSError:
            break
        cur = cur.parent


_GENERIC_PREFIXES = {
    "chapter",
    "ch",
    "vol",
    "volume",
    "book",
    "bk",
    "part",
    "pt",
    "issue",
    "ep",
    "episode",
    "no",
}


def infer_comic_series(file_path: Path) -> tuple[str, float | None]:
    """Infer `(series_name, series_index)` from a comic filename (and optional subfolder)."""
    stem = file_path.stem
    cleaned = _COLORIZED_TAG_RE.sub("", stem).strip()
    cleaned = _HEX_SUFFIX_RE.sub("", cleaned).strip()
    cleaned = _TRAILING_TAGS_RE.sub("", cleaned).strip()
    cleaned = cleaned.replace("_", " ").strip(" -.")
    cleaned = re.sub(r"\s+", " ", cleaned)

    if m := _SERIES_VOL_ISSUE_RE.match(cleaned):
        series = m.group(1).strip(" -.")
        vol = int(m.group(2))
        issue = float(m.group(3))
        if series and series.lower() not in _GENERIC_PREFIXES:
            return series, round(vol + (issue / 100.0), 4)

    if m := _SERIES_LABELED_NUM_RE.match(cleaned):
        series = m.group(1).strip(" -.")
        if series and series.lower() not in _GENERIC_PREFIXES:
            return series, float(m.group(2))

    if m := _SERIES_TRAILING_NUM_RE.match(cleaned):
        series = m.group(1).strip(" -.")
        if series and any(ch.isalpha() for ch in series) and series.lower() not in _GENERIC_PREFIXES:
            return series, float(m.group(2))

    parent_name = file_path.parent.name.strip()
    if parent_name and parent_name.lower() not in _GENERIC_FOLDERS:
        num_m = re.search(r"(\d+(?:\.\d+)?)", cleaned)
        idx = float(num_m.group(1)) if num_m else None
        return parent_name, idx

    return "", None


def extract_comic_metadata(file_path: Path, fmt: str) -> ExtractedMetadata:
    info, page_count, cover_bytes = inspect_comic_archive(file_path, fmt)
    series_name = info.series_name
    series_index = info.series_index
    if not series_name:
        inferred_name, inferred_idx = infer_comic_series(file_path)
        series_name = inferred_name
        if series_index is None:
            series_index = inferred_idx
    return ExtractedMetadata(
        title=info.title or _fallback_title(file_path),
        author=info.author,
        description=info.description,
        series_name=series_name,
        series_index=series_index,
        page_count=page_count,
        cover_bytes=cover_bytes,
    )


def extract_metadata(file_path: Path, fmt: str) -> ExtractedMetadata:
    if fmt in ("md", "txt", "mermaid"):
        return extract_text_metadata(file_path)
    if fmt == "epub":
        return extract_epub_metadata(file_path)
    if fmt in ("mobi", "azw3"):
        return extract_mobi_metadata(file_path)
    if fmt == "fb2":
        return extract_fb2_metadata(file_path)
    if fmt == "pdf":
        return extract_pdf_metadata(file_path)
    if fmt in ("cbz", "cbr", "cb7"):
        return extract_comic_metadata(file_path, fmt)
    return ExtractedMetadata(title=_fallback_title(file_path))
