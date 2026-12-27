"""Background Colab GPU job queue and SQLite state manager."""

from __future__ import annotations

import logging
import queue
import re
import sqlite3
import threading
import uuid
from pathlib import Path

from .colab_runner import ColabCancelledError, ColabComicRunner
from .config import AppConfig
from .db import Database, utc_now_iso
from .scanner import index_single_file
from .schemas import ColabJobSummary, ColabJobType

_LOG = logging.getLogger(__name__)
SAFE_STEM_RE = re.compile(r"[^A-Za-z0-9._ -]+")
ACTIVE_STATUSES = ("queued", "provisioning", "uploading", "running", "downloading")
TERMINAL_STATUSES = ("completed", "failed", "cancelled")


def _row_to_job_summary(row: sqlite3.Row) -> ColabJobSummary:
    return ColabJobSummary(
        id=str(row["id"]),
        book_id=row["book_id"],
        source_title=str(row["source_title"]),
        source_filename=str(row["source_filename"]),
        job_type=row["job_type"],
        status=row["status"],
        gpu_requested=str(row["gpu_requested"]),
        gpu_used=row["gpu_used"],
        progress_percent=float(row["progress_percent"] or 0.0),
        stage_message=str(row["stage_message"] or ""),
        total_pages=int(row["total_pages"] or 0),
        processed_pages=int(row["processed_pages"] or 0),
        skipped_color_pages=int(row["skipped_color_pages"] or 0),
        output_book_id=row["output_book_id"],
        output_title=row["output_title"],
        error_message=row["error_message"],
        log_tail=str(row["log_tail"] or ""),
        created_at=str(row["created_at"]),
        started_at=row["started_at"],
        finished_at=row["finished_at"],
        seen_at=row["seen_at"],
    )


class ColabJobManager:
    """Single-worker background queue executing Colab L4 GPU processing jobs."""

    def __init__(
        self,
        config: AppConfig,
        db: Database,
        *,
        runner: ColabComicRunner | None = None,
    ) -> None:
        self._config = config
        self._db = db
        self._runner = runner or ColabComicRunner(config)
        self._queue: queue.Queue[str | None] = queue.Queue()
        self._stop_event = threading.Event()
        self._lock = threading.Lock()
        self._cancel_events: dict[str, threading.Event] = {}
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop_event.clear()

        # Recover jobs from any previous server restart
        now = utc_now_iso()
        with self._db.connect() as conn:
            conn.execute(
                """
                UPDATE processing_jobs
                SET status = 'failed',
                    stage_message = 'Interrupted by server restart',
                    error_message = 'Interrupted by server restart',
                    finished_at = ?
                WHERE status IN ('provisioning', 'uploading', 'running', 'downloading')
                """,
                (now,),
            )
            queued_rows = conn.execute(
                "SELECT id FROM processing_jobs WHERE status = 'queued' ORDER BY created_at ASC"
            ).fetchall()

        for row in queued_rows:
            self._queue.put(str(row["id"]))

        self._thread = threading.Thread(
            target=self._worker_loop, name="pustaka-colab-worker", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        with self._lock:
            for ev in self._cancel_events.values():
                ev.set()
        self._queue.put(None)
        if self._thread is not None:
            self._thread.join(timeout=3.0)
            self._thread = None

    def enqueue_job(
        self,
        *,
        source_path: Path,
        source_title: str,
        book_id: str | None = None,
        job_type: ColabJobType = "comic_colorize",
        gpu: str | None = None,
    ) -> ColabJobSummary:
        job_id = str(uuid.uuid4())
        now = utc_now_iso()
        gpu_req = (gpu or self._config.colab.default_gpu or "L4").strip().upper()

        with self._db.connect() as conn:
            conn.execute(
                """
                INSERT INTO processing_jobs (
                    id, book_id, source_title, source_filename, source_path,
                    job_type, status, gpu_requested, progress_percent,
                    stage_message, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'queued', ?, 0.0, ?, ?)
                """,
                (
                    job_id,
                    book_id,
                    source_title,
                    source_path.name,
                    str(source_path),
                    job_type,
                    gpu_req,
                    f"Queued for Colab {gpu_req} GPU",
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM processing_jobs WHERE id = ?", (job_id,)).fetchone()

        assert row is not None
        self._queue.put(job_id)
        return _row_to_job_summary(row)

    def list_jobs(self, limit: int = 30) -> tuple[list[ColabJobSummary], int, int]:
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM processing_jobs ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
            active_count = int(
                conn.execute(
                    "SELECT COUNT(*) FROM processing_jobs WHERE status IN ('queued','provisioning','uploading','running','downloading')"
                ).fetchone()[0]
            )
            unread_count = int(
                conn.execute(
                    "SELECT COUNT(*) FROM processing_jobs WHERE status IN ('completed','failed','cancelled') AND seen_at IS NULL"
                ).fetchone()[0]
            )
        return [_row_to_job_summary(r) for r in rows], active_count, unread_count

    def get_job(self, job_id: str) -> ColabJobSummary | None:
        with self._db.connect() as conn:
            row = conn.execute("SELECT * FROM processing_jobs WHERE id = ?", (job_id,)).fetchone()
        return _row_to_job_summary(row) if row is not None else None

    def cancel_job(self, job_id: str) -> ColabJobSummary | None:
        with self._lock:
            ev = self._cancel_events.get(job_id)
            if ev is not None:
                ev.set()

        now = utc_now_iso()
        with self._db.connect() as conn:
            row = conn.execute("SELECT * FROM processing_jobs WHERE id = ?", (job_id,)).fetchone()
            if row is None:
                return None
            if row["status"] == "queued":
                conn.execute(
                    """
                    UPDATE processing_jobs
                    SET status = 'cancelled',
                        stage_message = 'Cancelled by user',
                        finished_at = ?,
                        seen_at = ?
                    WHERE id = ?
                    """,
                    (now, now, job_id),
                )
            elif row["status"] in ACTIVE_STATUSES:
                conn.execute(
                    "UPDATE processing_jobs SET stage_message = 'Cancelling Colab runtime...' WHERE id = ?",
                    (job_id,),
                )
            updated = conn.execute("SELECT * FROM processing_jobs WHERE id = ?", (job_id,)).fetchone()
        return _row_to_job_summary(updated) if updated is not None else None

    def mark_all_seen(self) -> int:
        now = utc_now_iso()
        with self._db.connect() as conn:
            cur = conn.execute(
                """
                UPDATE processing_jobs
                SET seen_at = ?
                WHERE status IN ('completed','failed','cancelled') AND seen_at IS NULL
                """,
                (now,),
            )
            return cur.rowcount

    def _update_job(self, job_id: str, **fields: object) -> None:
        if not fields:
            return
        cols = ", ".join(f"{k} = ?" for k in fields)
        vals = list(fields.values()) + [job_id]
        with self._db.connect() as conn:
            conn.execute(f"UPDATE processing_jobs SET {cols} WHERE id = ?", vals)

    def _worker_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                job_id = self._queue.get(timeout=0.5)
            except queue.Empty:
                continue
            if job_id is None:
                break
            try:
                self._process_job(job_id)
            except Exception as exc:  # pragma: no cover - defensive guard
                _LOG.exception("Unhandled error in Colab worker for job %s: %s", job_id, exc)
            finally:
                self._queue.task_done()

    def _process_job(self, job_id: str) -> None:
        with self._db.connect() as conn:
            row = conn.execute("SELECT * FROM processing_jobs WHERE id = ?", (job_id,)).fetchone()
        if row is None or row["status"] != "queued":
            return

        cancel_event = threading.Event()
        with self._lock:
            self._cancel_events[job_id] = cancel_event

        log_lines: list[str] = []

        def _append_log(line: str) -> None:
            log_lines.append(line)
            if len(log_lines) > 80:
                del log_lines[: len(log_lines) - 80]
            self._update_job(job_id, log_tail="\n".join(log_lines))

        def _on_status(status_val: str, stage: str, pct: float | None) -> None:
            updates: dict[str, object] = {"status": status_val, "stage_message": stage}
            if pct is not None:
                updates["progress_percent"] = pct
            self._update_job(job_id, **updates)

        def _on_progress(processed: int, total: int, skipped: int) -> None:
            pct = 12.0 + (80.0 * (processed / max(1, total)))
            stage = f"Colorizing page {processed}/{total}" + (
                f" ({skipped} already color)" if skipped > 0 else ""
            )
            self._update_job(
                job_id,
                status="running",
                total_pages=total,
                processed_pages=processed,
                skipped_color_pages=skipped,
                progress_percent=round(min(92.0, pct), 1),
                stage_message=stage,
            )

        try:
            source_path = Path(str(row["source_path"]))
            if not source_path.is_file():
                raise FileNotFoundError(f"Source file no longer exists: {source_path.name}")

            self._update_job(
                job_id,
                status="provisioning",
                started_at=utc_now_iso(),
                progress_percent=2.0,
                stage_message=f"Provisioning Colab {row['gpu_requested']} GPU...",
            )

            safe_stem = SAFE_STEM_RE.sub("_", source_path.stem).strip(" ._") or "comic"
            upload_dir = self._config.upload_path
            upload_dir.mkdir(parents=True, exist_ok=True)
            out_path = upload_dir / f"{safe_stem} [Colorized].cbz"
            if out_path.exists():
                out_path = upload_dir / f"{safe_stem} [Colorized]-{uuid.uuid4().hex[:6]}.cbz"

            result = self._runner.colorize_comic(
                input_path=source_path,
                output_path=out_path,
                gpu=str(row["gpu_requested"]),
                on_status=_on_status,
                on_progress=_on_progress,
                on_log=_append_log,
                cancel_event=cancel_event,
            )

            if not out_path.is_file():
                raise RuntimeError("Colab finished without producing an output archive")

            self._update_job(
                job_id,
                status="downloading",
                gpu_used=result.gpu_used,
                progress_percent=97.0,
                stage_message="Indexing colorized comic into library...",
            )

            output_book_id, _ = index_single_file(self._config, self._db, out_path, "uploaded")
            with self._db.connect() as conn:
                out_book = conn.execute(
                    "SELECT title FROM books WHERE id = ?", (output_book_id,)
                ).fetchone()
            output_title = str(out_book["title"]) if out_book else out_path.stem

            done_msg = (
                f"Colorized on {result.gpu_used} "
                f"({max(0, result.total_pages - result.skipped_color_pages)} B&W colorized, "
                f"{result.skipped_color_pages} color kept)"
                if result.total_pages > 0
                else f"Colorized on {result.gpu_used}"
            )
            self._update_job(
                job_id,
                status="completed",
                gpu_used=result.gpu_used,
                progress_percent=100.0,
                total_pages=result.total_pages,
                processed_pages=result.processed_pages,
                skipped_color_pages=result.skipped_color_pages,
                output_book_id=output_book_id,
                output_title=output_title,
                stage_message=done_msg,
                finished_at=utc_now_iso(),
                seen_at=None,
            )
        except ColabCancelledError:
            self._update_job(
                job_id,
                status="cancelled",
                stage_message="Cancelled by user",
                finished_at=utc_now_iso(),
                seen_at=utc_now_iso(),
            )
        except Exception as exc:
            _LOG.warning("Colab job %s failed: %s", job_id, exc)
            self._update_job(
                job_id,
                status="failed",
                stage_message="Colab processing failed",
                error_message=str(exc)[:600],
                finished_at=utc_now_iso(),
                seen_at=None,
            )
        finally:
            with self._lock:
                self._cancel_events.pop(job_id, None)
