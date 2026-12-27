from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

ReaderTheme = Literal["light", "sepia", "dark", "oled"]
FontFamily = Literal["serif", "sans", "mono"]
LibraryView = Literal["grid", "list"]
ReadingMode = Literal["paginated", "scrolled"]
ComicLayout = Literal["single", "double", "webtoon"]
ComicDirection = Literal["ltr", "rtl"]
ComicFit = Literal["fit-height", "fit-width", "original"]
ReadingStatus = Literal["unread", "reading", "finished"]
ColabJobType = Literal["comic_colorize"]
ColabJobStatus = Literal[
    "queued",
    "provisioning",
    "uploading",
    "running",
    "downloading",
    "completed",
    "failed",
    "cancelled",
]


class AppSettings(BaseModel):
    theme: ReaderTheme = "sepia"
    font_family: FontFamily = "serif"
    font_size_px: int = Field(default=18, ge=12, le=32)
    line_height: float = Field(default=1.7, ge=1.2, le=2.4)
    max_width_px: int = Field(default=740, ge=520, le=1200)
    reading_mode: ReadingMode = "paginated"
    comic_layout: ComicLayout = "single"
    comic_direction: ComicDirection = "ltr"
    comic_fit: ComicFit = "fit-height"
    library_view: LibraryView = "grid"


class Capabilities(BaseModel):
    markdown: bool = True
    txt: bool = True
    mermaid: bool = True
    epub: bool = True
    mobi: bool = True
    azw3: bool = True
    fb2: bool = True
    pdf: bool = True
    cbz: bool = True
    cb7: bool = True
    cbr_available: bool = False
    cbr_tool: str | None = None
    colab_enabled: bool = False
    colab_available: bool = False
    colab_default_gpu: str = "L4"


class HealthResponse(BaseModel):
    status: Literal["ok"] = "ok"
    app: str = "Pustaka Mane"
    version: str = "0.1.0"
    auth_enabled: bool = False
    capabilities: Capabilities


class AuthStatusResponse(BaseModel):
    auth_enabled: bool
    authenticated: bool


class LoginRequest(BaseModel):
    password: str = Field(min_length=1)


class ReadingProgressUpdate(BaseModel):
    locator_type: Literal["scroll", "cfi", "page"] = "scroll"
    locator_value: str = "0"
    progress_percent: float = Field(default=0.0, ge=0.0, le=100.0)
    status: ReadingStatus | None = None


class ReadingProgressResponse(BaseModel):
    book_id: str
    locator_type: str
    locator_value: str
    progress_percent: float
    status: ReadingStatus
    updated_at: str


class BookSummary(BaseModel):
    id: str
    title: str
    author: str
    description: str
    format: str
    source_type: Literal["scanned", "uploaded"]
    file_size: int
    word_count: int
    estimated_read_minutes: int
    page_count: int = 0
    language: str = ""
    series_name: str = ""
    series_index: float | None = None
    has_cover: bool = False
    cover_url: str | None = None
    status: ReadingStatus
    progress_percent: float
    locator_type: str
    locator_value: str
    added_at: str
    updated_at: str
    last_opened_at: str | None = None


class ComicPageInfo(BaseModel):
    index: int
    name: str
    url: str


class ComicPagesResponse(BaseModel):
    book_id: str
    page_count: int
    pages: list[ComicPageInfo]


class ScanResult(BaseModel):
    scanned_dirs: int
    added: int
    updated: int
    removed: int
    total_books: int


class ColabBookJobRequest(BaseModel):
    job_type: ColabJobType = "comic_colorize"
    gpu: str | None = None
    allow_t4_fallback: bool | None = None


class ColabRetryJobRequest(BaseModel):
    gpu: str | None = None
    allow_t4_fallback: bool | None = None


class ColabJobSummary(BaseModel):
    id: str
    book_id: str | None = None
    source_title: str
    source_filename: str
    job_type: ColabJobType
    status: ColabJobStatus
    gpu_requested: str
    allow_t4_fallback: bool = False
    gpu_used: str | None = None
    progress_percent: float = 0.0
    stage_message: str = ""
    total_pages: int = 0
    processed_pages: int = 0
    skipped_color_pages: int = 0
    output_book_id: str | None = None
    output_title: str | None = None
    error_message: str | None = None
    log_tail: str = ""
    created_at: str
    started_at: str | None = None
    finished_at: str | None = None
    seen_at: str | None = None


class ColabJobsListResponse(BaseModel):
    jobs: list[ColabJobSummary]
    active_count: int
    unread_count: int
