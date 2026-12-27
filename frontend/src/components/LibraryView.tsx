import { useRef, useState, type DragEvent } from "react";
import { t } from "../i18n";
import type { AppSettings, BookSummary, ReadingStatus } from "../types";

interface LibraryViewProps {
  books: BookSummary[];
  settings: AppSettings;
  loading: boolean;
  notice: string | null;
  error: string | null;
  searchQuery: string;
  statusFilter: ReadingStatus | "";
  formatFilter: string;
  onSearchChange: (q: string) => void;
  onStatusFilterChange: (status: ReadingStatus | "") => void;
  onFormatFilterChange: (fmt: string) => void;
  onToggleView: () => void;
  onOpenBook: (book: BookSummary) => void;
  onUploadFiles: (files: FileList | File[]) => Promise<void>;
  onUploadForColab: (files: FileList | File[]) => Promise<void>;
  onColorizeBook: (book: BookSummary) => Promise<void>;
  colabAvailable: boolean;
  colabDefaultGpu: string;
  onScan: () => Promise<void>;
  onDeleteBook: (book: BookSummary) => Promise<void>;
}

const COMIC_FORMATS = new Set(["cbz", "cbr", "cb7"]);

function formatFileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(0)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export function LibraryView({
  books,
  settings,
  loading,
  notice,
  error,
  searchQuery,
  statusFilter,
  formatFilter,
  onSearchChange,
  onStatusFilterChange,
  onFormatFilterChange,
  onToggleView,
  onOpenBook,
  onUploadFiles,
  onUploadForColab,
  onColorizeBook,
  colabAvailable,
  colabDefaultGpu,
  onScan,
  onDeleteBook,
}: LibraryViewProps) {
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const colabInputRef = useRef<HTMLInputElement | null>(null);
  const [dragging, setDragging] = useState(false);
  const [busy, setBusy] = useState(false);
  const lang = settings.ui_language ?? "kn";

  const statusOptions: { value: ReadingStatus | ""; label: string }[] = [
    { value: "", label: t(lang, "statusAll") },
    { value: "unread", label: t(lang, "statusUnread") },
    { value: "reading", label: t(lang, "statusReading") },
    { value: "finished", label: t(lang, "statusFinished") },
  ];

  const formatOptions: { value: string; label: string }[] = [
    { value: "", label: t(lang, "allFormats") },
    { value: "epub", label: "EPUB" },
    { value: "kindle", label: "MOBI / AZW3" },
    { value: "fb2", label: "FB2" },
    { value: "pdf", label: "PDF" },
    { value: "comic", label: "Comics (CBR/CBZ/CB7)" },
    { value: "md", label: "Markdown" },
    { value: "mermaid", label: "Mermaid" },
    { value: "txt", label: "TXT" },
  ];

  async function handleFiles(files: FileList | File[]) {
    if (!files.length) return;
    setBusy(true);
    try {
      await onUploadFiles(files);
    } finally {
      setBusy(false);
    }
  }

  async function handleColabFiles(files: FileList | File[]) {
    if (!files.length) return;
    setBusy(true);
    try {
      await onUploadForColab(files);
    } finally {
      setBusy(false);
    }
  }

  async function handleScan() {
    setBusy(true);
    try {
      await onScan();
    } finally {
      setBusy(false);
    }
  }

  function handleDrop(e: DragEvent<HTMLDivElement>) {
    e.preventDefault();
    setDragging(false);
    if (e.dataTransfer.files?.length) {
      void handleFiles(e.dataTransfer.files);
    }
  }

  return (
    <main className="main-container">
      {notice && <div className="banner">{notice}</div>}
      {error && <div className="banner error">{error}</div>}

      <div className="toolbar library-toolbar">
        <input
          type="search"
          className="search-input"
          placeholder={t(lang, "searchLibraryPlaceholder")}
          value={searchQuery}
          onChange={(e) => onSearchChange(e.target.value)}
        />

        <select
          className="btn library-format-select"
          value={formatFilter}
          onChange={(e) => onFormatFilterChange(e.target.value)}
          aria-label="Filter by format"
        >
          {formatOptions.map((opt) => (
            <option key={opt.value || "all"} value={opt.value}>
              {opt.label}
            </option>
          ))}
        </select>

        <div className="filter-scroll-row">
          {statusOptions.map((opt) => (
            <button
              key={opt.value || "all"}
              type="button"
              className={`btn ${statusFilter === opt.value ? "btn-active" : ""}`}
              onClick={() => onStatusFilterChange(opt.value)}
            >
              {opt.label}
            </button>
          ))}
        </div>

        <div className="toolbar-actions">
          <button type="button" className="btn" onClick={onToggleView}>
            {settings.library_view === "grid" ? t(lang, "listView") : t(lang, "gridView")}
          </button>

          <button type="button" className="btn" onClick={handleScan} disabled={busy}>
            {t(lang, "rescan")}
          </button>

          <button
            type="button"
            className="btn btn-primary"
            onClick={() => fileInputRef.current?.click()}
            disabled={busy}
          >
            {t(lang, "uploadBook")}
          </button>
          {colabAvailable && (
            <>
              <button
                type="button"
                className="btn"
                onClick={() => colabInputRef.current?.click()}
                disabled={busy}
                title={`Upload comic (.cbz/.cbr/.cb7) to colorize B&W pages on Colab ${colabDefaultGpu} GPU`}
              >
                Colab {colabDefaultGpu}
              </button>
              <input
                ref={colabInputRef}
                type="file"
                accept=".cbz,.cbr,.cb7"
                multiple
                hidden
                onChange={(e) => {
                  if (e.target.files) {
                    void handleColabFiles(e.target.files);
                    e.target.value = "";
                  }
                }}
              />
            </>
          )}
        </div>
        <input
          ref={fileInputRef}
          type="file"
          accept=".epub,.mobi,.azw3,.kf8,.fb2,.pdf,.cbz,.cbr,.cb7,.md,.markdown,.mdown,.txt,.mmd,.mermaid"
          multiple
          hidden
          onChange={(e) => {
            if (e.target.files) {
              void handleFiles(e.target.files);
              e.target.value = "";
            }
          }}
        />
      </div>

      <div
        className={`dropzone ${dragging ? "dragging" : ""}`}
        onDragOver={(e) => {
          e.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={handleDrop}
      >
        <span style={{ color: "var(--text-muted)", fontSize: "0.9rem" }}>
          Drag & drop <strong>.epub</strong>, <strong>.mobi</strong>, <strong>.azw3</strong>,{" "}
          <strong>.fb2</strong>, <strong>.pdf</strong>, <strong>.cbr/.cbz/.cb7</strong>,{" "}
          <strong>.md</strong>, <strong>.mmd</strong>, or <strong>.txt</strong> files here, or
          configure local folders in <code>config.yaml</code>.
        </span>
      </div>

      {loading ? (
        <div className="empty-state">{t(lang, "loadingLibrary")}</div>
      ) : books.length === 0 ? (
        <div className="empty-state">
          <p style={{ fontSize: "1.05rem", marginBottom: "0.4rem" }}>{t(lang, "noBooksTitle")}</p>
          <p style={{ fontSize: "0.9rem", margin: 0 }}>
            Upload an EPUB, MOBI, AZW3, FB2, or Markdown file above, or point{" "}
            <code>paths.library_dirs</code> in <code>config.yaml</code> to your library folder and
            click <strong>Rescan</strong>.
          </p>
        </div>
      ) : (
        <div className={settings.library_view === "grid" ? "book-grid" : "book-list"}>
          {books.map((book) => (
            <article
              key={book.id}
              className={`book-card ${settings.library_view === "list" ? "book-card-list" : ""}`}
              onClick={() => onOpenBook(book)}
              role="button"
              tabIndex={0}
              onKeyDown={(e) => {
                if (e.key === "Enter" || e.key === " ") {
                  e.preventDefault();
                  onOpenBook(book);
                }
              }}
            >
              <div className="book-cover-wrap">
                {book.has_cover && book.cover_url ? (
                  <img
                    src={book.cover_url}
                    alt={`${book.title} cover`}
                    className="book-cover-img"
                    loading="lazy"
                  />
                ) : (
                  <div className="book-cover-placeholder">
                    <span className="badge">{book.format}</span>
                    <span className="book-cover-placeholder-title">{book.title}</span>
                  </div>
                )}
              </div>

              <div className="book-card-body">
                <div>
                  <div className="book-card-header">
                    <h2 className="book-title">{book.title}</h2>
                    <span className="badge">{book.format}</span>
                  </div>
                  {book.author && <p className="book-author">{book.author}</p>}
                  {book.series_name && (
                    <p className="book-author">
                      {book.series_name}
                      {book.series_index !== null ? ` #${book.series_index}` : ""}
                    </p>
                  )}
                  {book.description && <p className="book-desc">{book.description}</p>}
                </div>

                <div>
                  <div className="book-meta" style={{ marginBottom: "0.4rem" }}>
                    <span>
                      {book.page_count > 0
                        ? `${book.page_count} pages · ${formatFileSize(book.file_size)}`
                        : book.word_count > 0
                          ? `${book.word_count.toLocaleString()} words · ~${book.estimated_read_minutes} min`
                          : formatFileSize(book.file_size)}
                    </span>
                    <span>
                      {book.status === "finished"
                        ? t(lang, "statusFinished")
                        : `${Math.round(book.progress_percent)}%`}
                    </span>
                  </div>
                  <div className="progress-track">
                    <div
                      className="progress-fill"
                      style={{ width: `${Math.min(100, Math.max(0, book.progress_percent))}%` }}
                    />
                  </div>
                  <div
                    className="book-meta book-card-footer"
                    style={{ marginTop: "0.55rem", justifyContent: "space-between", gap: "0.4rem" }}
                  >
                    <span className="book-source-label">
                      {book.source_type === "uploaded"
                        ? t(lang, "uploadedSource")
                        : t(lang, "libraryFolderSource")}
                    </span>
                    <div style={{ display: "flex", gap: "0.35rem" }}>
                      {colabAvailable && COMIC_FORMATS.has(book.format) && (
                        <button
                          type="button"
                          className="btn"
                          style={{ padding: "0.2rem 0.5rem", fontSize: "0.78rem" }}
                          title={`Colorize B&W pages on Colab ${colabDefaultGpu} GPU`}
                          onClick={(e) => {
                            e.stopPropagation();
                            void onColorizeBook(book);
                          }}
                        >
                          {t(lang, "colorizeBtn")}
                        </button>
                      )}
                      <button
                        type="button"
                        className="btn btn-danger"
                        style={{ padding: "0.2rem 0.5rem", fontSize: "0.78rem" }}
                        onClick={(e) => {
                          e.stopPropagation();
                          const promptText =
                            book.source_type === "uploaded"
                              ? `Delete uploaded file "${book.title}"?`
                              : `Remove "${book.title}" from the library index? (Original file on disk will NOT be deleted.)`;
                          if (window.confirm(promptText)) {
                            void onDeleteBook(book);
                          }
                        }}
                      >
                        {t(lang, "removeBtn")}
                      </button>
                    </div>
                  </div>
                </div>
              </div>
            </article>
          ))}
        </div>
      )}
    </main>
  );
}
