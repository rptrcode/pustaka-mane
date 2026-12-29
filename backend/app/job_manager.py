"""Background Colab GPU job queue and SQLite state manager."""

from __future__ import annotations

import logging
import queue
import re
import sqlite3
import threading
import uuid
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path

from .colab_runner import (
    ColabActiveSession,
    ColabCancelledError,
    ColabComicRunner,
    ColabRunResult,
    parse_gpu_candidates,
)
from .config import AppConfig
from .db import Database, utc_now_iso
from .extractors import resolve_collection_upload_dir
from .scanner import index_single_file
from .schemas import (
    COLORIZE_MODE_LABELS,
    ColabJobSummary,
    ColabJobType,
    ColorizeMode,
    normalize_colorize_mode,
)

_LOG = logging.getLogger(__name__)
SAFE_STEM_RE = re.compile(r"[^A-Za-z0-9._ -]+")
ACTIVE_STATUSES = ("queued", "provisioning", "uploading", "running", "downloading")
TERMINAL_STATUSES = ("completed", "failed", "cancelled")
_PROGRESS_LINE_RE = re.compile(r"^PUSTAKA_PROGRESS\s+(\d+)\s+(\d+)\s+(\d+)$")
_PCT_PROGRESS_RE = re.compile(r"\b\d{1,3}(?:\.\d+)?%")


def _transient_line_kind(line: str) -> str | None:
    if line.startswith("[progress] "):
        return "progress"
    if line.startswith("[upload] Chunk "):
        return "upload_chunk"
    if line.startswith("[download] Chunk "):
        return "download_chunk"
    if "[colab hb]" in line:
        return "heartbeat"
    if _PCT_PROGRESS_RE.search(line) and (
        "|" in line or "/s" in line or "upload" in line.lower() or "download" in line.lower()
    ):
        return "transfer_pct"
    return None


def append_console_line(log_lines: list[str], raw_line: str, max_lines: int = 80) -> None:
    """Append a console line, updating consecutive transient progress lines in-place."""
    line = raw_line.strip()
    if not line:
        return
    if m := _PROGRESS_LINE_RE.match(line):
        done, total, skipped = int(m.group(1)), int(m.group(2)), int(m.group(3))
        line = f"[progress] Page {done}/{total}" + (f" ({skipped} color kept)" if skipped > 0 else "")
    elif line.startswith("PUSTAKA_STAGE "):
        line = f"[stage] {line[len('PUSTAKA_STAGE '):]}"

    kind = _transient_line_kind(line)
    if kind is not None and log_lines and _transient_line_kind(log_lines[-1]) == kind:
        log_lines[-1] = line
    else:
        log_lines.append(line)
        if len(log_lines) > max_lines:
            del log_lines[: len(log_lines) - max_lines]


def _row_to_job_summary(
    row: sqlite3.Row, *, queue_position: int | None = None
) -> ColabJobSummary:
    return ColabJobSummary(
        id=str(row["id"]),
        book_id=row["book_id"],
        source_title=str(row["source_title"]),
        source_filename=str(row["source_filename"]),
        job_type=row["job_type"],
        colorize_mode=normalize_colorize_mode(
            row["colorize_mode"] if "colorize_mode" in row.keys() else "style"
        ),
        status=row["status"],
        gpu_requested=str(row["gpu_requested"]),
        allow_t4_fallback=bool(row["allow_t4_fallback"]),
        gpu_used=row["gpu_used"],
        queue_position=queue_position,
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
        self._batch_lock = threading.Lock()
        self._cancel_events: dict[str, threading.Event] = {}
        self._thread: threading.Thread | None = None
        self._transfers = ThreadPoolExecutor(max_workers=3, thread_name_prefix="pustaka-colab-transfer")
        self._prefetched: dict[str, Future[None]] = {}
        self._downloads: list[Future[None]] = []

    def _wait_transfers(self) -> None:
        for future in self._downloads:
            try:
                future.result()
            except Exception:
                _LOG.exception("Background Colab download failed")
        self._downloads.clear()
        for future in self._prefetched.values():
            try:
                future.result()
            except Exception:
                _LOG.exception("Background Colab upload failed")
        self._prefetched.clear()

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
            self._thread.join(timeout=15.0)
            self._thread = None
        self._wait_transfers()
        self._runner.stop_active_session()
        self._transfers.shutdown(wait=True)

    def enqueue_job(
        self,
        *,
        source_path: Path,
        source_title: str,
        book_id: str | None = None,
        job_type: ColabJobType = "comic_colorize",
        gpu: str | None = None,
        allow_t4_fallback: bool | None = None,
        colorize_mode: ColorizeMode = "style",
    ) -> ColabJobSummary:
        job_id = str(uuid.uuid4())
        now = utc_now_iso()
        gpu_req = (gpu or self._config.colab.default_gpu or "T4").strip().upper()
        eff_fallback = (
            self._config.colab.allow_t4_fallback
            if allow_t4_fallback is None
            else bool(allow_t4_fallback)
        )
        if gpu_req == "T4":
            eff_fallback = False
        eff_mode: ColorizeMode = normalize_colorize_mode(colorize_mode)
        gpu_label = f"{gpu_req} (T4 fallback)" if eff_fallback else gpu_req

        with self._db.connect() as conn:
            # Prevent duplicate active job for the exact same source comic + richness mode
            if book_id is not None:
                existing_active = conn.execute(
                    """
                    SELECT * FROM processing_jobs
                    WHERE book_id = ?
                      AND colorize_mode = ?
                      AND status IN ('queued','provisioning','uploading','running','downloading')
                    ORDER BY created_at ASC
                    LIMIT 1
                    """,
                    (book_id, eff_mode),
                ).fetchone()
                if existing_active is not None:
                    q_pos = self._compute_queue_position(conn, str(existing_active["id"]))
                    return _row_to_job_summary(existing_active, queue_position=q_pos)

            conn.execute(
                """
                INSERT INTO processing_jobs (
                    id, book_id, source_title, source_filename, source_path,
                    job_type, colorize_mode, status, gpu_requested, allow_t4_fallback, progress_percent,
                    stage_message, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'queued', ?, ?, 0.0, ?, ?)
                """,
                (
                    job_id,
                    book_id,
                    source_title,
                    source_path.name,
                    str(source_path),
                    job_type,
                    eff_mode,
                    gpu_req,
                    1 if eff_fallback else 0,
                    f"Queued for Colab {gpu_label} GPU ({eff_mode})",
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM processing_jobs WHERE id = ?", (job_id,)).fetchone()
            q_pos = self._compute_queue_position(conn, job_id)

        assert row is not None
        self._queue.put(job_id)
        return _row_to_job_summary(row, queue_position=q_pos)

    def enqueue_batch_jobs(self, jobs: list[dict[str, object]]) -> list[ColabJobSummary]:
        """Publish a batch to the worker only after every job has entered the queue."""
        with self._batch_lock:
            return [self.enqueue_job(**job) for job in jobs]

    @staticmethod
    def _compute_queue_position(conn: sqlite3.Connection, job_id: str) -> int | None:
        queued_ids = [
            str(r["id"])
            for r in conn.execute(
                "SELECT id FROM processing_jobs WHERE status = 'queued' ORDER BY created_at ASC"
            ).fetchall()
        ]
        try:
            return queued_ids.index(job_id) + 1
        except ValueError:
            return None

    def retry_job(
        self,
        job_id: str,
        *,
        gpu: str | None = None,
        allow_t4_fallback: bool | None = None,
        colorize_mode: ColorizeMode | None = None,
    ) -> ColabJobSummary | None:
        with self._db.connect() as conn:
            row = conn.execute("SELECT * FROM processing_jobs WHERE id = ?", (job_id,)).fetchone()
        if row is None:
            return None
        if row["status"] in ACTIVE_STATUSES:
            raise ValueError("Cannot retry a job that is still active")

        source_path = Path(str(row["source_path"]))
        if not source_path.is_file():
            raise FileNotFoundError(f"Source file no longer exists: {source_path.name}")

        next_gpu = (gpu or str(row["gpu_requested"]) or self._config.colab.default_gpu).strip().upper()
        next_fallback = (
            bool(row["allow_t4_fallback"]) if allow_t4_fallback is None else bool(allow_t4_fallback)
        )
        if next_gpu == "T4":
            next_fallback = False
        prev_mode = str(row["colorize_mode"]) if "colorize_mode" in row.keys() else "style"
        next_mode: ColorizeMode = normalize_colorize_mode(colorize_mode or prev_mode)
        gpu_label = f"{next_gpu} (T4 fallback)" if next_fallback else next_gpu

        with self._db.connect() as conn:
            conn.execute(
                """
                UPDATE processing_jobs
                SET status = 'queued',
                    gpu_requested = ?,
                    allow_t4_fallback = ?,
                    colorize_mode = ?,
                    gpu_used = NULL,
                    progress_percent = 0.0,
                    stage_message = ?,
                    total_pages = 0,
                    processed_pages = 0,
                    skipped_color_pages = 0,
                    output_book_id = NULL,
                    output_title = NULL,
                    error_message = NULL,
                    log_tail = '',
                    started_at = NULL,
                    finished_at = NULL,
                    seen_at = NULL
                WHERE id = ?
                """,
                (
                    next_gpu,
                    1 if next_fallback else 0,
                    next_mode,
                    f"Retrying on Colab {gpu_label} GPU ({next_mode})...",
                    job_id,
                ),
            )
            updated = conn.execute("SELECT * FROM processing_jobs WHERE id = ?", (job_id,)).fetchone()

        assert updated is not None
        self._queue.put(job_id)
        return _row_to_job_summary(updated)

    def reencode_job(
        self,
        job_id: str,
        *,
        colorize_mode: ColorizeMode,
        gpu: str | None = None,
        allow_t4_fallback: bool | None = None,
    ) -> ColabJobSummary | None:
        with self._db.connect() as conn:
            row = conn.execute("SELECT * FROM processing_jobs WHERE id = ?", (job_id,)).fetchone()
        if row is None:
            return None

        source_path = Path(str(row["source_path"]))
        if not source_path.is_file():
            raise FileNotFoundError(f"Source file no longer exists: {source_path.name}")

        next_gpu = (gpu or str(row["gpu_requested"]) or self._config.colab.default_gpu).strip().upper()
        next_fallback = (
            bool(row["allow_t4_fallback"]) if allow_t4_fallback is None else bool(allow_t4_fallback)
        )
        return self.enqueue_job(
            source_path=source_path,
            source_title=str(row["source_title"]),
            book_id=row["book_id"],
            job_type=row["job_type"],
            gpu=next_gpu,
            allow_t4_fallback=next_fallback,
            colorize_mode=normalize_colorize_mode(colorize_mode),
        )

    def list_jobs(self, limit: int = 30) -> tuple[list[ColabJobSummary], int, int, int]:
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM processing_jobs ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
            queued_rows = conn.execute(
                "SELECT id FROM processing_jobs WHERE status = 'queued' ORDER BY created_at ASC"
            ).fetchall()
            queue_positions = {str(r["id"]): idx + 1 for idx, r in enumerate(queued_rows)}
            queued_count = len(queued_rows)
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
        return (
            [_row_to_job_summary(r, queue_position=queue_positions.get(str(r["id"]))) for r in rows],
            active_count,
            queued_count,
            unread_count,
        )

    def get_job(self, job_id: str) -> ColabJobSummary | None:
        with self._db.connect() as conn:
            row = conn.execute("SELECT * FROM processing_jobs WHERE id = ?", (job_id,)).fetchone()
            if row is None:
                return None
            q_pos = self._compute_queue_position(conn, job_id) if row["status"] == "queued" else None
        return _row_to_job_summary(row, queue_position=q_pos)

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
            if row["status"] == "queued" or (row["status"] in ACTIVE_STATUSES and ev is None):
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

    def cancel_all_jobs(self) -> int:
        """Cancel every queued or active job using the normal per-job cancellation path."""
        with self._db.connect() as conn:
            ids = [str(row["id"]) for row in conn.execute(
                "SELECT id FROM processing_jobs WHERE status IN "
                "('queued','provisioning','uploading','running','downloading')"
            ).fetchall()]
        for job_id in ids:
            self.cancel_job(job_id)
        return len(ids)

    def get_usage(self, *, force_refresh: bool = False):
        return self._runner.get_usage(force_refresh=force_refresh)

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

    def _has_queued_jobs(self, *, exclude_job_id: str | None = None) -> bool:
        with self._db.connect() as conn:
            if exclude_job_id:
                row = conn.execute(
                    "SELECT 1 FROM processing_jobs WHERE status = 'queued' AND id != ? LIMIT 1",
                    (exclude_job_id,),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT 1 FROM processing_jobs WHERE status = 'queued' LIMIT 1"
                ).fetchone()
        return row is not None

    def _worker_loop(self) -> None:
        active_session: ColabActiveSession | None = None
        try:
            while not self._stop_event.is_set():
                try:
                    if active_session is not None:
                        job_id = self._queue.get_nowait()
                    else:
                        job_id = self._queue.get(timeout=0.5)
                except queue.Empty:
                    if active_session is not None and not self._has_queued_jobs():
                        self._wait_transfers()
                        self._runner.close_session(active_session)
                        active_session = None
                    continue
                if job_id is None:
                    self._queue.task_done()
                    break
                try:
                    active_session = self._process_job(job_id, active_session)
                except Exception as exc:  # pragma: no cover - defensive guard
                    _LOG.exception("Unhandled error in Colab worker for job %s: %s", job_id, exc)
                    if active_session is not None:
                        self._wait_transfers()
                        self._runner.close_session(active_session)
                        active_session = None
                finally:
                    self._queue.task_done()
        finally:
            if active_session is not None:
                self._wait_transfers()
                self._runner.close_session(active_session)
                active_session = None

    def _process_job(
        self,
        job_id: str,
        session: ColabActiveSession | None = None,
    ) -> ColabActiveSession | None:
        with self._batch_lock, self._db.connect() as conn:
            row = conn.execute("SELECT * FROM processing_jobs WHERE id = ?", (job_id,)).fetchone()
        if row is None or row["status"] != "queued":
            return session

        cancel_event = threading.Event()
        with self._lock:
            self._cancel_events[job_id] = cancel_event

        log_lines: list[str] = []
        deferred_download = False
        download_scheduled = False

        def _append_log(line: str) -> None:
            append_console_line(log_lines, line)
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

            req_gpu = str(row["gpu_requested"])
            req_t4_fallback = bool(row["allow_t4_fallback"])
            allowed_gpus = parse_gpu_candidates(req_gpu, allow_t4_fallback=req_t4_fallback)

            if session is not None and (session.closed or session.gpu_used not in allowed_gpus):
                self._wait_transfers()
                self._runner.close_session(session, on_log=_append_log)
                session = None

            if session is None:
                self._update_job(
                    job_id,
                    status="provisioning",
                    started_at=utc_now_iso(),
                    progress_percent=2.0,
                    stage_message=f"Provisioning Colab {req_gpu} GPU...",
                )
                session = self._runner.open_session(
                    gpu=req_gpu,
                    allow_t4_fallback=req_t4_fallback,
                    on_status=_on_status,
                    on_log=_append_log,
                    cancel_event=cancel_event,
                )
            else:
                self._update_job(
                    job_id,
                    status="uploading",
                    started_at=utc_now_iso(),
                    gpu_used=session.gpu_used,
                    progress_percent=6.0,
                    stage_message=f"Reusing warm Colab {session.gpu_used} session...",
                )
                _append_log(
                    f"[colab] Reusing warm Colab {session.gpu_used} session '{session.session_name}'"
                )

            eff_mode = normalize_colorize_mode(
                str(row["colorize_mode"]) if "colorize_mode" in row.keys() else "style"
            )
            mode_tag = COLORIZE_MODE_LABELS[eff_mode]
            safe_stem = SAFE_STEM_RE.sub("_", source_path.stem).strip(" ._") or "comic"
            source_series = ""
            if row["book_id"]:
                with self._db.connect() as conn:
                    src_book = conn.execute(
                        "SELECT series_name FROM books WHERE id = ?",
                        (str(row["book_id"]),),
                    ).fetchone()
                    if src_book and src_book["series_name"]:
                        source_series = str(src_book["series_name"])
            upload_dir = self._config.upload_path
            out_dir = resolve_collection_upload_dir(
                upload_dir,
                filename=source_path.name,
                series_name=source_series,
                is_generated=True,
            )
            out_dir.mkdir(parents=True, exist_ok=True)
            out_path = out_dir / f"{safe_stem} [Colorized - {mode_tag}].cbz"
            if out_path.exists():
                out_path = out_dir / f"{safe_stem} [Colorized - {mode_tag}]-{uuid.uuid4().hex[:6]}.cbz"

            remote_key = job_id.replace("-", "")
            staged = self._prefetched.pop(job_id, None)
            if staged is not None:
                staged.result()
            deferred_download = self._has_queued_jobs(exclude_job_id=job_id)

            def _prefetch_next() -> None:
                if not deferred_download:
                    return
                with self._db.connect() as conn:
                    next_row = conn.execute(
                        "SELECT id, source_path, gpu_requested, allow_t4_fallback FROM processing_jobs "
                        "WHERE status = 'queued' ORDER BY created_at ASC LIMIT 1"
                    ).fetchone()
                if next_row is None:
                    return
                next_id = str(next_row["id"])
                if next_id in self._prefetched or session.gpu_used not in parse_gpu_candidates(
                    str(next_row["gpu_requested"]),
                    allow_t4_fallback=bool(next_row["allow_t4_fallback"]),
                ):
                    return
                self._prefetched[next_id] = self._transfers.submit(
                    self._runner.upload_input,
                    session,
                    Path(str(next_row["source_path"])),
                    remote_key=next_id.replace("-", ""),
                    on_log=_append_log,
                    cancel_event=self._stop_event,
                )

            result = self._runner.run_in_session(
                session,
                input_path=source_path,
                output_path=out_path,
                colorize_mode=eff_mode,
                on_status=_on_status,
                on_progress=_on_progress,
                on_log=_append_log,
                cancel_event=cancel_event,
                remote_key=remote_key if deferred_download or staged is not None else None,
                input_uploaded=staged is not None,
                defer_download=deferred_download,
                on_gpu_start=_prefetch_next,
            )

            def _finish_download() -> None:
                try:
                    assert result.remote_output is not None
                    self._runner.download_result(
                        session, result.remote_output, out_path,
                        on_status=_on_status, on_log=_append_log, cancel_event=cancel_event,
                    )
                    self._complete_job(job_id, result, out_path)
                except ColabCancelledError:
                    self._update_job(job_id, status="cancelled", stage_message="Cancelled by user",
                                     finished_at=utc_now_iso(), seen_at=utc_now_iso())
                except Exception as exc:
                    _LOG.warning("Colab download for job %s failed: %s", job_id, exc)
                    self._update_job(job_id, status="failed", stage_message="Colab download failed",
                                     error_message=str(exc)[:600], finished_at=utc_now_iso(), seen_at=None)
                finally:
                    with self._lock:
                        self._cancel_events.pop(job_id, None)

            if deferred_download:
                self._downloads.append(self._transfers.submit(_finish_download))
                download_scheduled = True
                return session

            if not out_path.is_file():
                raise RuntimeError("Colab finished without producing an output archive")

            # Close Colab VM immediately if no further jobs are waiting in the queue
            if not self._has_queued_jobs(exclude_job_id=job_id) or self._stop_event.is_set():
                self._wait_transfers()
                self._runner.close_session(session, on_log=_append_log)
                session = None
            self._complete_job(job_id, result, out_path)
            return session
        except ColabCancelledError:
            if session is not None:
                self._wait_transfers()
                self._runner.close_session(session, on_log=_append_log)
                session = None
            self._update_job(
                job_id,
                status="cancelled",
                stage_message="Cancelled by user",
                finished_at=utc_now_iso(),
                seen_at=utc_now_iso(),
            )
            return None
        except Exception as exc:
            _LOG.warning("Colab job %s failed: %s", job_id, exc)
            if session is not None:
                self._wait_transfers()
                self._runner.close_session(session, on_log=_append_log)
                session = None
            self._update_job(
                job_id,
                status="failed",
                stage_message="Colab processing failed",
                error_message=str(exc)[:600],
                finished_at=utc_now_iso(),
                seen_at=None,
            )
            return None
        finally:
            if not download_scheduled:
                with self._lock:
                    self._cancel_events.pop(job_id, None)

    def _complete_job(self, job_id: str, result: ColabRunResult, out_path: Path) -> None:
        """Index one downloaded edition and publish its terminal job state."""
        if not out_path.is_file():
            raise RuntimeError("Colab finished without producing an output archive")
        self._update_job(job_id, status="downloading", gpu_used=result.gpu_used,
                         progress_percent=97.0, stage_message="Indexing colorized comic into library...")
        output_book_id, _ = index_single_file(self._config, self._db, out_path, "uploaded")
        with self._db.connect() as conn:
            out_book = conn.execute("SELECT title FROM books WHERE id = ?", (output_book_id,)).fetchone()
        output_title = str(out_book["title"]) if out_book else out_path.stem
        done_msg = (
            f"Colorized on {result.gpu_used} "
            f"({max(0, result.total_pages - result.skipped_color_pages)} B&W colorized, "
            f"{result.skipped_color_pages} color kept)"
            if result.total_pages > 0 else f"Colorized on {result.gpu_used}"
        )
        self._update_job(
            job_id, status="completed", gpu_used=result.gpu_used, progress_percent=100.0,
            total_pages=result.total_pages, processed_pages=result.processed_pages,
            skipped_color_pages=result.skipped_color_pages, output_book_id=output_book_id,
            output_title=output_title, stage_message=done_msg,
            finished_at=utc_now_iso(), seen_at=None,
        )
