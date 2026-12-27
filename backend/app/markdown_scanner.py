from __future__ import annotations

import hashlib
import re
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import yaml

from .config import AppConfig
from .db import Database, utc_now_iso
from .schemas import ScanResult

SUPPORTED_TEXT_EXTENSIONS: dict[str, str] = {
    ".md": "md",
    ".markdown": "md",
    ".mdown": "md",
    ".txt": "txt",
    ".mmd": "mermaid",
    ".mermaid": "mermaid",
}

FRONTMATTER_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*(?:\n|\Z)", re.DOTALL)
H1_RE = re.compile(r"^\s*#\s+(.+?)\s*$", re.MULTILINE)


@dataclass
class ExtractedDocMeta:
    title: str
    author: str
    description: str
    word_count: int


def extract_markdown_metadata(file_path: Path) -> ExtractedDocMeta:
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
        title = file_path.stem.replace("_", " ").replace("-", " ").strip() or file_path.name

    if not description:
        for line in body.splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith(("#", "```", "---", "![", ">")):
                continue
            description = stripped[:200]
            break

    words = re.findall(r"\b\w+\b", body)
    return ExtractedDocMeta(
        title=title,
        author=author,
        description=description,
        word_count=len(words),
    )


def compute_sha256(file_path: Path) -> str:
    h = hashlib.sha256()
    with file_path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def index_single_file(
    db: Database,
    file_path: Path,
    source_type: Literal["scanned", "uploaded"],
) -> tuple[str, Literal["added", "updated", "unchanged"]]:
    resolved = file_path.resolve()
    ext = resolved.suffix.lower()
    if ext not in SUPPORTED_TEXT_EXTENSIONS:
        raise ValueError(f"Unsupported file extension: {ext}")

    fmt = SUPPORTED_TEXT_EXTENSIONS[ext]
    file_hash = compute_sha256(resolved)
    file_size = resolved.stat().st_size
    now = utc_now_iso()

    with db.connect() as conn:
        existing = conn.execute(
            "SELECT id, file_hash, file_size FROM books WHERE file_path = ?",
            (str(resolved),),
        ).fetchone()

        if existing is not None:
            if existing["file_hash"] == file_hash and existing["file_size"] == file_size:
                return str(existing["id"]), "unchanged"
            meta = extract_markdown_metadata(resolved)
            conn.execute(
                """
                UPDATE books
                SET file_hash = ?, file_size = ?, format = ?, title = ?,
                    author = ?, description = ?, word_count = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    file_hash,
                    file_size,
                    fmt,
                    meta.title,
                    meta.author,
                    meta.description,
                    meta.word_count,
                    now,
                    existing["id"],
                ),
            )
            return str(existing["id"]), "updated"

        meta = extract_markdown_metadata(resolved)
        book_id = uuid.uuid4().hex
        conn.execute(
            """
            INSERT INTO books (
                id, file_path, source_type, file_hash, file_size, format,
                title, author, description, word_count, status, added_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'unread', ?, ?)
            """,
            (
                book_id,
                str(resolved),
                source_type,
                file_hash,
                file_size,
                fmt,
                meta.title,
                meta.author,
                meta.description,
                meta.word_count,
                now,
                now,
            ),
        )
        conn.execute(
            """
            INSERT INTO reading_progress (book_id, locator_type, locator_value, progress_percent, updated_at)
            VALUES (?, 'scroll', '0', 0.0, ?)
            """,
            (book_id, now),
        )
        return book_id, "added"


def scan_library(config: AppConfig, db: Database) -> ScanResult:
    roots: list[tuple[Path, Literal["scanned", "uploaded"]]] = []
    for lib_dir in config.library_paths:
        if lib_dir.is_dir():
            roots.append((lib_dir, "scanned"))

    upload_dir = config.upload_path
    upload_dir.mkdir(parents=True, exist_ok=True)
    roots.append((upload_dir, "uploaded"))

    discovered_paths: set[str] = set()
    added = 0
    updated = 0

    for root_dir, source_type in roots:
        for file_path in sorted(root_dir.rglob("*")):
            if not file_path.is_file():
                continue
            if any(part.startswith(".") for part in file_path.relative_to(root_dir).parts):
                continue
            if file_path.suffix.lower() not in SUPPORTED_TEXT_EXTENSIONS:
                continue
            resolved_str = str(file_path.resolve())
            if resolved_str in discovered_paths:
                continue
            discovered_paths.add(resolved_str)
            _, outcome = index_single_file(db, file_path, source_type)
            if outcome == "added":
                added += 1
            elif outcome == "updated":
                updated += 1

    # Remove index entries whose backing file no longer exists on disk
    removed = 0
    with db.connect() as conn:
        rows = conn.execute("SELECT id, file_path FROM books").fetchall()
        for row in rows:
            if row["file_path"] not in discovered_paths and not Path(row["file_path"]).is_file():
                conn.execute("DELETE FROM books WHERE id = ?", (row["id"],))
                removed += 1
        total_books = int(conn.execute("SELECT COUNT(*) FROM books").fetchone()[0])

    return ScanResult(
        scanned_dirs=len(roots),
        added=added,
        updated=updated,
        removed=removed,
        total_books=total_books,
    )
