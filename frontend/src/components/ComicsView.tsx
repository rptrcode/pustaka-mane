import { useEffect, useMemo, useRef, useState, type DragEvent } from "react";
import { COLORIZE_MODE_OPTIONS, getColorizeModeMeta } from "../colorizeModes";
import { t } from "../i18n";
import type {
  AppSettings,
  BookSummary,
  ColorizeMode,
  ReadingStatus,
} from "../types";

interface ComicsViewProps {
  comics: BookSummary[];
  settings: AppSettings;
  loading: boolean;
  notice: string | null;
  error: string | null;
  searchQuery: string;
  statusFilter: ReadingStatus | "";
  formatFilter: string;
  uploadedOnly: boolean;
  onSearchChange: (q: string) => void;
  onStatusFilterChange: (status: ReadingStatus | "") => void;
  onFormatFilterChange: (fmt: string) => void;
  onUploadedOnlyChange: (next: boolean) => void;
  onToggleView: () => void;
  onOpenBook: (book: BookSummary) => void;
  onOpenBookById: (bookId: string) => Promise<void>;
  onUploadFiles: (files: FileList | File[]) => Promise<void>;
  onColorizeBook: (book: BookSummary, mode?: ColorizeMode) => Promise<void>;
  colabAvailable: boolean;
  colorizeMode: ColorizeMode;
  skipExistingUploads: boolean;
  onOpenColab: () => void;
  onScan: () => Promise<void>;
  onDeleteBook: (book: BookSummary) => Promise<void>;
}

function formatFileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(0)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export function ComicsView({
  comics,
  settings,
  loading,
  notice,
  error,
  searchQuery,
  statusFilter,
  formatFilter,
  uploadedOnly,
  onSearchChange,
  onStatusFilterChange,
  onFormatFilterChange,
  onUploadedOnlyChange,
  onToggleView,
  onOpenBook,
  onOpenBookById,
  onUploadFiles,
  onColorizeBook,
  colabAvailable,
  colorizeMode,
  skipExistingUploads,
  onOpenColab,
  onScan,
  onDeleteBook,
}: ComicsViewProps) {
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const [dragging, setDragging] = useState(false);
  const [busy, setBusy] = useState(false);
  const [reencodeOpenId, setReencodeOpenId] = useState<string | null>(null);
  const [reencodeSelectedMode, setReencodeSelectedMode] = useState<ColorizeMode>(colorizeMode);
  const [colorFilter, setColorFilter] = useState<"all" | "unprocessed" | "colorized" | "originals">("all");
  const [groupMode, setGroupMode] = useState<"series" | "volumes">("series");
  const [selectedSeriesKey, setSelectedSeriesKey] = useState<string | null>(null);
  const lang = settings.ui_language ?? "kn";

  const filteredComics = useMemo(
    () =>
      comics.filter((book) => {
        if (colorFilter === "unprocessed") {
          return book.colorize_mode === null && book.encoded_styles.length === 0;
        }
        if (colorFilter === "colorized") {
          return book.colorize_mode !== null;
        }
        if (colorFilter === "originals") {
          return book.colorize_mode === null;
        }
        return true;
      }),
    [comics, colorFilter],
  );

  const { seriesCollections, standaloneComics } = useMemo(() => {
    const bySeries = new Map<string, { key: string; name: string; items: BookSummary[] }>();
    const noSeries: BookSummary[] = [];

    for (const book of filteredComics) {
      const sName = (book.series_name || "").trim();
      if (!sName) {
        noSeries.push(book);
        continue;
      }
      const key = sName.toLowerCase();
      const existing = bySeries.get(key);
      if (existing) {
        existing.items.push(book);
      } else {
        bySeries.set(key, { key, name: sName, items: [book] });
      }
    }

    const collections: {
      key: string;
      name: string;
      items: BookSummary[];
      coverUrl: string | null;
      finishedCount: number;
      colorizedCount: number;
      avgProgress: number;
      continueBook: BookSummary;
    }[] = [];
    const singles: BookSummary[] = [...noSeries];

    for (const group of bySeries.values()) {
      if (group.items.length < 2) {
        singles.push(...group.items);
        continue;
      }
      const sorted = [...group.items].sort((a, b) => {
        const ai = a.series_index ?? Number.POSITIVE_INFINITY;
        const bi = b.series_index ?? Number.POSITIVE_INFINITY;
        if (ai !== bi) return ai - bi;
        return a.title.localeCompare(b.title, undefined, { numeric: true, sensitivity: "base" });
      });
      const coverBook = sorted.find((b) => b.has_cover && b.cover_url);
      const finishedCount = sorted.filter((b) => b.status === "finished").length;
      const colorizedCount = sorted.filter((b) => b.colorize_mode !== null).length;
      const avgProgress = Math.round(
        sorted.reduce((sum, b) => sum + (b.status === "finished" ? 100 : b.progress_percent), 0) /
          sorted.length,
      );
      const continueBook =
        sorted.find((b) => b.status === "reading") ??
        sorted.find((b) => b.status === "unread") ??
        sorted[0];

      collections.push({
        key: group.key,
        name: group.name,
        items: sorted,
        coverUrl: coverBook?.cover_url ?? null,
        finishedCount,
        colorizedCount,
        avgProgress,
        continueBook,
      });
    }

    collections.sort((a, b) => a.name.localeCompare(b.name, undefined, { sensitivity: "base" }));
    return { seriesCollections: collections, standaloneComics: singles };
  }, [filteredComics]);

  const activeSeries = useMemo(
    () =>
      selectedSeriesKey
        ? seriesCollections.find((s) => s.key === selectedSeriesKey) ?? null
        : null,
    [selectedSeriesKey, seriesCollections],
  );

  useEffect(() => {
    if (selectedSeriesKey && !activeSeries) {
      setSelectedSeriesKey(null);
    }
  }, [selectedSeriesKey, activeSeries]);

  async function handleColorizeSeries(items: BookSummary[]) {
    const targets = items.filter(
      (b) =>
        b.colorize_mode === null && !b.encoded_styles.some((v) => v.mode === colorizeMode),
    );
    for (const book of targets) {
      await onColorizeBook(book, colorizeMode);
    }
  }

  const activeRichness = getColorizeModeMeta(colorizeMode);

  const statusOptions: { value: ReadingStatus | ""; label: string }[] = [
    { value: "", label: t(lang, "statusAll") },
    { value: "unread", label: t(lang, "statusUnread") },
    { value: "reading", label: t(lang, "statusReading") },
    { value: "finished", label: t(lang, "statusFinished") },
  ];

  const formatOptions: { value: string; label: string }[] = [
    { value: "comic", label: "All Comics (CBZ/CBR/CB7)" },
    { value: "cbz", label: "CBZ" },
    { value: "cbr", label: "CBR" },
    { value: "cb7", label: "CB7" },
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
          placeholder="Search comics & manga..."
          value={searchQuery}
          onChange={(e) => onSearchChange(e.target.value)}
        />

        <select
          className="btn library-format-select"
          value={formatFilter || "comic"}
          onChange={(e) => onFormatFilterChange(e.target.value)}
          aria-label="Filter comics by format"
        >
          {formatOptions.map((opt) => (
            <option key={opt.value} value={opt.value}>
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
          <button
            type="button"
            className={`btn ${uploadedOnly ? "btn-active" : ""}`}
            onClick={() => onUploadedOnlyChange(!uploadedOnly)}
            title="Show only uploaded comics"
          >
            {t(lang, "uploadedSource")}
          </button>
          <button
            type="button"
            className={`btn ${colorFilter === "unprocessed" ? "btn-active" : ""}`}
            onClick={() =>
              setColorFilter((cur) => (cur === "unprocessed" ? "all" : "unprocessed"))
            }
            title="Show only unprocessed comics (no colorized editions yet)"
          >
            Unprocessed
          </button>
          <button
            type="button"
            className={`btn ${colorFilter === "colorized" ? "btn-active" : ""}`}
            onClick={() => setColorFilter((cur) => (cur === "colorized" ? "all" : "colorized"))}
            title="Show only colorized comics"
          >
            Colorized
          </button>
          <button
            type="button"
            className={`btn ${colorFilter === "originals" ? "btn-active" : ""}`}
            onClick={() => setColorFilter((cur) => (cur === "originals" ? "all" : "originals"))}
            title="Filter out colorized editions (show originals only)"
          >
            Hide Colorized
          </button>
        </div>

        <div className="toolbar-actions">
          <button
            type="button"
            className={`btn ${groupMode === "series" ? "btn-active" : ""}`}
            onClick={() => {
              setSelectedSeriesKey(null);
              setGroupMode((m) => (m === "series" ? "volumes" : "series"));
            }}
            title="Toggle between Series Collections and flat All Volumes view"
          >
            {groupMode === "series" ? "Series" : "All Volumes"}
          </button>

          <button type="button" className="btn" onClick={onToggleView}>
            {settings.library_view === "grid" ? t(lang, "listView") : t(lang, "gridView")}
          </button>

          <button type="button" className="btn" onClick={handleScan} disabled={busy}>
            {t(lang, "rescan")}
          </button>

          {colabAvailable && (
            <button type="button" className="btn" onClick={onOpenColab}>
              ⚡ Colab
            </button>
          )}

          <button
            type="button"
            className="btn btn-primary"
            onClick={() => fileInputRef.current?.click()}
            disabled={busy}
          >
            Upload Comic
          </button>
        </div>
        <input
          ref={fileInputRef}
          type="file"
          accept=".cbz,.cbr,.cb7"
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
          Drag &amp; drop <strong>.cbz</strong>, <strong>.cbr</strong>, or <strong>.cb7</strong>{" "}
          comics/manga here.{" "}
          {skipExistingUploads ? "Duplicate files already in your library are skipped automatically." : ""}
        </span>
      </div>

      {loading ? (
        <div className="empty-state">Loading comics &amp; manga...</div>
      ) : filteredComics.length === 0 ? (
        <div className="empty-state">
          <p style={{ fontSize: "1.05rem", marginBottom: "0.4rem" }}>
            {comics.length > 0 ? "No comics match the active filter." : "No comics or manga found yet."}
          </p>
          <p style={{ fontSize: "0.9rem", margin: 0 }}>
            {comics.length > 0 ? (
              <button
                type="button"
                className="btn"
                onClick={() => {
                  setColorFilter("all");
                  onUploadedOnlyChange(false);
                }}
              >
                Reset filters
              </button>
            ) : (
              <>
                Upload <code>.cbz</code> / <code>.cbr</code> / <code>.cb7</code> archives above or
                point <code>paths.library_dirs</code> in <code>config.yaml</code> to your manga
                folder and click <strong>Rescan</strong>.
              </>
            )}
          </p>
        </div>
      ) : (
        <>
          {groupMode === "series" && activeSeries && (
            <div className="series-detail-header">
              <div className="series-detail-left">
                <button
                  type="button"
                  className="btn"
                  style={{ padding: "0.3rem 0.6rem", fontSize: "0.82rem" }}
                  onClick={() => setSelectedSeriesKey(null)}
                >
                  ← Series
                </button>
                <div style={{ minWidth: 0 }}>
                  <div className="series-detail-title">{activeSeries.name}</div>
                  <div className="series-detail-sub">
                    {activeSeries.items.length} vol{activeSeries.items.length === 1 ? "" : "s"} ·{" "}
                    {activeSeries.finishedCount}/{activeSeries.items.length} finished ·{" "}
                    {activeSeries.avgProgress}%
                  </div>
                </div>
              </div>
              <div className="series-detail-actions">
                <button
                  type="button"
                  className="btn btn-primary"
                  style={{ padding: "0.3rem 0.65rem", fontSize: "0.8rem" }}
                  onClick={() => onOpenBook(activeSeries.continueBook)}
                >
                  Continue
                </button>
                {colabAvailable &&
                  activeSeries.items.some(
                    (b) =>
                      b.colorize_mode === null &&
                      !b.encoded_styles.some((v) => v.mode === colorizeMode),
                  ) && (
                    <button
                      type="button"
                      className="btn"
                      style={{ padding: "0.3rem 0.65rem", fontSize: "0.8rem" }}
                      onClick={() => void handleColorizeSeries(activeSeries.items)}
                    >
                      Colorize Series ({activeRichness.shortLabel})
                    </button>
                  )}
              </div>
            </div>
          )}

          {groupMode === "series" && !activeSeries && seriesCollections.length > 0 && (
            <section style={{ marginBottom: standaloneComics.length > 0 ? "1.25rem" : 0 }}>
              <div className={settings.library_view === "grid" ? "book-grid" : "book-list"}>
                {seriesCollections.map((series) => (
                  <article
                    key={series.key}
                    className={`book-card series-card ${
                      settings.library_view === "list" ? "book-card-list" : ""
                    }`}
                    onClick={() => setSelectedSeriesKey(series.key)}
                    role="button"
                    tabIndex={0}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" || e.key === " ") {
                        e.preventDefault();
                        setSelectedSeriesKey(series.key);
                      }
                    }}
                  >
                    <div className="book-cover-wrap series-cover-wrap">
                      {series.coverUrl ? (
                        <img
                          src={series.coverUrl}
                          alt={`${series.name} series cover`}
                          className="book-cover-img"
                          loading="lazy"
                        />
                      ) : (
                        <div className="book-cover-placeholder">
                          <span className="badge">Series</span>
                          <span className="book-cover-placeholder-title">{series.name}</span>
                        </div>
                      )}
                      <span className="series-count-pill">{series.items.length} vols</span>
                    </div>

                    <div className="book-card-body">
                      <div>
                        <div className="book-card-header">
                          <h2 className="book-title">{series.name}</h2>
                          <span className="badge">Series</span>
                        </div>
                        <div className="encoded-styles-row">
                          <span className="encoded-styles-label">
                            {series.finishedCount}/{series.items.length} finished
                            {series.colorizedCount > 0 ? ` · ${series.colorizedCount} colorized` : ""}
                          </span>
                        </div>
                      </div>

                      <div>
                        <div className="book-meta" style={{ marginBottom: "0.4rem" }}>
                          <span>{series.items.length} volumes</span>
                          <span>{series.avgProgress}%</span>
                        </div>
                        <div className="progress-track">
                          <div
                            className="progress-fill"
                            style={{ width: `${Math.min(100, Math.max(0, series.avgProgress))}%` }}
                          />
                        </div>
                        <div
                          className="book-meta book-card-footer"
                          style={{ marginTop: "0.55rem", justifyContent: "flex-end", gap: "0.35rem" }}
                        >
                          <button
                            type="button"
                            className="btn btn-primary"
                            style={{ padding: "0.2rem 0.55rem", fontSize: "0.78rem" }}
                            onClick={(e) => {
                              e.stopPropagation();
                              onOpenBook(series.continueBook);
                            }}
                          >
                            Continue
                          </button>
                        </div>
                      </div>
                    </div>
                  </article>
                ))}
              </div>
            </section>
          )}

          {groupMode === "series" &&
            !activeSeries &&
            seriesCollections.length > 0 &&
            standaloneComics.length > 0 && (
              <div className="series-section-divider">Standalone Comics</div>
            )}

          {(groupMode === "volumes" ||
            activeSeries !== null ||
            standaloneComics.length > 0) && (
            <div className={settings.library_view === "grid" ? "book-grid" : "book-list"}>
              {(activeSeries
                ? activeSeries.items
                : groupMode === "series"
                  ? standaloneComics
                  : filteredComics
              ).map((book) => {
            const encodedModes = new Set(book.encoded_styles.map((v) => v.mode));
            const isReencodeOpen = reencodeOpenId === book.id;

            return (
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
                      <div style={{ display: "flex", gap: "0.25rem", flexShrink: 0 }}>
                        {book.colorize_mode && (
                          <span
                            className={`badge style-badge style-badge-${book.colorize_mode}`}
                            title={`Encoded with ${getColorizeModeMeta(book.colorize_mode).label}`}
                          >
                            {getColorizeModeMeta(book.colorize_mode).shortLabel}
                          </span>
                        )}
                        <span className="badge">{book.format}</span>
                      </div>
                    </div>
                    {book.series_name && (
                      <p className="book-author">
                        {book.series_name}
                        {book.series_index !== null ? ` #${book.series_index}` : ""}
                      </p>
                    )}

                    <div
                      className="encoded-styles-row"
                      onClick={(e) => e.stopPropagation()}
                    >
                      {book.encoded_styles.length > 0 ? (
                        <>
                          <span className="encoded-styles-label">Encoded:</span>
                          {book.encoded_styles.map((variant) => (
                            <button
                              key={`${book.id}-${variant.mode}`}
                              type="button"
                              className={`style-chip style-chip-${variant.mode} ${
                                variant.book_id === book.id ? "style-chip-current" : ""
                              }`}
                              title={`Open ${variant.title} (${getColorizeModeMeta(variant.mode).label})`}
                              onClick={() => void onOpenBookById(variant.book_id)}
                            >
                              {getColorizeModeMeta(variant.mode).shortLabel}
                            </button>
                          ))}
                        </>
                      ) : (
                        <span className="encoded-styles-label">Original (not yet colorized)</span>
                      )}
                    </div>
                  </div>

                  <div>
                    <div className="book-meta" style={{ marginBottom: "0.4rem" }}>
                      <span>
                        {book.page_count > 0
                          ? `${book.page_count} pages · ${formatFileSize(book.file_size)}`
                          : formatFileSize(book.file_size)}
                      </span>
                      <span>
                        {book.status === "finished"
                          ? t(lang, "statusFinished")
                          : book.page_count > 0 && book.progress_percent > 0
                            ? `p.${Math.min(
                                book.page_count,
                                Math.max(1, Number.parseInt(book.locator_value, 10) || 1),
                              )}/${book.page_count} · ${Math.round(book.progress_percent)}%`
                            : `${Math.round(book.progress_percent)}%`}
                      </span>
                    </div>
                    <div className="progress-track">
                      <div
                        className="progress-fill"
                        style={{ width: `${Math.min(100, Math.max(0, book.progress_percent))}%` }}
                      />
                    </div>

                    {colabAvailable && isReencodeOpen && (
                      <form
                        className="colab-inline-form"
                        onClick={(e) => e.stopPropagation()}
                        onSubmit={(e) => {
                          e.preventDefault();
                          setReencodeOpenId(null);
                          void onColorizeBook(book, reencodeSelectedMode);
                        }}
                      >
                        <select
                          className="btn colab-select"
                          aria-label="Colorization style"
                          value={reencodeSelectedMode}
                          onChange={(e) =>
                            setReencodeSelectedMode(e.target.value as ColorizeMode)
                          }
                        >
                          {COLORIZE_MODE_OPTIONS.map((opt) => (
                            <option key={opt.value} value={opt.value}>
                              {encodedModes.has(opt.value) ? `✓ ${opt.label}` : opt.label} ({opt.speed})
                            </option>
                          ))}
                        </select>
                        <div className="colab-inline-form-actions">
                          <button type="submit" className="btn btn-primary">
                            Queue
                          </button>
                          <button
                            type="button"
                            className="btn"
                            onClick={() => setReencodeOpenId(null)}
                          >
                            Cancel
                          </button>
                        </div>
                      </form>
                    )}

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
                        {colabAvailable && (
                          <button
                            type="button"
                            className={`btn ${isReencodeOpen ? "btn-active" : ""}`}
                            style={{ padding: "0.2rem 0.5rem", fontSize: "0.78rem" }}
                            title="Encode or re-encode this comic in any richness style without re-uploading"
                            onClick={(e) => {
                              e.stopPropagation();
                              setReencodeSelectedMode(colorizeMode);
                              setReencodeOpenId((cur) => (cur === book.id ? null : book.id));
                            }}
                          >
                            {book.encoded_styles.length > 0 ? "Re-encode" : t(lang, "colorizeBtn")}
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
            );
          })}
            </div>
          )}
        </>
      )}
    </main>
  );
}
