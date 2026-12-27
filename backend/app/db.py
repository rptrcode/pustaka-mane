from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from .schemas import AppSettings

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS app_settings (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS books (
    id TEXT PRIMARY KEY,
    file_path TEXT NOT NULL UNIQUE,
    source_type TEXT NOT NULL CHECK(source_type IN ('scanned', 'uploaded')),
    file_hash TEXT NOT NULL,
    file_size INTEGER NOT NULL,
    format TEXT NOT NULL,
    title TEXT NOT NULL,
    author TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    language TEXT NOT NULL DEFAULT '',
    series_name TEXT NOT NULL DEFAULT '',
    series_index REAL,
    cover_path TEXT,
    page_count INTEGER NOT NULL DEFAULT 0,
    word_count INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'unread' CHECK(status IN ('unread', 'reading', 'finished')),
    added_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    last_opened_at TEXT
);

CREATE TABLE IF NOT EXISTS reading_progress (
    book_id TEXT PRIMARY KEY,
    locator_type TEXT NOT NULL DEFAULT 'scroll',
    locator_value TEXT NOT NULL DEFAULT '0',
    progress_percent REAL NOT NULL DEFAULT 0.0,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (book_id) REFERENCES books(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS processing_jobs (
    id TEXT PRIMARY KEY,
    book_id TEXT,
    source_title TEXT NOT NULL,
    source_filename TEXT NOT NULL,
    source_path TEXT NOT NULL,
    job_type TEXT NOT NULL DEFAULT 'comic_colorize',
    colorize_mode TEXT NOT NULL DEFAULT 'style',
    status TEXT NOT NULL DEFAULT 'queued'
        CHECK(status IN ('queued','provisioning','uploading','running','downloading','completed','failed','cancelled')),
    gpu_requested TEXT NOT NULL DEFAULT 'L4',
    allow_t4_fallback INTEGER NOT NULL DEFAULT 0,
    gpu_used TEXT,
    progress_percent REAL NOT NULL DEFAULT 0.0,
    stage_message TEXT NOT NULL DEFAULT '',
    total_pages INTEGER NOT NULL DEFAULT 0,
    processed_pages INTEGER NOT NULL DEFAULT 0,
    skipped_color_pages INTEGER NOT NULL DEFAULT 0,
    output_book_id TEXT,
    output_title TEXT,
    error_message TEXT,
    log_tail TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT,
    seen_at TEXT,
    FOREIGN KEY (book_id) REFERENCES books(id) ON DELETE SET NULL,
    FOREIGN KEY (output_book_id) REFERENCES books(id) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS idx_books_format ON books(format);
CREATE INDEX IF NOT EXISTS idx_books_status ON books(status);
CREATE INDEX IF NOT EXISTS idx_books_last_opened ON books(last_opened_at);
CREATE INDEX IF NOT EXISTS idx_jobs_created_at ON processing_jobs(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_jobs_status ON processing_jobs(status);

CREATE TABLE IF NOT EXISTS tracked_books (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    author TEXT NOT NULL DEFAULT '',
    isbn TEXT NOT NULL DEFAULT '',
    format TEXT NOT NULL DEFAULT 'physical'
        CHECK(format IN ('physical', 'ebook', 'audiobook')),
    language TEXT NOT NULL DEFAULT 'English',
    status TEXT NOT NULL DEFAULT 'to_read'
        CHECK(status IN ('wishlist', 'to_read', 'reading', 'finished', 'paused', 'dnf')),
    total_pages INTEGER CHECK(total_pages IS NULL OR total_pages >= 1),
    current_page INTEGER NOT NULL DEFAULT 0 CHECK(current_page >= 0),
    rating INTEGER CHECK(rating IS NULL OR (rating BETWEEN 1 AND 5)),
    started_on TEXT,
    finished_on TEXT,
    lent_to TEXT NOT NULL DEFAULT '',
    lent_on TEXT,
    shelf_location TEXT NOT NULL DEFAULT '',
    tags_json TEXT NOT NULL DEFAULT '[]',
    review TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS book_notes (
    id TEXT PRIMARY KEY,
    book_id TEXT NOT NULL REFERENCES tracked_books(id) ON DELETE CASCADE,
    note_type TEXT NOT NULL DEFAULT 'quote'
        CHECK(note_type IN ('quote', 'note', 'summary')),
    page_number INTEGER CHECK(page_number IS NULL OR page_number >= 0),
    chapter TEXT NOT NULL DEFAULT '',
    content TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_tracked_books_status ON tracked_books(status);
CREATE INDEX IF NOT EXISTS idx_book_notes_book_id ON book_notes(book_id);
"""


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class Database:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.init_db()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA journal_mode = WAL")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init_db(self) -> None:
        with self.connect() as conn:
            conn.executescript(SCHEMA_SQL)
            row = conn.execute(
                "SELECT value_json FROM app_settings WHERE key = 'ui'"
            ).fetchone()
            if row is None:
                defaults = AppSettings().model_dump()
                conn.execute(
                    "INSERT INTO app_settings (key, value_json, updated_at) VALUES (?, ?, ?)",
                    ("ui", json.dumps(defaults), utc_now_iso()),
                )

    def get_settings(self) -> AppSettings:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT value_json FROM app_settings WHERE key = 'ui'"
            ).fetchone()
            if row is None:
                return AppSettings()
            return AppSettings.model_validate(json.loads(row["value_json"]))

    def update_settings(self, settings: AppSettings) -> AppSettings:
        payload = settings.model_dump()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO app_settings (key, value_json, updated_at)
                VALUES ('ui', ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value_json = excluded.value_json,
                    updated_at = excluded.updated_at
                """,
                (json.dumps(payload), utc_now_iso()),
            )
        return settings
