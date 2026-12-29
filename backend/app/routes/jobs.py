"""API routes for Colab GPU document processing jobs and notifications."""

from __future__ import annotations

import hashlib
import re
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile, status

from ..auth import require_auth
from ..config import detect_colab_binary
from ..extractors import resolve_collection_upload_dir
from ..scanner import index_single_file
from ..schemas import (
    ColabBookJobRequest,
    ColabBookBatchRequest,
    ColabDirectoryInfo,
    ColabDirectoryJobRequest,
    ColabDirectoryJobResponse,
    ColabJobSummary,
    ColabJobsListResponse,
    ColabJobType,
    ColabReencodeJobRequest,
    ColabRetryJobRequest,
    ColabUsageResponse,
    ColorizeMode,
    normalize_colorize_mode,
)

router = APIRouter(prefix="/api/jobs", tags=["jobs"], dependencies=[Depends(require_auth)])

SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._ -]+")
COLORIZABLE_COMIC_EXTS = {".cbz", ".cbr", ".cb7"}
COLORIZABLE_COMIC_FORMATS = {"cbz", "cbr", "cb7"}
_COLORIZED_NAME_RE = re.compile(r"\[Colorized(?:\s*-\s*(?:Fast|Balanced|Rich|Style))?\]", re.IGNORECASE)
_NATURAL_SORT_RE = re.compile(r"(\d+)")


def _natural_sort_key(text: str) -> list[int | str]:
    return [int(p) if p.isdigit() else p.lower() for p in _NATURAL_SORT_RE.split(text)]


def _ensure_colab_ready(request: Request) -> None:
    cfg = request.app.state.config
    if not cfg.colab.enabled:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Colab processing is disabled in config.yaml",
        )
    # Allow mocked runners in tests even if `colab` CLI is not installed
    if getattr(request.app.state, "colab_skip_binary_check", False):
        return
    if detect_colab_binary(cfg.colab.cli_binary) is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Colab CLI '{cfg.colab.cli_binary}' not found on host. Sign in with google-colab-cli first.",
        )


@router.get("", response_model=ColabJobsListResponse)
def list_jobs(
    request: Request,
    limit: int = Query(default=30, ge=1, le=100),
) -> ColabJobsListResponse:
    jobs, active_count, queued_count, unread_count = request.app.state.job_manager.list_jobs(limit=limit)
    return ColabJobsListResponse(
        jobs=jobs,
        active_count=active_count,
        queued_count=queued_count,
        unread_count=unread_count,
    )


@router.get("/colab/usage", response_model=ColabUsageResponse)
def get_colab_usage(
    request: Request,
    refresh: bool = Query(default=False),
) -> ColabUsageResponse:
    info = request.app.state.job_manager.get_usage(force_refresh=refresh)
    return ColabUsageResponse(
        available=info.available,
        balance_cu=info.balance_cu,
        usage_rate_per_hr=info.usage_rate_per_hr,
        active_assignments=info.active_assignments,
        raw_output=info.raw_output,
        fetched_at=info.fetched_at,
        error=info.error,
    )


@router.get("/colab/directories", response_model=list[ColabDirectoryInfo])
def list_colab_directories(request: Request) -> list[ColabDirectoryInfo]:
    cfg = request.app.state.config
    roots: list[tuple[Path, str]] = []
    for lib_dir in cfg.library_paths:
        if lib_dir.is_dir():
            roots.append((lib_dir.resolve(), f"Library · {lib_dir.name or str(lib_dir)}"))
    upload_dir = cfg.upload_path
    if upload_dir.is_dir():
        roots.append((upload_dir.resolve(), "Uploads"))

    counts: dict[Path, int] = {}
    labels: dict[Path, str] = {}
    for root, root_label in roots:
        labels.setdefault(root, root_label)
        counts.setdefault(root, 0)
        for p in root.rglob("*"):
            if not p.is_file():
                continue
            rel_parts = p.relative_to(root).parts
            if any(part.startswith(".") or part.lower() == "colorized" for part in rel_parts):
                continue
            if p.suffix.lower() not in COLORIZABLE_COMIC_EXTS:
                continue
            if _COLORIZED_NAME_RE.search(p.name):
                continue
            counts[root] = counts.get(root, 0) + 1
            parent = p.parent.resolve()
            if parent != root:
                counts[parent] = counts.get(parent, 0) + 1
                if parent not in labels:
                    rel_parent = parent.relative_to(root).as_posix()
                    labels[parent] = f"{root_label} / {rel_parent}"

    result = [
        ColabDirectoryInfo(path=str(path), label=labels[path], comic_count=count)
        for path, count in sorted(counts.items(), key=lambda item: (item[0].as_posix().lower()))
        if count > 0 or path in {r[0] for r in roots}
    ]
    return result


@router.post(
    "/colab/directory",
    response_model=ColabDirectoryJobResponse,
    status_code=status.HTTP_201_CREATED,
)
def process_directory_colab(
    payload: ColabDirectoryJobRequest,
    request: Request,
) -> ColabDirectoryJobResponse:
    _ensure_colab_ready(request)
    dir_path = Path(payload.directory).expanduser().resolve()
    if not dir_path.is_dir():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Directory not found: {payload.directory}",
        )

    eff_mode = normalize_colorize_mode(payload.colorize_mode)
    cfg = request.app.state.config
    db = request.app.state.db
    upload_root = cfg.upload_path.resolve()

    candidates: list[Path] = []
    iterator = dir_path.rglob("*") if payload.recursive else dir_path.iterdir()
    for p in iterator:
        if not p.is_file():
            continue
        rel_parts = p.relative_to(dir_path).parts
        if any(part.startswith(".") for part in rel_parts):
            continue
        if p.suffix.lower() not in COLORIZABLE_COMIC_EXTS:
            continue
        candidates.append(p.resolve())
    candidates.sort(key=lambda item: _natural_sort_key(str(item.relative_to(dir_path))))

    with db.connect() as conn:
        output_paths = {
            str(Path(str(r["file_path"])).resolve())
            for r in conn.execute(
                """
                SELECT b.file_path
                FROM processing_jobs pj
                JOIN books b ON b.id = pj.output_book_id
                WHERE pj.output_book_id IS NOT NULL
                """
            ).fetchall()
        }
        already_encoded_sources = {
            (str(r["book_id"] or ""), normalize_colorize_mode(str(r["colorize_mode"])))
            for r in conn.execute(
                """
                SELECT pj.book_id, pj.colorize_mode
                FROM processing_jobs pj
                LEFT JOIN books out_b ON out_b.id = pj.output_book_id
                WHERE (
                    pj.status IN ('queued','provisioning','uploading','running','downloading')
                    OR (pj.status = 'completed' AND out_b.id IS NOT NULL)
                )
                """
            ).fetchall()
        }

    pending_jobs: list[dict[str, object]] = []
    skipped_files: list[str] = []

    for file_path in candidates:
        rel_name = file_path.relative_to(dir_path).as_posix()
        if str(file_path) in output_paths or _COLORIZED_NAME_RE.search(file_path.name):
            skipped_files.append(f"{rel_name} (already colorized output)")
            continue

        is_in_uploads = file_path == upload_root or upload_root in file_path.parents
        source_type = "uploaded" if is_in_uploads else "scanned"
        book_id, _ = index_single_file(cfg, db, file_path, source_type)

        if payload.skip_already_encoded and (book_id, eff_mode) in already_encoded_sources:
            skipped_files.append(f"{rel_name} (already encoded as {eff_mode})")
            continue

        with db.connect() as conn:
            book_row = conn.execute("SELECT title FROM books WHERE id = ?", (book_id,)).fetchone()
        source_title = str(book_row["title"]) if book_row else file_path.stem

        pending_jobs.append(dict(
            source_path=file_path, source_title=source_title, book_id=book_id,
            job_type="comic_colorize", gpu=payload.gpu,
            allow_t4_fallback=payload.allow_t4_fallback, colorize_mode=eff_mode,
        ))
        already_encoded_sources.add((book_id, eff_mode))

    queued_jobs = request.app.state.job_manager.enqueue_batch_jobs(pending_jobs)
    return ColabDirectoryJobResponse(
        directory=str(dir_path),
        queued_count=len(queued_jobs),
        skipped_count=len(skipped_files),
        jobs=queued_jobs,
        skipped_files=skipped_files,
    )


@router.get("/{job_id}", response_model=ColabJobSummary)
def get_job(job_id: str, request: Request) -> ColabJobSummary:
    job = request.app.state.job_manager.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
    return job


@router.post("/colab/upload", response_model=ColabJobSummary, status_code=status.HTTP_201_CREATED)
async def upload_and_process_colab(
    request: Request,
    file: UploadFile = File(...),
    job_type: ColabJobType = Form(default="comic_colorize"),
    gpu: str | None = Form(default=None),
    allow_t4_fallback: bool | None = Form(default=None),
    colorize_mode: ColorizeMode = Form(default="style"),
    ignore_duplicates: bool = Form(default=True),
) -> ColabJobSummary:
    _ensure_colab_ready(request)
    if not file.filename:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Filename required")

    original_name = Path(file.filename).name
    ext = Path(original_name).suffix.lower()
    if ext not in COLORIZABLE_COMIC_EXTS:
        allowed = ", ".join(sorted(COLORIZABLE_COMIC_EXTS))
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported format '{ext}' for Colab colorization. Supported: {allowed}",
        )

    content = await file.read()
    content_hash = hashlib.sha256(content).hexdigest()
    if ignore_duplicates:
        with request.app.state.db.connect() as conn:
            existing = conn.execute(
                "SELECT id, title, file_path FROM books WHERE file_hash = ? LIMIT 1",
                (content_hash,),
            ).fetchone()
        if existing is not None and Path(str(existing["file_path"])).is_file():
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"File already uploaded as '{existing['title']}'. Use Re-encode in Comics & Manga instead.",
            )

    safe_stem = SAFE_FILENAME_RE.sub("_", Path(original_name).stem).strip(" ._") or "comic"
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
        book_row = conn.execute("SELECT title FROM books WHERE id = ?", (book_id,)).fetchone()
    source_title = str(book_row["title"]) if book_row else safe_stem

    return request.app.state.job_manager.enqueue_job(
        source_path=target_path,
        source_title=source_title,
        book_id=book_id,
        job_type=job_type,
        gpu=gpu,
        allow_t4_fallback=allow_t4_fallback,
        colorize_mode=colorize_mode,
    )


@router.post("/colab/books/batch", response_model=list[ColabJobSummary], status_code=status.HTTP_201_CREATED)
def process_book_batch_colab(payload: ColabBookBatchRequest, request: Request) -> list[ColabJobSummary]:
    """Queue selected comic volumes together for one pipelined Colab session."""
    _ensure_colab_ready(request)
    pending: list[dict[str, object]] = []
    with request.app.state.db.connect() as conn:
        for book_id in dict.fromkeys(payload.book_ids):
            row = conn.execute("SELECT * FROM books WHERE id = ?", (book_id,)).fetchone()
            if row is None:
                raise HTTPException(status_code=404, detail=f"Book not found: {book_id}")
            origin = conn.execute(
                "SELECT book_id FROM processing_jobs WHERE output_book_id = ? AND book_id IS NOT NULL "
                "ORDER BY COALESCE(finished_at, created_at) DESC LIMIT 1", (book_id,),
            ).fetchone()
            if origin is not None and origin["book_id"]:
                source = conn.execute("SELECT * FROM books WHERE id = ?", (str(origin["book_id"]),)).fetchone()
                if source is not None:
                    row = source
                    book_id = str(source["id"])
            fmt = str(row["format"]).lower()
            if fmt not in COLORIZABLE_COMIC_FORMATS:
                raise HTTPException(status_code=400, detail=f"Unsupported comic format: {fmt}")
            file_path = Path(str(row["file_path"]))
            if not file_path.is_file():
                raise HTTPException(status_code=404, detail=f"Backing comic archive missing: {book_id}")
            pending.append(dict(
                source_path=file_path, source_title=str(row["title"]), book_id=book_id,
                job_type=payload.job_type, gpu=payload.gpu,
                allow_t4_fallback=payload.allow_t4_fallback,
                colorize_mode=payload.colorize_mode,
            ))
    return request.app.state.job_manager.enqueue_batch_jobs(pending)


@router.post(
    "/colab/books/{book_id}",
    response_model=ColabJobSummary,
    status_code=status.HTTP_201_CREATED,
)
def process_existing_book_colab(
    book_id: str,
    request: Request,
    payload: ColabBookJobRequest | None = None,
) -> ColabJobSummary:
    _ensure_colab_ready(request)
    with request.app.state.db.connect() as conn:
        row = conn.execute("SELECT * FROM books WHERE id = ?", (book_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Book not found")

        # If this book is an already-colorized output, re-encode from the original B&W source when available
        origin_job = conn.execute(
            """
            SELECT book_id FROM processing_jobs
            WHERE output_book_id = ? AND book_id IS NOT NULL
            ORDER BY COALESCE(finished_at, created_at) DESC
            LIMIT 1
            """,
            (book_id,),
        ).fetchone()
        if origin_job is not None and origin_job["book_id"]:
            src_row = conn.execute(
                "SELECT * FROM books WHERE id = ?", (str(origin_job["book_id"]),)
            ).fetchone()
            if src_row is not None and Path(str(src_row["file_path"])).is_file():
                row = src_row
                book_id = str(src_row["id"])

    fmt = str(row["format"]).lower()
    if fmt not in COLORIZABLE_COMIC_FORMATS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Format '{fmt}' is not supported for Colab comic colorization (requires cbz, cbr, or cb7)",
        )

    file_path = Path(str(row["file_path"]))
    if not file_path.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Backing comic archive no longer exists on disk",
        )

    req = payload or ColabBookJobRequest()
    return request.app.state.job_manager.enqueue_job(
        source_path=file_path,
        source_title=str(row["title"]),
        book_id=book_id,
        job_type=req.job_type,
        gpu=req.gpu,
        allow_t4_fallback=req.allow_t4_fallback,
        colorize_mode=req.colorize_mode,
    )


@router.post("/{job_id}/reencode", response_model=ColabJobSummary, status_code=status.HTTP_201_CREATED)
def reencode_job(
    job_id: str,
    payload: ColabReencodeJobRequest,
    request: Request,
) -> ColabJobSummary:
    _ensure_colab_ready(request)
    try:
        job = request.app.state.job_manager.reencode_job(
            job_id,
            colorize_mode=payload.colorize_mode,
            gpu=payload.gpu,
            allow_t4_fallback=payload.allow_t4_fallback,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
    return job


@router.post("/{job_id}/retry", response_model=ColabJobSummary)
def retry_job(
    job_id: str,
    request: Request,
    payload: ColabRetryJobRequest | None = None,
) -> ColabJobSummary:
    _ensure_colab_ready(request)
    req = payload or ColabRetryJobRequest()
    try:
        job = request.app.state.job_manager.retry_job(
            job_id,
            gpu=req.gpu,
            allow_t4_fallback=req.allow_t4_fallback,
            colorize_mode=req.colorize_mode,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
    return job


@router.post("/cancel-all")
def cancel_all_jobs(request: Request) -> dict[str, int]:
    """Cancel all queued and active Colab jobs."""
    return {"cancelled_count": request.app.state.job_manager.cancel_all_jobs()}


@router.post("/{job_id}/cancel", response_model=ColabJobSummary)
def cancel_job(job_id: str, request: Request) -> ColabJobSummary:
    job = request.app.state.job_manager.cancel_job(job_id)
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
    return job


@router.post("/mark-seen")
def mark_jobs_seen(request: Request) -> dict[str, int]:
    updated = request.app.state.job_manager.mark_all_seen()
    return {"marked_seen": updated}
