export type ReaderTheme = "light" | "sepia" | "dark" | "oled";
export type FontFamily = "serif" | "sans" | "mono";
export type LibraryViewMode = "grid" | "list";
export type ReadingMode = "paginated" | "scrolled";
export type ReadingStatus = "unread" | "reading" | "finished";

export interface AppSettings {
  theme: ReaderTheme;
  font_family: FontFamily;
  font_size_px: number;
  line_height: number;
  max_width_px: number;
  reading_mode: ReadingMode;
  library_view: LibraryViewMode;
}

export interface Capabilities {
  markdown: boolean;
  txt: boolean;
  mermaid: boolean;
  epub: boolean;
  mobi: boolean;
  azw3: boolean;
  fb2: boolean;
  cbr_available: boolean;
  cbr_tool: string | null;
}

export interface HealthResponse {
  status: "ok";
  app: string;
  version: string;
  auth_enabled: boolean;
  capabilities: Capabilities;
}

export interface AuthStatusResponse {
  auth_enabled: boolean;
  authenticated: boolean;
}

export interface BookSummary {
  id: string;
  title: string;
  author: string;
  description: string;
  format: string;
  source_type: "scanned" | "uploaded";
  file_size: number;
  word_count: number;
  estimated_read_minutes: number;
  language: string;
  series_name: string;
  series_index: number | null;
  has_cover: boolean;
  cover_url: string | null;
  status: ReadingStatus;
  progress_percent: number;
  locator_type: string;
  locator_value: string;
  added_at: string;
  updated_at: string;
  last_opened_at: string | null;
}

export interface ReadingProgressUpdate {
  locator_type: "scroll" | "cfi" | "page";
  locator_value: string;
  progress_percent: number;
  status?: ReadingStatus;
}

export interface ReadingProgressResponse {
  book_id: string;
  locator_type: string;
  locator_value: string;
  progress_percent: number;
  status: ReadingStatus;
  updated_at: string;
}

export interface ScanResult {
  scanned_dirs: number;
  added: number;
  updated: number;
  removed: number;
  total_books: number;
}
