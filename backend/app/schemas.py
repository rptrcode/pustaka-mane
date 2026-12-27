from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

ReaderTheme = Literal["light", "sepia", "dark", "oled"]
FontFamily = Literal["serif", "sans", "mono"]
LibraryView = Literal["grid", "list"]
ReadingStatus = Literal["unread", "reading", "finished"]


class AppSettings(BaseModel):
    theme: ReaderTheme = "sepia"
    font_family: FontFamily = "serif"
    font_size_px: int = Field(default=18, ge=12, le=32)
    line_height: float = Field(default=1.7, ge=1.2, le=2.4)
    max_width_px: int = Field(default=740, ge=520, le=1200)
    library_view: LibraryView = "grid"


class Capabilities(BaseModel):
    markdown: bool = True
    txt: bool = True
    cbr_available: bool = False
    cbr_tool: str | None = None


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
    status: ReadingStatus
    progress_percent: float
    locator_type: str
    locator_value: str
    added_at: str
    updated_at: str
    last_opened_at: str | None = None


class ScanResult(BaseModel):
    scanned_dirs: int
    added: int
    updated: int
    removed: int
    total_books: int
