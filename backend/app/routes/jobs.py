"""API routes for Colab GPU document processing jobs and notifications."""

from __future__ import annotations

import re
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile, status

from ..auth import require_auth
from ..config import detect_colab_binary
from ..scanner import index_single_file
from ..schemas import (
    ColabBookJobRequest,
    ColabJobSummary,
    ColabJobsListResponse,
    ColabJobType,
    ColabRetryJobRequest,
    ColabUsageResponse,
    ColorizeMode,
)

router = APIRouter(prefix="/api/jobs", tags=["jobs"], dependencies=[Depends(require_auth)])

SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._ -]+")
COLORIZABLE_COMIC_EXTS = {".cbz", ".cbr", ".cb7"}
COLORIZABLE_COMIC_FORMATS = {"cbz", "cbr", "cb7"}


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
    jobs, active_count, unread_count = request.app.state.job_manager.list_jobs(limit=limit)
    return ColabJobsListResponse(
        jobs=jobs,
        active_count=active_count,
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

    safe_stem = SAFE_FILENAME_RE.sub("_", Path(original_name).stem).strip(" ._") or "comic"
    upload_dir = request.app.state.config.upload_path
    upload_dir.mkdir(parents=True, exist_ok=True)

    target_path = upload_dir / f"{safe_stem}{ext}"
    if target_path.exists():
        target_path = upload_dir / f"{safe_stem}-{uuid.uuid4().hex[:6]}{ext}"

    content = await file.read()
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
