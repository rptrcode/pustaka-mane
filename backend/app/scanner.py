from __future__ import annotations

import hashlib
import logging
import shutil
import uuid
from pathlib import Path
from typing import Literal

from .config import AppConfig
from .db import Database, utc_now_iso
from .extractors import (
    SUPPORTED_EXTENSIONS,
    extract_metadata,
    infer_comic_series,
    is_colorized_filename,
    resolve_collection_upload_dir,
    save_cover_thumbnail,
)
from .schemas import ScanResult

_LOG = logging.getLogger(__name__)
_ACTIVE_JOB_STATUSES = ("queued", "provisioning", "uploading", "running", "downloading")


def compute_sha256(file_path: Path) -> str:
    h = hashlib.sha256()
    with file_path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def index_single_file(
    config: AppConfig,
    db: Database,
    file_path: Path,
    source_type: Literal["scanned", "uploaded"],
) -> tuple[str, Literal["added", "updated", "unchanged"]]:
    resolved = file_path.resolve()
    ext = resolved.suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise ValueError(f"Unsupported file extension: {ext}")

    fmt = SUPPORTED_EXTENSIONS[ext]
    file_hash = compute_sha256(resolved)
    file_size = resolved.stat().st_size
    now = utc_now_iso()
    covers_dir = config.data_path / "covers"

    with db.connect() as conn:
        existing = conn.execute(
            "SELECT id, file_hash, file_size, cover_path, series_name, series_index FROM books WHERE file_path = ?",
            (str(resolved),),
        ).fetchone()

        if existing is not None:
            if existing["file_hash"] == file_hash and existing["file_size"] == file_size:
                # Backfill inferred series metadata for previously indexed comics
                if fmt in ("cbz", "cbr", "cb7") and not str(existing["series_name"] or "").strip():
                    inf_name, inf_idx = infer_comic_series(resolved)
                    if inf_name:
                        conn.execute(
                            "UPDATE books SET series_name = ?, series_index = ?, updated_at = ? WHERE id = ?",
                            (
                                inf_name,
                                existing["series_index"] if existing["series_index"] is not None else inf_idx,
                                now,
                                str(existing["id"]),
                            ),
                        )
                        return str(existing["id"]), "updated"
                return str(existing["id"]), "unchanged"
            book_id = str(existing["id"])
            meta = extract_metadata(resolved, fmt)
            cover_path_str = existing["cover_path"]
            if meta.cover_bytes:
                saved = save_cover_thumbnail(
                    meta.cover_bytes,
                    covers_dir / f"{book_id}.webp",
                    max_width=config.scanner.cover_max_width,
                )
                if saved:
                    cover_path_str = str(saved)
            conn.execute(
                """
                UPDATE books
                SET file_hash = ?, file_size = ?, format = ?, title = ?,
                    author = ?, description = ?, language = ?, series_name = ?,
                    series_index = ?, cover_path = ?, page_count = ?, word_count = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    file_hash,
                    file_size,
                    fmt,
                    meta.title,
                    meta.author,
                    meta.description,
                    meta.language,
                    meta.series_name,
                    meta.series_index,
                    cover_path_str,
                    meta.page_count,
                    meta.word_count,
                    now,
                    book_id,
                ),
            )
            return book_id, "updated"

        book_id = uuid.uuid4().hex
        meta = extract_metadata(resolved, fmt)
        cover_path_str: str | None = None
        if meta.cover_bytes:
            saved = save_cover_thumbnail(
                meta.cover_bytes,
                covers_dir / f"{book_id}.webp",
                max_width=config.scanner.cover_max_width,
            )
            if saved:
                cover_path_str = str(saved)

        if fmt in ("epub", "mobi", "azw3", "fb2"):
            default_locator_type = "cfi"
            default_locator_value = ""
        elif fmt in ("pdf", "cbz", "cbr", "cb7"):
            default_locator_type = "page"
            default_locator_value = "1"
        else:
            default_locator_type = "scroll"
            default_locator_value = "0"

        conn.execute(
            """
            INSERT INTO books (
                id, file_path, source_type, file_hash, file_size, format,
                title, author, description, language, series_name, series_index,
                cover_path, page_count, word_count, status, added_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'unread', ?, ?)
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
                meta.language,
                meta.series_name,
                meta.series_index,
                cover_path_str,
                meta.page_count,
                meta.word_count,
                now,
                now,
            ),
        )
        conn.execute(
            """
            INSERT INTO reading_progress (book_id, locator_type, locator_value, progress_percent, updated_at)
            VALUES (?, ?, ?, 0.0, ?)
            """,
            (book_id, default_locator_type, default_locator_value, now),
        )
        return book_id, "added"


def organize_upload_directory(config: AppConfig, db: Database) -> int:
    """Move flat files directly inside `upload_dir` into collection subfolders.

    Never touches read-only `library_dirs`, skips any file referenced by an active
    processing job, and updates `books.file_path` / `processing_jobs.source_path`
    in SQLite so reading progress and job history remain intact.
    """
    upload_dir = config.upload_path
    if not upload_dir.is_dir():
        return 0
    upload_root = upload_dir.resolve()

    with db.connect() as conn:
        active_rows = conn.execute(
            f"SELECT source_path FROM processing_jobs WHERE status IN ({','.join('?' for _ in _ACTIVE_JOB_STATUSES)})",
            _ACTIVE_JOB_STATUSES,
        ).fetchall()
        active_paths = {str(Path(str(r["source_path"])).resolve()) for r in active_rows if r["source_path"]}
        book_series_map = {
            str(Path(str(r["file_path"])).resolve()): str(r["series_name"] or "")
            for r in conn.execute("SELECT file_path, series_name FROM books WHERE source_type = 'uploaded'").fetchall()
        }

    moved = 0
    for entry in sorted(upload_root.iterdir()):
        if not entry.is_file() or entry.name.startswith("."):
            continue
        if entry.suffix.lower() not in SUPPORTED_EXTENSIONS:
            continue
        old_resolved = str(entry.resolve())
        if old_resolved in active_paths:
            continue
        try:
            if entry.stat().st_size == 0:
                continue
        except OSError:
            continue

        series_name = book_series_map.get(old_resolved, "")
        target_dir = resolve_collection_upload_dir(
            upload_root,
            filename=entry.name,
            series_name=series_name,
            is_generated=is_colorized_filename(entry.name),
        )
        if target_dir.resolve() == upload_root:
            continue
        target_dir.mkdir(parents=True, exist_ok=True)
        target_path = target_dir / entry.name
        if target_path.exists():
            target_path = target_dir / f"{entry.stem}-{uuid.uuid4().hex[:6]}{entry.suffix}"
        try:
            shutil.move(str(entry), str(target_path))
        except OSError as exc:
            _LOG.warning("Failed to organize upload %s -> %s: %s", entry, target_path, exc)
            continue

        new_resolved = str(target_path.resolve())
        with db.connect() as conn:
            conn.execute(
                "UPDATE books SET file_path = ?, updated_at = ? WHERE file_path = ?",
                (new_resolved, utc_now_iso(), old_resolved),
            )
            conn.execute(
                "UPDATE processing_jobs SET source_path = ? WHERE source_path = ?",
                (new_resolved, old_resolved),
            )
        moved += 1
    return moved


def scan_library(config: AppConfig, db: Database) -> ScanResult:
    roots: list[tuple[Path, Literal["scanned", "uploaded"]]] = []
    for lib_dir in config.library_paths:
        if lib_dir.is_dir():
            roots.append((lib_dir, "scanned"))

    upload_dir = config.upload_path
    upload_dir.mkdir(parents=True, exist_ok=True)
    organize_upload_directory(config, db)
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
            if file_path.suffix.lower() not in SUPPORTED_EXTENSIONS:
                continue
            resolved_str = str(file_path.resolve())
            if resolved_str in discovered_paths:
                continue
            discovered_paths.add(resolved_str)
            _, outcome = index_single_file(config, db, file_path, source_type)
            if outcome == "added":
                added += 1
            elif outcome == "updated":
                updated += 1

    removed = 0
    with db.connect() as conn:
        rows = conn.execute("SELECT id, file_path, cover_path FROM books").fetchall()
        for row in rows:
            if row["file_path"] not in discovered_paths and not Path(row["file_path"]).is_file():
                if row["cover_path"]:
                    cover_file = Path(str(row["cover_path"]))
                    if cover_file.is_file():
                        cover_file.unlink()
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
