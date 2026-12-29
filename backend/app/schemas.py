from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field, field_validator

ReaderTheme = Literal["light", "sepia", "dark", "oled"]
ThemeStyle = Literal["aurora", "editorial", "retro", "midnight", "vivid", "minimal"]
UiLanguage = Literal["kn", "en"]
FontFamily = Literal["serif", "sans", "mono"]
LibraryView = Literal["grid", "list"]
CompletionSound = Literal["off", "soft", "bright", "chime", "double"]
ReadingMode = Literal["paginated", "scrolled"]
ComicLayout = Literal["single", "double", "webtoon"]
ComicDirection = Literal["ltr", "rtl"]
ComicFit = Literal["fit-height", "fit-width", "original"]
ReadingStatus = Literal["unread", "reading", "finished"]
ColabJobType = Literal["comic_colorize"]
ColorizeMode = Literal["fast", "balanced", "rich", "style"]
COLORIZE_MODES: tuple[ColorizeMode, ...] = ("fast", "balanced", "rich", "style")
COLORIZE_MODE_LABELS: dict[ColorizeMode, str] = {
    "fast": "Fast",
    "balanced": "Balanced",
    "rich": "Rich",
    "style": "Style",
}


def normalize_colorize_mode(raw: str | None, default: ColorizeMode = "style") -> ColorizeMode:
    if raw in COLORIZE_MODES:
        return raw  # type: ignore[return-value]
    return default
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
    ui_language: UiLanguage = "kn"
    theme: ReaderTheme = "sepia"
    theme_style: ThemeStyle = "aurora"
    font_family: FontFamily = "serif"
    font_size_px: int = Field(default=18, ge=12, le=32)
    line_height: float = Field(default=1.7, ge=1.2, le=2.4)
    max_width_px: int = Field(default=740, ge=520, le=1200)
    reading_mode: ReadingMode = "paginated"
    comic_layout: ComicLayout = "single"
    comic_direction: ComicDirection = "ltr"
    comic_fit: ComicFit = "fit-height"
    library_view: LibraryView = "grid"
    completion_sound: CompletionSound = "chime"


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
    colab_default_gpu: str = "T4"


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


class EncodedStyleVariant(BaseModel):
    mode: ColorizeMode
    book_id: str
    title: str


class BookSummary(BaseModel):
    id: str
    title: str
    filename: str = ""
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
    colorize_mode: ColorizeMode | None = None
    conversion_completed_at: str | None = None
    source_book_id: str | None = None
    encoded_styles: list[EncodedStyleVariant] = Field(default_factory=list)
    status: ReadingStatus
    progress_percent: float
    locator_type: str
    locator_value: str
    added_at: str
    updated_at: str
    last_opened_at: str | None = None


class BookMetadataUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=240)
    series_name: str | None = Field(default=None, max_length=240)
    series_index: float | None = None


class UploadCheckItem(BaseModel):
    filename: str
    file_size: int = Field(ge=0)
    sha256: str | None = None


class UploadCheckRequest(BaseModel):
    files: list[UploadCheckItem] = Field(default_factory=list)


class UploadCheckMatch(BaseModel):
    filename: str
    exists: bool
    book_id: str | None = None
    title: str | None = None


class UploadCheckResponse(BaseModel):
    results: list[UploadCheckMatch] = Field(default_factory=list)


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
    colorize_mode: ColorizeMode = "style"


class ColabBookBatchRequest(ColabBookJobRequest):
    book_ids: list[str] = Field(..., min_length=1)


class ColabRetryJobRequest(BaseModel):
    gpu: str | None = None
    allow_t4_fallback: bool | None = None
    colorize_mode: ColorizeMode | None = None


class ColabReencodeJobRequest(BaseModel):
    colorize_mode: ColorizeMode
    gpu: str | None = None
    allow_t4_fallback: bool | None = None


class ColabDirectoryInfo(BaseModel):
    path: str
    label: str
    comic_count: int


class ColabDirectoryJobRequest(BaseModel):
    directory: str = Field(..., min_length=1)
    recursive: bool = True
    colorize_mode: ColorizeMode = "style"
    gpu: str | None = None
    allow_t4_fallback: bool | None = None
    skip_already_encoded: bool = True


class ColabDirectoryJobResponse(BaseModel):
    directory: str
    queued_count: int
    skipped_count: int
    jobs: list[ColabJobSummary] = Field(default_factory=list)
    skipped_files: list[str] = Field(default_factory=list)


class ColabJobSummary(BaseModel):
    id: str
    book_id: str | None = None
    source_title: str
    source_filename: str
    job_type: ColabJobType
    colorize_mode: ColorizeMode = "style"
    status: ColabJobStatus
    gpu_requested: str
    allow_t4_fallback: bool = False
    gpu_used: str | None = None
    queue_position: int | None = None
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
    queued_count: int = 0
    unread_count: int


class ColabUsageResponse(BaseModel):
    available: bool = False
    balance_cu: float | None = None
    usage_rate_per_hr: float | None = None
    active_assignments: int | None = None
    raw_output: str = ""
    fetched_at: str
    error: str | None = None


TrackedBookFormat = Literal["physical", "ebook", "audiobook"]
TrackedBookStatus = Literal["wishlist", "to_read", "reading", "finished", "paused", "dnf"]
BookNoteType = Literal["quote", "note", "summary"]


def _validate_iso_date(value: str | None, field_name: str) -> str | None:
    if value is None or value == "":
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    parts = cleaned.split("-")
    if len(parts) != 3 or not all(p.isdigit() for p in parts):
        raise ValueError(f"{field_name} must be in YYYY-MM-DD format")
    year, month, day = int(parts[0]), int(parts[1]), int(parts[2])
    date(year, month, day)
    return f"{year:04d}-{month:02d}-{day:02d}"


class BookNoteCreate(BaseModel):
    note_type: BookNoteType = "quote"
    page_number: int | None = Field(default=None, ge=0, le=50000)
    chapter: str = Field(default="", max_length=160)
    content: str = Field(..., min_length=1, max_length=10000)

    @field_validator("content")
    @classmethod
    def check_content(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Note content cannot be empty")
        return cleaned


class BookNoteOut(BaseModel):
    id: str
    book_id: str
    note_type: BookNoteType
    page_number: int | None = None
    chapter: str
    content: str
    created_at: str


class TrackedBookCreate(BaseModel):
    title: str = Field(..., min_length=1, max_length=240)
    author: str = Field(default="", max_length=240)
    isbn: str = Field(default="", max_length=40)
    format: TrackedBookFormat = "physical"
    language: str = Field(default="English", max_length=60)
    status: TrackedBookStatus = "to_read"
    total_pages: int | None = Field(default=None, ge=1, le=50000)
    current_page: int = Field(default=0, ge=0, le=50000)
    rating: int | None = Field(default=None, ge=1, le=5)
    started_on: str | None = None
    finished_on: str | None = None
    lent_to: str = Field(default="", max_length=160)
    lent_on: str | None = None
    shelf_location: str = Field(default="", max_length=160)
    tags: list[str] = Field(default_factory=list)
    review: str = Field(default="", max_length=20000)

    @field_validator("title")
    @classmethod
    def check_title(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Book title cannot be empty")
        return cleaned

    @field_validator("started_on")
    @classmethod
    def check_started_on(cls, v: str | None) -> str | None:
        return _validate_iso_date(v, "started_on")

    @field_validator("finished_on")
    @classmethod
    def check_finished_on(cls, v: str | None) -> str | None:
        return _validate_iso_date(v, "finished_on")

    @field_validator("lent_on")
    @classmethod
    def check_lent_on(cls, v: str | None) -> str | None:
        return _validate_iso_date(v, "lent_on")


class TrackedBookUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=240)
    author: str | None = Field(default=None, max_length=240)
    isbn: str | None = Field(default=None, max_length=40)
    format: TrackedBookFormat | None = None
    language: str | None = Field(default=None, max_length=60)
    status: TrackedBookStatus | None = None
    total_pages: int | None = Field(default=None, ge=1, le=50000)
    current_page: int | None = Field(default=None, ge=0, le=50000)
    rating: int | None = Field(default=None, ge=1, le=5)
    started_on: str | None = None
    finished_on: str | None = None
    lent_to: str | None = Field(default=None, max_length=160)
    lent_on: str | None = None
    shelf_location: str | None = Field(default=None, max_length=160)
    tags: list[str] | None = None
    review: str | None = Field(default=None, max_length=20000)

    @field_validator("title")
    @classmethod
    def check_title(cls, v: str | None) -> str | None:
        if v is None:
            return None
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Book title cannot be empty")
        return cleaned

    @field_validator("started_on")
    @classmethod
    def check_started_on(cls, v: str | None) -> str | None:
        return _validate_iso_date(v, "started_on")

    @field_validator("finished_on")
    @classmethod
    def check_finished_on(cls, v: str | None) -> str | None:
        return _validate_iso_date(v, "finished_on")

    @field_validator("lent_on")
    @classmethod
    def check_lent_on(cls, v: str | None) -> str | None:
        return _validate_iso_date(v, "lent_on")


class TrackedBookOut(BaseModel):
    id: str
    title: str
    author: str
    isbn: str
    format: TrackedBookFormat
    language: str
    status: TrackedBookStatus
    total_pages: int | None = None
    current_page: int
    progress_percent: int
    rating: int | None = None
    started_on: str | None = None
    finished_on: str | None = None
    lent_to: str
    lent_on: str | None = None
    shelf_location: str
    tags: list[str] = Field(default_factory=list)
    review: str
    notes: list[BookNoteOut] = Field(default_factory=list)
    created_at: str
    updated_at: str


class TrackedBooksSummary(BaseModel):
    total: int
    reading_now: int
    finished_this_year: int
    pages_read: int
    lent_out: int
    by_status: dict[str, int] = Field(default_factory=dict)
