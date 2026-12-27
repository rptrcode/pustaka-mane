"""API routes for Personal Book & Reading Tracker (physical/ebook/audiobook shelves, lending, quotes & notes)."""

from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status

from ..auth import require_auth
from ..db import utc_now_iso
from ..schemas import (
    BookNoteCreate,
    BookNoteOut,
    TrackedBookCreate,
    TrackedBookFormat,
    TrackedBookOut,
    TrackedBooksSummary,
    TrackedBookStatus,
    TrackedBookUpdate,
)

router = APIRouter(prefix="/api/tracker/books", tags=["tracker"], dependencies=[Depends(require_auth)])


def _calc_progress_percent(current_page: int, total_pages: int | None, book_status: str) -> int:
    if book_status == "finished":
        return 100
    if total_pages and total_pages > 0:
        return min(100, max(0, round((current_page / total_pages) * 100)))
    return 0


def _normalize_tags(tags: list[str]) -> list[str]:
    seen: set[str] = set()
    cleaned: list[str] = []
    for raw in tags:
        tag = raw.strip()
        if tag and tag.lower() not in seen:
            seen.add(tag.lower())
            cleaned.append(tag)
    return cleaned


def _row_to_note(row: sqlite3.Row) -> BookNoteOut:
    return BookNoteOut(
        id=str(row["id"]),
        book_id=str(row["book_id"]),
        note_type=row["note_type"],
        page_number=row["page_number"],
        chapter=str(row["chapter"] or ""),
        content=str(row["content"]),
        created_at=str(row["created_at"]),
    )


def _row_to_book(row: sqlite3.Row, notes: list[BookNoteOut]) -> TrackedBookOut:
    try:
        tags = json.loads(row["tags_json"] or "[]")
        if not isinstance(tags, list):
            tags = []
    except Exception:
        tags = []
    total_pages = row["total_pages"]
    current_page = int(row["current_page"] or 0)
    book_status = str(row["status"])
    return TrackedBookOut(
        id=str(row["id"]),
        title=str(row["title"]),
        author=str(row["author"] or ""),
        isbn=str(row["isbn"] or ""),
        format=row["format"],
        language=str(row["language"] or "English"),
        status=row["status"],
        total_pages=total_pages,
        current_page=current_page,
        progress_percent=_calc_progress_percent(current_page, total_pages, book_status),
        rating=row["rating"],
        started_on=row["started_on"],
        finished_on=row["finished_on"],
        lent_to=str(row["lent_to"] or ""),
        lent_on=row["lent_on"],
        shelf_location=str(row["shelf_location"] or ""),
        tags=[str(t) for t in tags],
        review=str(row["review"] or ""),
        notes=notes,
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
    )


def _load_notes_map(conn: sqlite3.Connection, book_ids: list[str]) -> dict[str, list[BookNoteOut]]:
    if not book_ids:
        return {}
    placeholders = ",".join("?" for _ in book_ids)
    rows = conn.execute(
        f"SELECT * FROM book_notes WHERE book_id IN ({placeholders}) ORDER BY created_at DESC",
        book_ids,
    ).fetchall()
    result: dict[str, list[BookNoteOut]] = {}
    for r in rows:
        result.setdefault(str(r["book_id"]), []).append(_row_to_note(r))
    return result


@router.get("/summary", response_model=TrackedBooksSummary)
def get_summary(request: Request) -> TrackedBooksSummary:
    this_year = f"{date.today().year:04d}"
    with request.app.state.db.connect() as conn:
        rows = conn.execute("SELECT * FROM tracked_books").fetchall()

    by_status: dict[str, int] = {}
    reading_now = 0
    finished_this_year = 0
    pages_read = 0
    lent_out = 0

    for row in rows:
        st = str(row["status"])
        by_status[st] = by_status.get(st, 0) + 1
        if st == "reading":
            reading_now += 1
        if st == "finished" and str(row["finished_on"] or "").startswith(this_year):
            finished_this_year += 1
        total_p = row["total_pages"]
        curr_p = int(row["current_page"] or 0)
        if st == "finished" and total_p:
            pages_read += max(curr_p, int(total_p))
        else:
            pages_read += curr_p
        if str(row["lent_to"] or "").strip():
            lent_out += 1

    return TrackedBooksSummary(
        total=len(rows),
        reading_now=reading_now,
        finished_this_year=finished_this_year,
        pages_read=pages_read,
        lent_out=lent_out,
        by_status=by_status,
    )


@router.get("", response_model=list[TrackedBookOut])
def list_tracked_books(
    request: Request,
    status_filter: TrackedBookStatus | None = Query(default=None, alias="status"),
    book_format: TrackedBookFormat | None = Query(default=None, alias="format"),
    q: str = Query(default="", max_length=200),
    lent_only: bool = Query(default=False),
) -> list[TrackedBookOut]:
    clauses: list[str] = []
    params: list[object] = []

    if status_filter:
        clauses.append("status = ?")
        params.append(status_filter)
    if book_format:
        clauses.append("format = ?")
        params.append(book_format)
    if lent_only:
        clauses.append("TRIM(lent_to) != ''")
    if q.strip():
        like = f"%{q.strip()}%"
        clauses.append("(title LIKE ? OR author LIKE ? OR isbn LIKE ? OR tags_json LIKE ? OR shelf_location LIKE ?)")
        params.extend([like, like, like, like, like])

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    sql = f"""
        SELECT * FROM tracked_books
        {where_sql}
        ORDER BY
            CASE status
                WHEN 'reading' THEN 0
                WHEN 'to_read' THEN 1
                WHEN 'paused' THEN 2
                WHEN 'wishlist' THEN 3
                WHEN 'finished' THEN 4
                ELSE 5
            END,
            updated_at DESC
    """
    with request.app.state.db.connect() as conn:
        rows = conn.execute(sql, params).fetchall()
        notes_map = _load_notes_map(conn, [str(r["id"]) for r in rows])

    return [_row_to_book(r, notes_map.get(str(r["id"]), [])) for r in rows]


@router.get("/{book_id}", response_model=TrackedBookOut)
def get_tracked_book(book_id: str, request: Request) -> TrackedBookOut:
    with request.app.state.db.connect() as conn:
        row = conn.execute("SELECT * FROM tracked_books WHERE id = ?", (book_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tracked book not found")
        notes_map = _load_notes_map(conn, [book_id])
    return _row_to_book(row, notes_map.get(book_id, []))


@router.post("", response_model=TrackedBookOut, status_code=status.HTTP_201_CREATED)
def create_tracked_book(payload: TrackedBookCreate, request: Request) -> TrackedBookOut:
    book_id = str(uuid.uuid4())
    now = utc_now_iso()
    today_str = date.today().isoformat()

    started_on = payload.started_on
    finished_on = payload.finished_on
    current_page = payload.current_page
    if payload.status == "reading" and not started_on:
        started_on = today_str
    if payload.status == "finished":
        if not finished_on:
            finished_on = today_str
        if payload.total_pages and current_page < payload.total_pages:
            current_page = payload.total_pages
    lent_to = payload.lent_to.strip()
    lent_on = payload.lent_on or (today_str if lent_to else None)
    tags = _normalize_tags(payload.tags)

    with request.app.state.db.connect() as conn:
        conn.execute(
            """
            INSERT INTO tracked_books (
                id, title, author, isbn, format, language, status,
                total_pages, current_page, rating, started_on, finished_on,
                lent_to, lent_on, shelf_location, tags_json, review,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                book_id,
                payload.title,
                payload.author.strip(),
                payload.isbn.strip(),
                payload.format,
                payload.language.strip() or "English",
                payload.status,
                payload.total_pages,
                current_page,
                payload.rating,
                started_on,
                finished_on,
                lent_to,
                lent_on,
                payload.shelf_location.strip(),
                json.dumps(tags),
                payload.review.strip(),
                now,
                now,
            ),
        )
        row = conn.execute("SELECT * FROM tracked_books WHERE id = ?", (book_id,)).fetchone()
    assert row is not None
    return _row_to_book(row, [])


@router.put("/{book_id}", response_model=TrackedBookOut)
def update_tracked_book(book_id: str, payload: TrackedBookUpdate, request: Request) -> TrackedBookOut:
    today_str = date.today().isoformat()
    fields = payload.model_dump(exclude_unset=True)

    with request.app.state.db.connect() as conn:
        existing = conn.execute("SELECT * FROM tracked_books WHERE id = ?", (book_id,)).fetchone()
        if existing is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tracked book not found")

        merged = dict(existing)
        if "title" in fields and fields["title"] is not None:
            merged["title"] = fields["title"]
        if "author" in fields and fields["author"] is not None:
            merged["author"] = fields["author"].strip()
        if "isbn" in fields and fields["isbn"] is not None:
            merged["isbn"] = fields["isbn"].strip()
        if "format" in fields and fields["format"] is not None:
            merged["format"] = fields["format"]
        if "language" in fields and fields["language"] is not None:
            merged["language"] = fields["language"].strip() or "English"
        if "status" in fields and fields["status"] is not None:
            merged["status"] = fields["status"]
        if "total_pages" in fields:
            merged["total_pages"] = fields["total_pages"]
        if "current_page" in fields and fields["current_page"] is not None:
            merged["current_page"] = fields["current_page"]
        if "rating" in fields:
            merged["rating"] = fields["rating"]
        if "started_on" in fields:
            merged["started_on"] = fields["started_on"]
        if "finished_on" in fields:
            merged["finished_on"] = fields["finished_on"]
        if "lent_to" in fields and fields["lent_to"] is not None:
            merged["lent_to"] = fields["lent_to"].strip()
            if not merged["lent_to"]:
                merged["lent_on"] = None
            elif "lent_on" not in fields and not merged["lent_on"]:
                merged["lent_on"] = today_str
        if "lent_on" in fields:
            merged["lent_on"] = fields["lent_on"] if merged["lent_to"] else None
        if "shelf_location" in fields and fields["shelf_location"] is not None:
            merged["shelf_location"] = fields["shelf_location"].strip()
        if "tags" in fields and fields["tags"] is not None:
            merged["tags_json"] = json.dumps(_normalize_tags(fields["tags"]))
        if "review" in fields and fields["review"] is not None:
            merged["review"] = fields["review"].strip()

        if merged["status"] == "reading" and not merged["started_on"]:
            merged["started_on"] = today_str
        if merged["status"] == "finished":
            if not merged["finished_on"]:
                merged["finished_on"] = today_str
            if merged["total_pages"] and int(merged["current_page"]) < int(merged["total_pages"]):
                merged["current_page"] = int(merged["total_pages"])

        now = utc_now_iso()
        conn.execute(
            """
            UPDATE tracked_books
            SET title = ?, author = ?, isbn = ?, format = ?, language = ?, status = ?,
                total_pages = ?, current_page = ?, rating = ?, started_on = ?, finished_on = ?,
                lent_to = ?, lent_on = ?, shelf_location = ?, tags_json = ?, review = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (
                merged["title"],
                merged["author"],
                merged["isbn"],
                merged["format"],
                merged["language"],
                merged["status"],
                merged["total_pages"],
                merged["current_page"],
                merged["rating"],
                merged["started_on"],
                merged["finished_on"],
                merged["lent_to"],
                merged["lent_on"],
                merged["shelf_location"],
                merged["tags_json"],
                merged["review"],
                now,
                book_id,
            ),
        )
        updated = conn.execute("SELECT * FROM tracked_books WHERE id = ?", (book_id,)).fetchone()
        notes_map = _load_notes_map(conn, [book_id])
    assert updated is not None
    return _row_to_book(updated, notes_map.get(book_id, []))


@router.delete("/{book_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_tracked_book(book_id: str, request: Request) -> Response:
    with request.app.state.db.connect() as conn:
        cur = conn.execute("DELETE FROM tracked_books WHERE id = ?", (book_id,))
        if cur.rowcount == 0:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tracked book not found")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{book_id}/notes", response_model=BookNoteOut, status_code=status.HTTP_201_CREATED)
def add_book_note(book_id: str, payload: BookNoteCreate, request: Request) -> BookNoteOut:
    note_id = str(uuid.uuid4())
    now = utc_now_iso()
    with request.app.state.db.connect() as conn:
        exists = conn.execute("SELECT 1 FROM tracked_books WHERE id = ?", (book_id,)).fetchone()
        if exists is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tracked book not found")
        conn.execute(
            """
            INSERT INTO book_notes (id, book_id, note_type, page_number, chapter, content, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                note_id,
                book_id,
                payload.note_type,
                payload.page_number,
                payload.chapter.strip(),
                payload.content,
                now,
            ),
        )
        conn.execute("UPDATE tracked_books SET updated_at = ? WHERE id = ?", (now, book_id))
        row = conn.execute("SELECT * FROM book_notes WHERE id = ?", (note_id,)).fetchone()
    assert row is not None
    return _row_to_note(row)


@router.delete("/{book_id}/notes/{note_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_book_note(book_id: str, note_id: str, request: Request) -> Response:
    with request.app.state.db.connect() as conn:
        cur = conn.execute(
            "DELETE FROM book_notes WHERE id = ? AND book_id = ?",
            (note_id, book_id),
        )
        if cur.rowcount == 0:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Book note not found")
    return Response(status_code=status.HTTP_204_NO_CONTENT)
