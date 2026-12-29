import { useEffect, useMemo, useRef, useState, type DragEvent } from "react";
import { COLORIZE_MODE_OPTIONS, getColorizeModeMeta } from "../colorizeModes";
import { groupComicEditions, type ComicEditionGroup } from "../comicEditions";
import { t } from "../i18n";
import type {
  AppSettings,
  BookSummary,
  ColorizeMode,
  ColabGpuMode,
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
  onUploadFiles: (files: FileList | File[]) => Promise<void>;
  onColorizeBook: (book: BookSummary, mode?: ColorizeMode, gpu?: ColabGpuMode) => Promise<void>;
  onColorizeSeries: (bookIds: string[], mode: ColorizeMode, gpu: ColabGpuMode) => Promise<void>;
  colabAvailable: boolean;
  colorizeMode: ColorizeMode;
  gpuMode: ColabGpuMode;
  skipExistingUploads: boolean;
  onOpenColab: () => void;
  onScan: () => Promise<void>;
  onDeleteBook: (book: BookSummary) => Promise<void>;
  onDeleteBooks: (books: BookSummary[]) => Promise<void>;
}

function formatFileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(0)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function formatConversionCompletion(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "Conversion completion time unavailable";
  return `Conversion completed ${date.toLocaleString()}`;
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
  onUploadFiles,
  onColorizeBook,
  onColorizeSeries,
  colabAvailable,
  colorizeMode,
  gpuMode,
  skipExistingUploads,
  onOpenColab,
  onScan,
  onDeleteBook,
  onDeleteBooks,
}: ComicsViewProps) {
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const [dragging, setDragging] = useState(false);
  const [busy, setBusy] = useState(false);
  const [reencodeOpenId, setReencodeOpenId] = useState<string | null>(null);
  const [reencodeSelectedMode, setReencodeSelectedMode] = useState<ColorizeMode>(colorizeMode);
  const [reencodeSelectedGpu, setReencodeSelectedGpu] = useState<ColabGpuMode>(gpuMode);
  const [seriesColorizeOpen, setSeriesColorizeOpen] = useState(false);
  const [seriesColorizeBusy, setSeriesColorizeBusy] = useState(false);
  const [seriesSelectedMode, setSeriesSelectedMode] = useState<ColorizeMode>(colorizeMode);
  const [seriesSelectedGpu, setSeriesSelectedGpu] = useState<ColabGpuMode>(gpuMode);
  const [colorFilter, setColorFilter] = useState<"all" | "unprocessed" | "colorized" | "originals">("all");
  const [groupMode, setGroupMode] = useState<"series" | "volumes">("series");
  const [selectedSeriesKey, setSelectedSeriesKey] = useState<string | null>(null);
  const [selectedEditionKey, setSelectedEditionKey] = useState<string | null>(null);
  const lang = settings.ui_language ?? "kn";

  const editionGroups = useMemo(() => groupComicEditions(comics), [comics]);
  const visibleGroups = useMemo(
    () =>
      editionGroups.filter(({ book, editions }) => {
        const query = searchQuery.trim().toLocaleLowerCase();
        const matchesBookFilters = editions.some((edition) =>
          (!query || [edition.title, edition.author, edition.description, edition.series_name]
            .some((value) => value.toLocaleLowerCase().includes(query))) &&
          (!statusFilter || edition.status === statusFilter) &&
          (!uploadedOnly || edition.source_type === "uploaded") &&
          (!formatFilter || formatFilter === "comic" || edition.format === formatFilter) &&
          (colorFilter !== "colorized" || edition.colorize_mode !== null) &&
          (colorFilter !== "originals" || edition.colorize_mode === null),
        );
        if (!matchesBookFilters) return false;
        if (colorFilter === "unprocessed") {
          return book.colorize_mode === null && editions.length === 1 &&
            book.encoded_styles.length === 0;
        }
        return true;
      }),
    [editionGroups, colorFilter, searchQuery, statusFilter, uploadedOnly, formatFilter],
  );

  const selectedEditionGroup =
    editionGroups.find((group) => group.key === selectedEditionKey) ?? null;
  const groupsByBookId = new Map(visibleGroups.map((group) => [group.book.id, group]));

  function openGroup(group: ComicEditionGroup) {
    if (group.editions.length === 1) {
      onOpenBook(group.book);
    } else {
      setSelectedEditionKey(group.key);
    }
  }

  const { seriesCollections, standaloneComics } = useMemo(() => {
    const bySeries = new Map<string, { key: string; name: string; items: BookSummary[] }>();
    const noSeries: BookSummary[] = [];

    for (const group of visibleGroups) {
      const book = group.book;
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
      const finishedCount = sorted.filter((b) =>
        groupsByBookId.get(b.id)?.editions.some((edition) => edition.status === "finished"),
      ).length;
      const colorizedCount = sorted.filter((b) =>
        groupsByBookId.get(b.id)?.editions.some((edition) => edition.colorize_mode !== null),
      ).length;
      const avgProgress = Math.round(
        sorted.reduce((sum, b) => {
          const editions = groupsByBookId.get(b.id)?.editions ?? [b];
          return sum + Math.max(...editions.map((edition) =>
            edition.status === "finished" ? 100 : edition.progress_percent));
        }, 0) / sorted.length,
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
  }, [visibleGroups]);

  const [deleteStyleBusy, setDeleteStyleBusy] = useState(false);
  const [deleteSeriesStyle, setDeleteSeriesStyle] = useState<ColorizeMode>("style");
  const activeSeries = useMemo(
    () =>
      selectedSeriesKey
        ? seriesCollections.find((s) => s.key === selectedSeriesKey) ?? null
        : null,
    [selectedSeriesKey, seriesCollections],
  );
  const availableDeleteStyles = activeSeries
    ? (["fast", "balanced", "rich", "style"] as ColorizeMode[]).filter((mode) =>
        activeSeries.items.some((book) =>
          groupsByBookId.get(book.id)?.editions.some((edition) => edition.colorize_mode === mode),
        ),
      )
    : [];
  useEffect(() => {
    if (availableDeleteStyles.length > 0 && !availableDeleteStyles.includes(deleteSeriesStyle)) {
      setDeleteSeriesStyle(availableDeleteStyles[0]);
    }
  }, [activeSeries?.key, availableDeleteStyles.join("|"), deleteSeriesStyle]);
  const seriesTargetCount = activeSeries?.items.filter(
    (book) => book.colorize_mode === null &&
      !groupsByBookId.get(book.id)?.editions.some(
        (edition) => edition.colorize_mode === seriesSelectedMode,
      ),
  ).length ?? 0;
  async function handleDeleteSeriesStyle(series: (typeof seriesCollections)[number], mode: ColorizeMode) {
    const seriesBookIds = new Set(series.items.flatMap((book) =>
      [book.id, ...(groupsByBookId.get(book.id)?.editions.map((edition) => edition.id) ?? [])],
    ));
    const editionIds = comics.filter((edition) => {
      const matchingStyle = edition.colorize_mode === mode ||
        edition.title.match(/\[Colorized[\s-]*(Fast|Balanced|Rich|Style)?\]/i)?.[1]?.toLowerCase() === mode;
      if (!matchingStyle) return false;
      if (seriesBookIds.has(edition.id)) return true;
      if (edition.source_book_id && seriesBookIds.has(edition.source_book_id)) return true;
      return series.items.some((book) => {
        const source = groupsByBookId.get(book.id)?.editions.find((item) => item.id === book.id) ?? book;
        const normalize = (title: string) => title
          .replace(/\[Colorized[\s-]*(?:Fast|Balanced|Rich|Style)?\]/ig, "")
          .replace(/\s+/g, " ").trim().toLocaleLowerCase();
        return normalize(source.title) === normalize(edition.title);
      });
    }).map((edition) => edition.id);
    if (editionIds.length === 0) return;
    const styleName = getColorizeModeMeta(mode).label;
    if (!window.confirm(
      `Remove ${editionIds.length} ${styleName} file${editionIds.length === 1 ? "" : "s"} from ${series.name}? Uploaded files will be deleted. Scanned files will only be removed from the index.`,
    )) return;
    setDeleteStyleBusy(true);
    try {
      await onDeleteBooks(comics.filter((edition) => editionIds.includes(edition.id)));
    } finally {
      setDeleteStyleBusy(false);
    }
  }

  useEffect(() => {
    if (selectedSeriesKey && !activeSeries) {
      setSelectedSeriesKey(null);
    }
  }, [selectedSeriesKey, activeSeries]);

  useEffect(() => {
    if (!selectedEditionKey) return;
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === "Escape") setSelectedEditionKey(null);
    };
    window.addEventListener("keydown", closeOnEscape);
    return () => window.removeEventListener("keydown", closeOnEscape);
  }, [selectedEditionKey]);

  async function handleColorizeSeries(items: BookSummary[], mode: ColorizeMode, gpu: ColabGpuMode) {
    const targets = items.filter(
      (book) =>
        book.colorize_mode === null &&
        !groupsByBookId.get(book.id)?.editions.some(
          (edition) => edition.colorize_mode === mode,
        ),
    );
    setSeriesColorizeBusy(true);
    try {
      await onColorizeSeries(targets.map((book) => book.id), mode, gpu);
      setSeriesColorizeOpen(false);
    } finally {
      setSeriesColorizeBusy(false);
    }
  }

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
      ) : visibleGroups.length === 0 ? (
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
                {colabAvailable && activeSeries.items.some((book) => book.colorize_mode === null) && (
                    <button
                      type="button"
                      className="btn"
                      style={{ padding: "0.3rem 0.65rem", fontSize: "0.8rem" }}
                      onClick={() => {
                        setSeriesSelectedMode(colorizeMode);
                        setSeriesSelectedGpu(gpuMode);
                        setSeriesColorizeOpen((open) => !open);
                      }}
                    >
                      Colorize Series
                    </button>
                  )}
                {availableDeleteStyles.length > 0 && (
                    <>
                      <select
                        className="btn"
                        aria-label="Colorization style to delete"
                        value={deleteSeriesStyle}
                        onChange={(event) => setDeleteSeriesStyle(event.target.value as ColorizeMode)}
                        disabled={deleteStyleBusy}
                      >
                        {availableDeleteStyles.map((mode) => (
                            <option key={mode} value={mode}>{getColorizeModeMeta(mode).label}</option>
                          ))}
                      </select>
                      <button
                        type="button"
                        className="btn btn-danger"
                        disabled={deleteStyleBusy}
                        onClick={() => void handleDeleteSeriesStyle(activeSeries, deleteSeriesStyle)}
                      >
                        {deleteStyleBusy ? "Removing…" : "Remove style files"}
                      </button>
                    </>
                  )}
              </div>
              {seriesColorizeOpen && (
                <form
                  className="colab-inline-form"
                  style={{ width: "100%" }}
                  onSubmit={(event) => {
                    event.preventDefault();
                    void handleColorizeSeries(activeSeries.items, seriesSelectedMode, seriesSelectedGpu);
                  }}
                >
                  <select
                    className="btn colab-select"
                    aria-label="Series colorization style"
                    value={seriesSelectedMode}
                    onChange={(event) => setSeriesSelectedMode(event.target.value as ColorizeMode)}
                    disabled={seriesColorizeBusy}
                  >
                    {COLORIZE_MODE_OPTIONS.map((option) => (
                      <option key={option.value} value={option.value}>{option.label}</option>
                    ))}
                  </select>
                  <select
                    className="btn colab-select"
                    aria-label="Series GPU policy"
                    value={seriesSelectedGpu}
                    onChange={(event) => setSeriesSelectedGpu(event.target.value as ColabGpuMode)}
                    disabled={seriesColorizeBusy}
                  >
                    <option value="t4_only">T4 direct</option>
                    <option value="l4_only">L4 only</option>
                    <option value="l4_t4">L4 → T4 fallback</option>
                  </select>
                  <button type="submit" className="btn btn-primary" disabled={seriesColorizeBusy || seriesTargetCount === 0}>
                    {seriesColorizeBusy ? "Queuing…" : `Queue ${seriesTargetCount} missing volume${seriesTargetCount === 1 ? "" : "s"}`}
                  </button>
                </form>
              )}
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
                  : visibleGroups.map((group) => group.book)
              ).map((book) => {
            const editionGroup = groupsByBookId.get(book.id);
            const groupFinished = (editionGroup?.editions ?? [book]).some(
              (edition) => edition.status === "finished",
            );
            const groupProgress = Math.max(
              ...(editionGroup?.editions ?? [book]).map((edition) =>
                edition.status === "finished" ? 100 : edition.progress_percent),
            );
            const encodedModes = new Set(
              editionGroup?.editions.map((edition) => edition.colorize_mode).filter((mode) => mode !== null) ?? [],
            );
            const isReencodeOpen = reencodeOpenId === book.id;

            return (
              <article
                key={book.id}
                className={`book-card ${settings.library_view === "list" ? "book-card-list" : ""}`}
                onClick={() => editionGroup && openGroup(editionGroup)}
                role="button"
                tabIndex={0}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    if (editionGroup) openGroup(editionGroup);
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
                  {editionGroup && editionGroup.editions.length > 1 && (
                    <span className="series-count-pill">{editionGroup.editions.length} editions</span>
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

                    <div className="comic-editions">
                      <span className="encoded-styles-label">Editions</span>
                      <div className="comic-editions-list">
                      {(editionGroup?.editions ?? [book]).map((edition) => (
                        <span
                          key={edition.id}
                          className={`style-chip ${edition.colorize_mode ? `style-chip-${edition.colorize_mode}` : ""}`}
                          title={edition.filename}
                        >
                          {edition.colorize_mode
                            ? getColorizeModeMeta(edition.colorize_mode).label
                            : "Original"}
                        </span>
                      ))}
                      </div>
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
                        {groupFinished
                          ? t(lang, "statusFinished")
                          : book.page_count > 0 && book.progress_percent > 0 &&
                              editionGroup?.editions.length === 1
                            ? `p.${Math.min(
                                book.page_count,
                                Math.max(1, Number.parseInt(book.locator_value, 10) || 1),
                              )}/${book.page_count} · ${Math.round(groupProgress)}%`
                            : `${Math.round(groupProgress)}%`}
                      </span>
                    </div>
                    <div className="progress-track">
                      <div
                        className="progress-fill"
                        style={{ width: `${Math.min(100, Math.max(0, groupProgress))}%` }}
                      />
                    </div>

                    {colabAvailable && isReencodeOpen && (
                      <form
                        className="colab-inline-form"
                        onClick={(e) => e.stopPropagation()}
                        onSubmit={(e) => {
                          e.preventDefault();
                          setReencodeOpenId(null);
                          void onColorizeBook(book, reencodeSelectedMode, reencodeSelectedGpu);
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
                        <select
                          className="btn colab-select"
                          aria-label="GPU policy"
                          value={reencodeSelectedGpu}
                          onChange={(e) => setReencodeSelectedGpu(e.target.value as ColabGpuMode)}
                        >
                          <option value="t4_only">T4 direct</option>
                          <option value="l4_only">L4 only</option>
                          <option value="l4_t4">L4 → T4 fallback</option>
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
                              setReencodeSelectedGpu(gpuMode);
                              setReencodeOpenId((cur) => (cur === book.id ? null : book.id));
                            }}
                          >
                            {encodedModes.size > 0 ? "Re-encode" : t(lang, "colorizeBtn")}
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
      {selectedEditionGroup && (
        <div className="edition-picker-backdrop" onClick={() => setSelectedEditionKey(null)}>
          <section
            className="edition-picker"
            role="dialog"
            aria-modal="true"
            aria-label={`Choose an edition of ${selectedEditionGroup.book.title}`}
            onClick={(event) => event.stopPropagation()}
          >
            <div className="edition-picker-header">
              <div>
                <h2>{selectedEditionGroup.book.title}</h2>
                <p>Choose the edition you want to read</p>
              </div>
              <button type="button" className="btn" autoFocus onClick={() => setSelectedEditionKey(null)}>
                Close
              </button>
            </div>
            <div className="edition-picker-list">
              {selectedEditionGroup.editions.map((edition) => (
                <div className="edition-picker-option" key={edition.id}>
                  <button
                    type="button"
                    className="edition-picker-open"
                    onClick={() => {
                      setSelectedEditionKey(null);
                      onOpenBook(edition);
                    }}
                  >
                    {edition.has_cover && edition.cover_url && (
                      <img src={edition.cover_url} alt="" loading="lazy" />
                    )}
                    <span>
                      <strong>
                        {edition.colorize_mode
                          ? getColorizeModeMeta(edition.colorize_mode).label
                          : "Original"}
                      </strong>
                      <small>{edition.filename}</small>
                      <small>
                        {edition.page_count} pages · {formatFileSize(edition.file_size)} ·{" "}
                        {Math.round(edition.progress_percent)}% read
                      </small>
                      {edition.conversion_completed_at && (
                        <small>{formatConversionCompletion(edition.conversion_completed_at)}</small>
                      )}
                    </span>
                  </button>
                  <button
                    type="button"
                    className="btn btn-danger"
                    aria-label={`Remove ${edition.filename}`}
                    onClick={() => {
                      const promptText =
                        edition.source_type === "uploaded"
                          ? `Delete uploaded file "${edition.filename}"?`
                          : `Remove "${edition.filename}" from the library index? (Original file on disk will NOT be deleted.)`;
                      if (window.confirm(promptText)) {
                        setSelectedEditionKey(null);
                        void onDeleteBook(edition);
                      }
                    }}
                  >
                    {t(lang, "removeBtn")}
                  </button>
                </div>
              ))}
            </div>
          </section>
        </div>
      )}
    </main>
  );
}
