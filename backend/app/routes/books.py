from __future__ import annotations

import hashlib
import math
import re
import sqlite3
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile, status
from fastapi.responses import FileResponse, JSONResponse, Response

from ..auth import require_auth
from ..comics import list_comic_pages, read_comic_page
from ..db import utc_now_iso
from ..extractors import (
    SUPPORTED_EXTENSIONS,
    infer_comic_series,
    prune_empty_upload_dirs,
    resolve_collection_upload_dir,
)
from ..scanner import index_single_file, scan_library
from ..schemas import (
    COLORIZE_MODES,
    BookMetadataUpdate,
    BookSummary,
    ColorizeMode,
    ComicPageInfo,
    ComicPagesResponse,
    EncodedStyleVariant,
    ReadingProgressResponse,
    ReadingProgressUpdate,
    ScanResult,
    UploadCheckMatch,
    UploadCheckRequest,
    UploadCheckResponse,
    normalize_colorize_mode,
)

router = APIRouter(prefix="/api", tags=["books"], dependencies=[Depends(require_auth)])

SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._ -]+")
COMIC_FORMATS = {"cbz", "cbr", "cb7"}

MEDIA_TYPES: dict[str, str] = {
    "md": "text/markdown; charset=utf-8",
    "txt": "text/plain; charset=utf-8",
    "mermaid": "text/plain; charset=utf-8",
    "epub": "application/epub+zip",
    "mobi": "application/x-mobipocket-ebook",
    "azw3": "application/x-mobipocket-ebook",
    "fb2": "application/x-fictionbook+xml",
    "pdf": "application/pdf",
    "cbz": "application/vnd.comicbook+zip",
    "cbr": "application/vnd.comicbook-rar",
    "cb7": "application/x-cb7",
}


_TITLE_STYLE_RE = re.compile(r"\[Colorized(?:[\s-]*(Fast|Balanced|Rich|Style))?\]", re.IGNORECASE)


def _infer_style_from_name(name: str) -> ColorizeMode | None:
    m = _TITLE_STYLE_RE.search(name)
    if not m:
        return None
    tag = (m.group(1) or "style").strip().lower()
    return normalize_colorize_mode(tag)


def _load_encoded_style_maps(
    conn: sqlite3.Connection,
) -> tuple[
    dict[str, tuple[ColorizeMode, str | None, str | None]],
    dict[str, dict[ColorizeMode, EncodedStyleVariant]],
]:
    rows = conn.execute(
        """
        SELECT pj.book_id AS source_id,
               pj.output_book_id AS output_id,
               pj.colorize_mode,
               pj.finished_at,
               b.title AS output_title
        FROM processing_jobs pj
        JOIN books b ON b.id = pj.output_book_id
        WHERE pj.status = 'completed' AND pj.output_book_id IS NOT NULL
        ORDER BY COALESCE(pj.finished_at, pj.created_at) DESC
        """
    ).fetchall()

    output_info: dict[str, tuple[ColorizeMode, str | None, str | None]] = {}
    variants_by_source: dict[str, dict[ColorizeMode, EncodedStyleVariant]] = {}
    for r in rows:
        out_id = str(r["output_id"])
        src_id = str(r["source_id"]) if r["source_id"] else None
        mode = normalize_colorize_mode(str(r["colorize_mode"] or "style"))
        if out_id not in output_info:
            output_info[out_id] = (mode, src_id, str(r["finished_at"]) if r["finished_at"] else None)
        if src_id:
            bucket = variants_by_source.setdefault(src_id, {})
            if mode not in bucket:
                bucket[mode] = EncodedStyleVariant(
                    mode=mode,
                    book_id=out_id,
                    title=str(r["output_title"]),
                )
    return output_info, variants_by_source


def _row_to_book_summary(
    row: sqlite3.Row,
    *,
    output_info: dict[str, tuple[ColorizeMode, str | None, str | None]] | None = None,
    variants_by_source: dict[str, dict[ColorizeMode, EncodedStyleVariant]] | None = None,
) -> BookSummary:
    word_count = int(row["word_count"] or 0)
    est_minutes = max(1, math.ceil(word_count / 220)) if word_count > 0 else 0
    cover_path = row["cover_path"]
    has_cover = bool(cover_path and Path(str(cover_path)).is_file())
    book_id = str(row["id"])
    title = str(row["title"])
    fmt = str(row["format"])

    own_mode: ColorizeMode | None = None
    conversion_completed_at: str | None = None
    source_book_id: str | None = None
    encoded_styles: list[EncodedStyleVariant] = []
    series_name = str(row["series_name"] or "")
    series_index = row["series_index"]
    if fmt in COMIC_FORMATS:
        if not series_name:
            inf_name, inf_idx = infer_comic_series(Path(str(row["file_path"])))
            series_name = inf_name
            if series_index is None:
                series_index = inf_idx
        if output_info and book_id in output_info:
            own_mode, source_book_id, conversion_completed_at = output_info[book_id]
        else:
            own_mode = _infer_style_from_name(title) or _infer_style_from_name(str(row["file_path"]))

        family_source = source_book_id or book_id
        if variants_by_source and family_source in variants_by_source:
            vmap = variants_by_source[family_source]
            encoded_styles = [vmap[m] for m in COLORIZE_MODES if m in vmap]
        elif own_mode is not None:
            encoded_styles = [EncodedStyleVariant(mode=own_mode, book_id=book_id, title=title)]

    return BookSummary(
        id=book_id,
        title=title,
        filename=Path(str(row["file_path"])).name,
        author=str(row["author"] or ""),
        description=str(row["description"] or ""),
        format=fmt,
        source_type=row["source_type"],
        file_size=int(row["file_size"]),
        word_count=word_count,
        estimated_read_minutes=est_minutes,
        page_count=int(row["page_count"] or 0),
        language=str(row["language"] or ""),
        series_name=series_name,
        series_index=series_index,
        has_cover=has_cover,
        cover_url=f"/api/books/{book_id}/cover" if has_cover else None,
        colorize_mode=own_mode,
        conversion_completed_at=conversion_completed_at,
        source_book_id=source_book_id,
        encoded_styles=encoded_styles,
        status=row["status"],
        progress_percent=float(row["progress_percent"] or 0.0),
        locator_type=str(row["locator_type"] or "scroll"),
        locator_value=str(row["locator_value"] or ""),
        added_at=str(row["added_at"]),
        updated_at=str(row["updated_at"]),
        last_opened_at=row["last_opened_at"],
    )


def _fetch_book(conn: sqlite3.Connection, book_id: str) -> sqlite3.Row:
    row = conn.execute(
        """
        SELECT b.*, rp.locator_type, rp.locator_value, rp.progress_percent
        FROM books b
        LEFT JOIN reading_progress rp ON rp.book_id = b.id
        WHERE b.id = ?
        """,
        (book_id,),
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Book not found")
    return row


@router.get("/books", response_model=list[BookSummary])
def list_books(
    request: Request,
    q: str = Query(default="", max_length=200),
    format: str = Query(default="", max_length=20),
    book_status: str = Query(default="", alias="status", max_length=20),
    source_type: str = Query(default="", max_length=20),
) -> list[BookSummary]:
    clauses: list[str] = []
    params: list[str] = []

    if q.strip():
        like = f"%{q.strip()}%"
        clauses.append(
            "(b.title LIKE ? OR b.author LIKE ? OR b.description LIKE ? OR b.series_name LIKE ?)"
        )
        params.extend([like, like, like, like])
    if format.strip():
        fmt_clean = format.strip().lower()
        if fmt_clean == "kindle":
            clauses.append("b.format IN ('mobi', 'azw3')")
        elif fmt_clean == "comic":
            clauses.append("b.format IN ('cbz', 'cbr', 'cb7')")
        elif fmt_clean == "books":
            clauses.append("b.format NOT IN ('cbz', 'cbr', 'cb7')")
        else:
            clauses.append("b.format = ?")
            params.append(fmt_clean)
    if book_status.strip():
        clauses.append("b.status = ?")
        params.append(book_status.strip().lower())
    if source_type.strip().lower() in ("uploaded", "scanned"):
        clauses.append("b.source_type = ?")
        params.append(source_type.strip().lower())

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    sql = f"""
        SELECT b.*, rp.locator_type, rp.locator_value, rp.progress_percent
        FROM books b
        LEFT JOIN reading_progress rp ON rp.book_id = b.id
        {where_sql}
        ORDER BY COALESCE(b.last_opened_at, b.added_at) DESC, b.title COLLATE NOCASE ASC
    """
    with request.app.state.db.connect() as conn:
        rows = conn.execute(sql, params).fetchall()
        output_info, variants_by_source = _load_encoded_style_maps(conn)
    return [
        _row_to_book_summary(
            row,
            output_info=output_info,
            variants_by_source=variants_by_source,
        )
        for row in rows
    ]


@router.get("/books/{book_id}", response_model=BookSummary)
def get_book(book_id: str, request: Request) -> BookSummary:
    with request.app.state.db.connect() as conn:
        row = _fetch_book(conn, book_id)
        output_info, variants_by_source = _load_encoded_style_maps(conn)
    return _row_to_book_summary(
        row,
        output_info=output_info,
        variants_by_source=variants_by_source,
    )


@router.patch("/books/{book_id}", response_model=BookSummary)
def update_book_metadata(
    book_id: str,
    payload: BookMetadataUpdate,
    request: Request,
) -> BookSummary:
    updates: list[str] = []
    params: list[object] = []
    if payload.title is not None:
        cleaned_title = payload.title.strip()
        if not cleaned_title:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Title cannot be empty")
        updates.append("title = ?")
        params.append(cleaned_title)
    if payload.series_name is not None:
        updates.append("series_name = ?")
        params.append(payload.series_name.strip())
    if "series_index" in payload.model_fields_set:
        updates.append("series_index = ?")
        params.append(payload.series_index)

    with request.app.state.db.connect() as conn:
        _fetch_book(conn, book_id)
        if updates:
            updates.append("updated_at = ?")
            params.append(utc_now_iso())
            params.append(book_id)
            conn.execute(f"UPDATE books SET {', '.join(updates)} WHERE id = ?", params)
        row = _fetch_book(conn, book_id)
        output_info, variants_by_source = _load_encoded_style_maps(conn)
    return _row_to_book_summary(
        row,
        output_info=output_info,
        variants_by_source=variants_by_source,
    )


@router.get("/books/{book_id}/cover")
def get_book_cover(book_id: str, request: Request) -> FileResponse:
    with request.app.state.db.connect() as conn:
        row = _fetch_book(conn, book_id)
        cover_path_raw = row["cover_path"]
    if not cover_path_raw:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Cover not found")
    cover_path = Path(str(cover_path_raw))
    if not cover_path.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Cover file missing")
    return FileResponse(
        path=cover_path,
        media_type="image/webp",
        headers={"Cache-Control": "public, max-age=86400"},
    )


@router.get("/books/{book_id}/file")
def get_book_file(book_id: str, request: Request) -> FileResponse:
    with request.app.state.db.connect() as conn:
        row = _fetch_book(conn, book_id)
        file_path = Path(str(row["file_path"]))
        if not file_path.is_file():
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Backing file no longer exists on disk",
            )
        conn.execute(
            "UPDATE books SET last_opened_at = ? WHERE id = ?",
            (utc_now_iso(), book_id),
        )
        fmt = str(row["format"])

    media_type = MEDIA_TYPES.get(fmt, "application/octet-stream")
    return FileResponse(path=file_path, media_type=media_type, filename=file_path.name)


@router.get("/books/{book_id}/pages", response_model=ComicPagesResponse)
def get_comic_pages(book_id: str, request: Request) -> ComicPagesResponse:
    with request.app.state.db.connect() as conn:
        row = _fetch_book(conn, book_id)
        fmt = str(row["format"])
        file_path = Path(str(row["file_path"]))
        if fmt not in COMIC_FORMATS:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Format '{fmt}' does not support comic page streaming",
            )
        if not file_path.is_file():
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Backing comic archive no longer exists on disk",
            )
        conn.execute(
            "UPDATE books SET last_opened_at = ? WHERE id = ?",
            (utc_now_iso(), book_id),
        )

    page_names = list_comic_pages(file_path, fmt)
    pages = [
        ComicPageInfo(
            index=idx,
            name=Path(name).name,
            url=f"/api/books/{book_id}/pages/{idx}",
        )
        for idx, name in enumerate(page_names)
    ]
    return ComicPagesResponse(book_id=book_id, page_count=len(pages), pages=pages)


@router.get("/books/{book_id}/pages/{page_index}")
def get_comic_page(book_id: str, page_index: int, request: Request) -> Response:
    with request.app.state.db.connect() as conn:
        row = _fetch_book(conn, book_id)
        fmt = str(row["format"])
        file_path = Path(str(row["file_path"]))

    if fmt not in COMIC_FORMATS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Format '{fmt}' does not support comic page streaming",
        )
    if not file_path.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Backing comic archive no longer exists on disk",
        )

    try:
        data, media_type, _filename = read_comic_page(file_path, fmt, page_index)
    except IndexError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to extract comic page: {exc}",
        ) from exc

    return Response(
        content=data,
        media_type=media_type,
        headers={"Cache-Control": "public, max-age=86400"},
    )


@router.post("/books/check-uploaded", response_model=UploadCheckResponse)
def check_uploaded_books(payload: UploadCheckRequest, request: Request) -> UploadCheckResponse:
    results: list[UploadCheckMatch] = []
    with request.app.state.db.connect() as conn:
        all_rows = conn.execute("SELECT id, title, file_path, file_hash, file_size FROM books").fetchall()
        by_hash = {
            str(r["file_hash"]): r
            for r in all_rows
            if Path(str(r["file_path"])).is_file()
        }
        by_name_size: dict[tuple[str, int], sqlite3.Row] = {}
        for r in all_rows:
            if Path(str(r["file_path"])).is_file():
                key = (Path(str(r["file_path"])).name.lower(), int(r["file_size"]))
                by_name_size.setdefault(key, r)

    for item in payload.files:
        match: sqlite3.Row | None = None
        if item.sha256:
            match = by_hash.get(item.sha256.strip().lower())
        if match is None:
            key = (Path(item.filename).name.lower(), int(item.file_size))
            match = by_name_size.get(key)
        if match is not None:
            results.append(
                UploadCheckMatch(
                    filename=item.filename,
                    exists=True,
                    book_id=str(match["id"]),
                    title=str(match["title"]),
                )
            )
        else:
            results.append(UploadCheckMatch(filename=item.filename, exists=False))

    return UploadCheckResponse(results=results)


@router.post("/books/upload", response_model=BookSummary, status_code=status.HTTP_201_CREATED)
async def upload_book(
    request: Request,
    file: UploadFile = File(...),
    ignore_duplicates: bool = Form(default=True),
) -> BookSummary | JSONResponse:
    if not file.filename:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Filename required")

    original_name = Path(file.filename).name
    ext = Path(original_name).suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        allowed = ", ".join(sorted(SUPPORTED_EXTENSIONS.keys()))
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported format '{ext}'. Supported formats: {allowed}",
        )

    content = await file.read()
    content_hash = hashlib.sha256(content).hexdigest()

    if ignore_duplicates:
        with request.app.state.db.connect() as conn:
            existing = conn.execute(
                "SELECT id, file_path FROM books WHERE file_hash = ? LIMIT 1",
                (content_hash,),
            ).fetchone()
            if existing is not None and Path(str(existing["file_path"])).is_file():
                row = _fetch_book(conn, str(existing["id"]))
                output_info, variants_by_source = _load_encoded_style_maps(conn)
                summary = _row_to_book_summary(
                    row,
                    output_info=output_info,
                    variants_by_source=variants_by_source,
                )
                return JSONResponse(
                    content=summary.model_dump(),
                    status_code=status.HTTP_200_OK,
                    headers={"X-Pustaka-Duplicate": "true"},
                )

    safe_stem = SAFE_FILENAME_RE.sub("_", Path(original_name).stem).strip(" ._") or "document"
    upload_dir = request.app.state.config.upload_path
    target_dir = resolve_collection_upload_dir(upload_dir, filename=f"{safe_stem}{ext}")
    target_dir.mkdir(parents=True, exist_ok=True)

    target_path = target_dir / f"{safe_stem}{ext}"
    if target_path.exists():
        target_path = target_dir / f"{safe_stem}-{uuid.uuid4().hex[:6]}{ext}"

    target_path.write_bytes(content)

    book_id, _ = index_single_file(
        request.app.state.config, request.app.state.db, target_path, "uploaded"
    )
    with request.app.state.db.connect() as conn:
        row = _fetch_book(conn, book_id)
        output_info, variants_by_source = _load_encoded_style_maps(conn)
    return _row_to_book_summary(
        row,
        output_info=output_info,
        variants_by_source=variants_by_source,
    )


@router.delete("/books/{book_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_book(book_id: str, request: Request) -> None:
    delete_books([book_id], request)


@router.post("/books/delete-batch", status_code=status.HTTP_204_NO_CONTENT)
def delete_books_batch(book_ids: list[str], request: Request) -> None:
    """Delete a selected set of book records and managed uploaded files."""
    if not book_ids:
        return
    delete_books(book_ids, request)


def delete_books(book_ids: list[str], request: Request) -> None:
    """Delete book records, unlinking files only from the managed upload inbox."""
    with request.app.state.db.connect() as conn:
        for book_id in dict.fromkeys(book_ids):
            row = _fetch_book(conn, book_id)
            file_path = Path(str(row["file_path"]))
            if row["source_type"] == "uploaded" and file_path.is_file():
                file_path.unlink()
                prune_empty_upload_dirs(file_path, request.app.state.config.upload_path)
            cover_path_raw = row["cover_path"]
            if cover_path_raw and Path(str(cover_path_raw)).is_file():
                Path(str(cover_path_raw)).unlink()
            conn.execute("DELETE FROM books WHERE id = ?", (book_id,))


@router.post("/library/scan", response_model=ScanResult)
def trigger_scan(request: Request) -> ScanResult:
    return scan_library(request.app.state.config, request.app.state.db)


@router.get("/books/{book_id}/progress", response_model=ReadingProgressResponse)
def get_progress(book_id: str, request: Request) -> ReadingProgressResponse:
    with request.app.state.db.connect() as conn:
        row = _fetch_book(conn, book_id)
        rp = conn.execute(
            "SELECT * FROM reading_progress WHERE book_id = ?",
            (book_id,),
        ).fetchone()
    return ReadingProgressResponse(
        book_id=book_id,
        locator_type=str(rp["locator_type"]) if rp else "scroll",
        locator_value=str(rp["locator_value"]) if rp else "0",
        progress_percent=float(rp["progress_percent"]) if rp else 0.0,
        status=row["status"],
        updated_at=str(rp["updated_at"]) if rp else str(row["updated_at"]),
    )


@router.put("/books/{book_id}/progress", response_model=ReadingProgressResponse)
def update_progress(
    book_id: str, payload: ReadingProgressUpdate, request: Request
) -> ReadingProgressResponse:
    now = utc_now_iso()
    with request.app.state.db.connect() as conn:
        row = _fetch_book(conn, book_id)
        new_status = payload.status
        if new_status is None:
            if payload.progress_percent >= 98.0:
                new_status = "finished"
            elif payload.progress_percent > 0.5:
                new_status = "reading"
            else:
                new_status = row["status"]

        conn.execute(
            """
            INSERT INTO reading_progress (book_id, locator_type, locator_value, progress_percent, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(book_id) DO UPDATE SET
                locator_type = excluded.locator_type,
                locator_value = excluded.locator_value,
                progress_percent = excluded.progress_percent,
                updated_at = excluded.updated_at
            """,
            (
                book_id,
                payload.locator_type,
                payload.locator_value,
                payload.progress_percent,
                now,
            ),
        )
        conn.execute(
            "UPDATE books SET status = ?, last_opened_at = ?, updated_at = ? WHERE id = ?",
            (new_status, now, now, book_id),
        )

    return ReadingProgressResponse(
        book_id=book_id,
        locator_type=payload.locator_type,
        locator_value=payload.locator_value,
        progress_percent=payload.progress_percent,
        status=new_status,
        updated_at=now,
    )
