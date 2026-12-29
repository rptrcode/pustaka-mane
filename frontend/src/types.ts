export type UiLanguage = "kn" | "en";
export type ReaderTheme = "light" | "sepia" | "dark" | "oled";
export type ThemeStyle = "aurora" | "editorial" | "retro" | "midnight" | "vivid" | "minimal";
export type FontFamily = "serif" | "sans" | "mono";
export type LibraryViewMode = "grid" | "list";
export type CompletionSound = "off" | "soft" | "bright" | "chime" | "double";
export type ReadingMode = "paginated" | "scrolled";
export type ComicLayout = "single" | "double" | "webtoon";
export type ComicDirection = "ltr" | "rtl";
export type ComicFit = "fit-height" | "fit-width" | "original";
export type ReadingStatus = "unread" | "reading" | "finished";
export type ColabJobType = "comic_colorize";
export type ColorizeMode = "fast" | "balanced" | "rich" | "style";
export type ColabGpuMode = "l4_only" | "l4_t4" | "t4_only";
export type ColabJobStatus =
  | "queued"
  | "provisioning"
  | "uploading"
  | "running"
  | "downloading"
  | "completed"
  | "failed"
  | "cancelled";

export interface AppSettings {
  ui_language: UiLanguage;
  theme: ReaderTheme;
  theme_style: ThemeStyle;
  font_family: FontFamily;
  font_size_px: number;
  line_height: number;
  max_width_px: number;
  reading_mode: ReadingMode;
  comic_layout: ComicLayout;
  comic_direction: ComicDirection;
  comic_fit: ComicFit;
  library_view: LibraryViewMode;
  completion_sound: CompletionSound;
}

export interface Capabilities {
  markdown: boolean;
  txt: boolean;
  mermaid: boolean;
  epub: boolean;
  mobi: boolean;
  azw3: boolean;
  fb2: boolean;
  pdf: boolean;
  cbz: boolean;
  cb7: boolean;
  cbr_available: boolean;
  cbr_tool: string | null;
  colab_enabled: boolean;
  colab_available: boolean;
  colab_default_gpu: string;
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

export interface EncodedStyleVariant {
  mode: ColorizeMode;
  book_id: string;
  title: string;
}

export interface BookSummary {
  id: string;
  title: string;
  filename: string;
  author: string;
  description: string;
  format: string;
  source_type: "scanned" | "uploaded";
  file_size: number;
  word_count: number;
  estimated_read_minutes: number;
  page_count: number;
  language: string;
  series_name: string;
  series_index: number | null;
  has_cover: boolean;
  cover_url: string | null;
  colorize_mode: ColorizeMode | null;
  conversion_completed_at: string | null;
  source_book_id: string | null;
  encoded_styles: EncodedStyleVariant[];
  status: ReadingStatus;
  progress_percent: number;
  locator_type: string;
  locator_value: string;
  added_at: string;
  updated_at: string;
  last_opened_at: string | null;
}

export interface UploadCheckItem {
  filename: string;
  file_size: number;
  sha256?: string | null;
}

export interface UploadCheckMatch {
  filename: string;
  exists: boolean;
  book_id: string | null;
  title: string | null;
}

export interface UploadCheckResponse {
  results: UploadCheckMatch[];
}

export interface ColabDirectoryInfo {
  path: string;
  label: string;
  comic_count: number;
}

export interface ColabDirectoryJobResponse {
  directory: string;
  queued_count: number;
  skipped_count: number;
  jobs: ColabJobSummary[];
  skipped_files: string[];
}

export interface ComicPageInfo {
  index: number;
  name: string;
  url: string;
}

export interface ComicPagesResponse {
  book_id: string;
  page_count: number;
  pages: ComicPageInfo[];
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

export interface ColabJobSummary {
  id: string;
  book_id: string | null;
  source_title: string;
  source_filename: string;
  job_type: ColabJobType;
  colorize_mode: ColorizeMode;
  status: ColabJobStatus;
  gpu_requested: string;
  allow_t4_fallback: boolean;
  gpu_used: string | null;
  queue_position: number | null;
  progress_percent: number;
  stage_message: string;
  total_pages: number;
  processed_pages: number;
  skipped_color_pages: number;
  output_book_id: string | null;
  output_title: string | null;
  error_message: string | null;
  log_tail: string;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  seen_at: string | null;
}

export interface ColabJobsListResponse {
  jobs: ColabJobSummary[];
  active_count: number;
  queued_count: number;
  unread_count: number;
}

export interface UploadQueueStatus {
  active: boolean;
  total: number;
  done: number;
  skipped: number;
  currentName: string;
}

export interface ColabUsageResponse {
  available: boolean;
  balance_cu: number | null;
  usage_rate_per_hr: number | null;
  active_assignments: number | null;
  raw_output: string;
  fetched_at: string;
  error: string | null;
}

export type TrackedBookFormat = "physical" | "ebook" | "audiobook";
export type TrackedBookStatus =
  | "wishlist"
  | "to_read"
  | "reading"
  | "finished"
  | "paused"
  | "dnf";
export type BookNoteType = "quote" | "note" | "summary";

export interface BookNote {
  id: string;
  book_id: string;
  note_type: BookNoteType;
  page_number: number | null;
  chapter: string;
  content: string;
  created_at: string;
}

export interface TrackedBook {
  id: string;
  title: string;
  author: string;
  isbn: string;
  format: TrackedBookFormat;
  language: string;
  status: TrackedBookStatus;
  total_pages: number | null;
  current_page: number;
  progress_percent: number;
  rating: number | null;
  started_on: string | null;
  finished_on: string | null;
  lent_to: string;
  lent_on: string | null;
  shelf_location: string;
  tags: string[];
  review: string;
  notes: BookNote[];
  created_at: string;
  updated_at: string;
}

export interface TrackedBooksSummary {
  total: number;
  reading_now: number;
  finished_this_year: number;
  pages_read: number;
  lent_out: number;
  by_status: Record<string, number>;
}

export interface TrackedBookPayload {
  title?: string;
  author?: string;
  isbn?: string;
  format?: TrackedBookFormat;
  language?: string;
  status?: TrackedBookStatus;
  total_pages?: number | null;
  current_page?: number;
  rating?: number | null;
  started_on?: string | null;
  finished_on?: string | null;
  lent_to?: string;
  lent_on?: string | null;
  shelf_location?: string;
  tags?: string[];
  review?: string;
}
