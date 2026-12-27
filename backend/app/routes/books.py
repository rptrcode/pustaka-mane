from __future__ import annotations

import math
import re
import sqlite3
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile, status
from fastapi.responses import FileResponse

from ..auth import require_auth
from ..db import utc_now_iso
from ..markdown_scanner import SUPPORTED_TEXT_EXTENSIONS, index_single_file, scan_library
from ..schemas import (
    BookSummary,
    ReadingProgressResponse,
    ReadingProgressUpdate,
    ScanResult,
)

router = APIRouter(prefix="/api", tags=["books"], dependencies=[Depends(require_auth)])

SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._ -]+")


def _row_to_book_summary(row: sqlite3.Row) -> BookSummary:
    word_count = int(row["word_count"] or 0)
    est_minutes = max(1, math.ceil(word_count / 220)) if word_count > 0 else 1
    return BookSummary(
        id=str(row["id"]),
        title=str(row["title"]),
        author=str(row["author"] or ""),
        description=str(row["description"] or ""),
        format=str(row["format"]),
        source_type=row["source_type"],
        file_size=int(row["file_size"]),
        word_count=word_count,
        estimated_read_minutes=est_minutes,
        status=row["status"],
        progress_percent=float(row["progress_percent"] or 0.0),
        locator_type=str(row["locator_type"] or "scroll"),
        locator_value=str(row["locator_value"] or "0"),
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
) -> list[BookSummary]:
    clauses: list[str] = []
    params: list[str] = []

    if q.strip():
        like = f"%{q.strip()}%"
        clauses.append("(b.title LIKE ? OR b.author LIKE ? OR b.description LIKE ?)")
        params.extend([like, like, like])
    if format.strip():
        clauses.append("b.format = ?")
        params.append(format.strip().lower())
    if book_status.strip():
        clauses.append("b.status = ?")
        params.append(book_status.strip().lower())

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
    return [_row_to_book_summary(row) for row in rows]


@router.get("/books/{book_id}", response_model=BookSummary)
def get_book(book_id: str, request: Request) -> BookSummary:
    with request.app.state.db.connect() as conn:
        row = _fetch_book(conn, book_id)
    return _row_to_book_summary(row)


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

    media_type = "text/markdown; charset=utf-8" if fmt == "md" else "text/plain; charset=utf-8"
    return FileResponse(path=file_path, media_type=media_type, filename=file_path.name)


@router.post("/books/upload", response_model=BookSummary, status_code=status.HTTP_201_CREATED)
async def upload_book(request: Request, file: UploadFile = File(...)) -> BookSummary:
    if not file.filename:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Filename required")

    original_name = Path(file.filename).name
    ext = Path(original_name).suffix.lower()
    if ext not in SUPPORTED_TEXT_EXTENSIONS:
        allowed = ", ".join(sorted(SUPPORTED_TEXT_EXTENSIONS.keys()))
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported format '{ext}'. Supported in this phase: {allowed}",
        )

    safe_stem = SAFE_FILENAME_RE.sub("_", Path(original_name).stem).strip(" ._") or "document"
    upload_dir = request.app.state.config.upload_path
    upload_dir.mkdir(parents=True, exist_ok=True)

    target_path = upload_dir / f"{safe_stem}{ext}"
    if target_path.exists():
        target_path = upload_dir / f"{safe_stem}-{uuid.uuid4().hex[:6]}{ext}"

    content = await file.read()
    target_path.write_bytes(content)

    book_id, _ = index_single_file(request.app.state.db, target_path, "uploaded")
    with request.app.state.db.connect() as conn:
        row = _fetch_book(conn, book_id)
    return _row_to_book_summary(row)


@router.delete("/books/{book_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_book(book_id: str, request: Request) -> None:
    with request.app.state.db.connect() as conn:
        row = _fetch_book(conn, book_id)
        source_type = str(row["source_type"])
        file_path = Path(str(row["file_path"]))
        if source_type == "uploaded" and file_path.is_file():
            file_path.unlink()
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
