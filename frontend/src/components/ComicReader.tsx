import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../api";
import { COLORIZE_MODE_OPTIONS, getColorizeModeMeta } from "../colorizeModes";
import { useAutoHideChrome } from "../hooks/useAutoHideChrome";
import { useFullscreen } from "../hooks/useFullscreen";
import type {
  AppSettings,
  BookSummary,
  ColorizeMode,
  ColabGpuMode,
  ComicDirection,
  ComicFit,
  ComicLayout,
  ComicPageInfo,
} from "../types";

interface ComicReaderProps {
  book: BookSummary;
  editions?: BookSummary[];
  targetPage?: number | null;
  settings: AppSettings;
  colabAvailable?: boolean;
  gpuMode: ColabGpuMode;
  onColorizeBook?: (mode?: ColorizeMode, gpu?: ColabGpuMode) => void;
  onOpenBookById?: (bookId: string, targetPage?: number) => Promise<void>;
  onSettingsChange: (next: AppSettings) => void;
  onSaveProgress: (page: number, percent: number) => void;
  onBack: () => void;
}

const LAYOUTS: { value: ComicLayout; label: string }[] = [
  { value: "single", label: "Single" },
  { value: "double", label: "Double" },
  { value: "webtoon", label: "Webtoon" },
];

const DIRECTIONS: { value: ComicDirection; label: string }[] = [
  { value: "ltr", label: "LTR" },
  { value: "rtl", label: "RTL (Manga)" },
];

const FITS: { value: ComicFit; label: string }[] = [
  { value: "fit-height", label: "Fit Height" },
  { value: "fit-width", label: "Fit Width" },
  { value: "original", label: "Original" },
];

export function ComicReader({
  book,
  editions = [],
  targetPage = null,
  settings,
  colabAvailable = false,
  gpuMode,
  onColorizeBook,
  onOpenBookById,
  onSettingsChange,
  onSaveProgress,
  onBack,
}: ComicReaderProps) {
  const parseInitialIndex = (locatorValue: string | null | undefined) =>
    Math.max(0, (Number.parseInt(locatorValue || "1", 10) || 1) - 1);

  const resolveStartIndex = (locatorValue: string | null | undefined, forcedPage: number | null) =>
    forcedPage !== null && forcedPage > 0
      ? Math.max(0, forcedPage - 1)
      : parseInitialIndex(locatorValue);

  const [pages, setPages] = useState<ComicPageInfo[]>([]);
  const [currentIndex, setCurrentIndex] = useState<number>(() =>
    resolveStartIndex(book.locator_value, targetPage),
  );
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [showControls, setShowControls] = useState(false);
  const [selectedColorizeMode, setSelectedColorizeMode] = useState<ColorizeMode>("style");
  const [selectedGpuMode, setSelectedGpuMode] = useState<ColabGpuMode>(gpuMode);
  const { isSupported: fsSupported, isFullscreen, toggleFullscreen, exitFullscreen } =
    useFullscreen();
  const { chromeVisible, reveal, toggle, barHoverProps } = useAutoHideChrome({
    pinned: showControls,
  });

  const saveTimerRef = useRef<number | null>(null);
  const stageRef = useRef<HTMLDivElement | null>(null);
  const webtoonRefs = useRef<Map<number, HTMLDivElement>>(new Map());
  const scrolledToInitialRef = useRef(false);
  const programmaticScrollUntilRef = useRef<number>(0);
  const dirtyRef = useRef(false);
  const latestProgressRef = useRef<{ page: number; pct: number } | null>(null);
  const onSaveProgressRef = useRef(onSaveProgress);
  onSaveProgressRef.current = onSaveProgress;

  const flushProgress = useCallback(() => {
    if (saveTimerRef.current !== null) {
      window.clearTimeout(saveTimerRef.current);
      saveTimerRef.current = null;
    }
    if (dirtyRef.current && latestProgressRef.current) {
      dirtyRef.current = false;
      onSaveProgressRef.current(latestProgressRef.current.page, latestProgressRef.current.pct);
    }
  }, []);

  useEffect(() => {
    let cancelled = false;
    const savedStartIdx = resolveStartIndex(book.locator_value, targetPage);
    setLoading(true);
    setError(null);
    setPages([]);
    setCurrentIndex(savedStartIdx);
    scrolledToInitialRef.current = false;
    dirtyRef.current = false;
    latestProgressRef.current = null;

    void (async () => {
      try {
        const manifest = await api.getComicPages(book.id);
        if (cancelled) return;
        setPages(manifest.pages);
        setCurrentIndex(
          manifest.page_count > 0 ? Math.min(savedStartIdx, manifest.page_count - 1) : 0,
        );
        setLoading(false);
      } catch (err) {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : "Failed to load comic pages");
          setLoading(false);
        }
      }
    })();

    return () => {
      cancelled = true;
      flushProgress();
    };
  }, [book.id, book.locator_value, targetPage, flushProgress]);

  // Flush unsaved progress if the browser tab is hidden or navigated away
  useEffect(() => {
    const handleHide = () => flushProgress();
    const handleVisibility = () => {
      if (document.visibilityState === "hidden") flushProgress();
    };
    window.addEventListener("pagehide", handleHide);
    document.addEventListener("visibilitychange", handleVisibility);
    return () => {
      window.removeEventListener("pagehide", handleHide);
      document.removeEventListener("visibilitychange", handleVisibility);
    };
  }, [flushProgress]);

  // Prefetch next 3 pages in background for instant turns
  useEffect(() => {
    if (pages.length === 0) return;
    for (let offset = 1; offset <= 3; offset++) {
      const target = pages[currentIndex + offset];
      if (target) {
        const img = new Image();
        img.src = target.url;
      }
    }
  }, [pages, currentIndex]);

  const isDoubleWithSecond =
    settings.comic_layout === "double" && pages.length > 0 && currentIndex + 1 < pages.length;
  const visibleEndPage =
    pages.length > 0 ? Math.min(pages.length, currentIndex + (isDoubleWithSecond ? 2 : 1)) : 0;

  // Persist reading progress (1-based page number) with debounce + flush on exit
  useEffect(() => {
    if (pages.length === 0 || loading) return;
    const pageNum = currentIndex + 1;
    const pct = Math.round(((visibleEndPage / pages.length) * 100) * 10) / 10;
    latestProgressRef.current = { page: pageNum, pct };
    if (!dirtyRef.current) return;

    if (saveTimerRef.current !== null) {
      window.clearTimeout(saveTimerRef.current);
    }
    saveTimerRef.current = window.setTimeout(() => {
      saveTimerRef.current = null;
      dirtyRef.current = false;
      onSaveProgressRef.current(pageNum, pct);
    }, 400);
  }, [currentIndex, visibleEndPage, pages.length, loading]);

  const stepSize = settings.comic_layout === "double" ? 2 : 1;

  const goForward = useCallback(() => {
    dirtyRef.current = true;
    setCurrentIndex((idx) => Math.min(Math.max(0, pages.length - 1), idx + stepSize));
  }, [pages.length, stepSize]);

  const goBackward = useCallback(() => {
    dirtyRef.current = true;
    setCurrentIndex((idx) => Math.max(0, idx - stepSize));
  }, [stepSize]);

  // Keyboard navigation (respects RTL manga direction!)
  useEffect(() => {
    if (settings.comic_layout === "webtoon") return;
    function handleKeyDown(e: KeyboardEvent) {
      if (e.target instanceof HTMLInputElement || e.target instanceof HTMLTextAreaElement) return;
      if (e.key === "ArrowRight") {
        e.preventDefault();
        if (settings.comic_direction === "rtl") goBackward();
        else goForward();
      } else if (e.key === "ArrowLeft") {
        e.preventDefault();
        if (settings.comic_direction === "rtl") goForward();
        else goBackward();
      }
    }
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [settings.comic_layout, settings.comic_direction, goForward, goBackward]);

  // Webtoon scroll tracking & initial jump (accurate for any page height, including tall mobile pages)
  useEffect(() => {
    if (settings.comic_layout !== "webtoon" || pages.length === 0 || loading) return;
    const stage = stageRef.current;
    if (!stage) return;

    if (!scrolledToInitialRef.current && currentIndex > 0) {
      scrolledToInitialRef.current = true;
      programmaticScrollUntilRef.current = Date.now() + 600;
      const el = webtoonRefs.current.get(currentIndex);
      if (el) {
        el.scrollIntoView({ behavior: "instant", block: "start" });
      }
    }

    let rafId: number | null = null;
    const updateActivePageFromScroll = () => {
      rafId = null;
      if (Date.now() < programmaticScrollUntilRef.current) return;
      const stageRect = stage.getBoundingClientRect();
      // Reading focus line: 35% down from top of the scroll viewport
      const focusY = stageRect.top + stageRect.height * 0.35;
      let bestIdx = 0;
      let bestDist = Number.POSITIVE_INFINITY;

      for (let i = 0; i < pages.length; i++) {
        const node = webtoonRefs.current.get(i);
        if (!node) continue;
        const rect = node.getBoundingClientRect();
        if (rect.height <= 0) continue;
        if (rect.top <= focusY && rect.bottom >= focusY) {
          bestIdx = i;
          bestDist = 0;
          break;
        }
        const dist = rect.top > focusY ? rect.top - focusY : focusY - rect.bottom;
        if (dist < bestDist) {
          bestDist = dist;
          bestIdx = i;
        }
      }

      setCurrentIndex((prev) => {
        if (prev !== bestIdx) {
          dirtyRef.current = true;
          return bestIdx;
        }
        return prev;
      });
    };

    const onScroll = () => {
      if (rafId === null) {
        rafId = window.requestAnimationFrame(updateActivePageFromScroll);
      }
    };

    stage.addEventListener("scroll", onScroll, { passive: true });
    return () => {
      stage.removeEventListener("scroll", onScroll);
      if (rafId !== null) window.cancelAnimationFrame(rafId);
    };
  }, [settings.comic_layout, pages.length, loading]);

  const displayedPages: ComicPageInfo[] = (() => {
    if (pages.length === 0) return [];
    if (settings.comic_layout === "webtoon") return pages;
    if (settings.comic_layout === "double") {
      const first = pages[currentIndex];
      const second = pages[currentIndex + 1];
      const pair = second ? [first, second] : [first];
      return settings.comic_direction === "rtl" ? [...pair].reverse() : pair;
    }
    return [pages[currentIndex]];
  })();

  const percent = pages.length > 0 ? Math.round((visibleEndPage / pages.length) * 100) : 0;
  const pageRangeShort =
    pages.length === 0
      ? "—"
      : isDoubleWithSecond
        ? `${currentIndex + 1}–${visibleEndPage} / ${pages.length}`
        : `${currentIndex + 1} / ${pages.length}`;
  const pageRangeLabel =
    pages.length === 0
      ? "Loading pages…"
      : isDoubleWithSecond
        ? `Pages ${currentIndex + 1}–${visibleEndPage} of ${pages.length} (${percent}%)`
        : `Page ${currentIndex + 1} of ${pages.length} (${percent}%)`;

  return (
    <div className="foliate-shell">
      <div className="reader-progress-bar" style={{ width: `${percent}%` }} />
      <div className="chrome-reveal-top" onPointerEnter={reveal} />
      <div className="chrome-reveal-bottom" onPointerEnter={reveal} />

      <div
        className={`topbar reader-topbar ${chromeVisible ? "" : "chrome-hidden"}`}
        {...barHoverProps}
      >
        <div style={{ display: "flex", alignItems: "center", gap: "0.6rem", minWidth: 0 }}>
          <button
            type="button"
            className="btn"
            onClick={() => {
              flushProgress();
              void exitFullscreen();
              onBack();
            }}
          >
            ← Library
          </button>
          <span
            style={{
              fontWeight: 600,
              whiteSpace: "nowrap",
              overflow: "hidden",
              textOverflow: "ellipsis",
            }}
          >
            {book.title}
          </span>
        </div>

        <div className="nav-actions">
          {editions.length > 1 && onOpenBookById && (
            <select
              className="btn reader-version-select"
              aria-label="Switch comic version"
              title="Switch edition while staying on the same page"
              value={book.id}
              onChange={(e) => {
                const nextId = e.target.value;
                if (nextId && nextId !== book.id) {
                  flushProgress();
                  void onOpenBookById(nextId, currentIndex + 1);
                }
              }}
            >
              {editions.map((ed, idx) => {
                const baseLabel = ed.colorize_mode
                  ? getColorizeModeMeta(ed.colorize_mode).shortLabel
                  : "Original";
                const dupCount = editions.filter((o) => o.colorize_mode === ed.colorize_mode).length;
                const label = dupCount > 1 ? `${baseLabel} #${idx + 1}` : baseLabel;
                return (
                  <option key={ed.id} value={ed.id}>
                    {label}
                  </option>
                );
              })}
            </select>
          )}
          <span style={{ fontSize: "0.85rem", color: "var(--text-muted)", whiteSpace: "nowrap" }}>
            {pageRangeShort}
          </span>
          <button
            type="button"
            className={`btn ${showControls ? "btn-active" : ""}`}
            onClick={() => setShowControls((v) => !v)}
          >
            Layout
          </button>
          {fsSupported && (
            <button
              type="button"
              className={`btn ${isFullscreen ? "btn-active" : ""}`}
              onClick={() => void toggleFullscreen()}
              title="Toggle fullscreen (F)"
            >
              {isFullscreen ? "Exit Full" : "⛶"}
            </button>
          )}
        </div>
      </div>

      <div className="foliate-main">
        <div
          ref={stageRef}
          className={`comic-stage comic-layout-${settings.comic_layout} comic-fit-${settings.comic_fit}`}
        >
          {loading && <div className="foliate-overlay">Opening comic archive…</div>}
          {error && <div className="foliate-overlay error">{error}</div>}

          {!loading && !error && settings.comic_layout === "webtoon" && (
            <div className="comic-webtoon-strip" onClick={toggle}>
              {pages.map((p) => (
                <div
                  key={p.index}
                  data-page-index={p.index}
                  ref={(node) => {
                    if (node) webtoonRefs.current.set(p.index, node);
                    else webtoonRefs.current.delete(p.index);
                  }}
                  className="comic-webtoon-page"
                >
                  <img src={p.url} alt={`Page ${p.index + 1}`} loading="lazy" />
                </div>
              ))}
            </div>
          )}

          {!loading && !error && settings.comic_layout !== "webtoon" && (
            <div
              className={`comic-spread ${settings.comic_layout === "double" ? "comic-spread-double" : ""}`}
              onClick={(e) => {
                const rect = e.currentTarget.getBoundingClientRect();
                const relX = (e.clientX - rect.left) / rect.width;
                if (relX >= 0.33 && relX <= 0.67) {
                  toggle();
                  return;
                }
                const clickedLeft = relX < 0.33;
                if (settings.comic_direction === "rtl") {
                  if (clickedLeft) goForward();
                  else goBackward();
                } else {
                  if (clickedLeft) goBackward();
                  else goForward();
                }
              }}
            >
              {displayedPages.map((p) => (
                <img
                  key={p.index}
                  src={p.url}
                  alt={`Page ${p.index + 1}`}
                  className="comic-page-img"
                />
              ))}
            </div>
          )}
        </div>

        {showControls && (
          <div
            className="reader-sheet-backdrop"
            onClick={() => setShowControls(false)}
          />
        )}
        {showControls && (
          <aside className="reader-controls-drawer" aria-label="Comic layout controls">
            <div
              style={{
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
                marginBottom: "1rem",
              }}
            >
              <strong>Comic Layout</strong>
              <button type="button" className="btn" onClick={() => setShowControls(false)}>
                ✕
              </button>
            </div>

            <div className="control-group">
              <label>Mode</label>
              <div className="segmented">
                {LAYOUTS.map((l) => (
                  <button
                    key={l.value}
                    type="button"
                    className={`btn ${settings.comic_layout === l.value ? "btn-active" : ""}`}
                    onClick={() => onSettingsChange({ ...settings, comic_layout: l.value })}
                  >
                    {l.label}
                  </button>
                ))}
              </div>
            </div>

            <div className="control-group">
              <label>Reading Direction</label>
              <div className="segmented">
                {DIRECTIONS.map((d) => (
                  <button
                    key={d.value}
                    type="button"
                    className={`btn ${settings.comic_direction === d.value ? "btn-active" : ""}`}
                    onClick={() => onSettingsChange({ ...settings, comic_direction: d.value })}
                  >
                    {d.label}
                  </button>
                ))}
              </div>
            </div>

            <div className="control-group">
              <label>Image Scaling</label>
              <div className="segmented">
                {FITS.map((f) => (
                  <button
                    key={f.value}
                    type="button"
                    className={`btn ${settings.comic_fit === f.value ? "btn-active" : ""}`}
                    onClick={() => onSettingsChange({ ...settings, comic_fit: f.value })}
                  >
                    {f.label}
                  </button>
                ))}
              </div>
            </div>

            {colabAvailable && onColorizeBook && (
              <div className="control-group" style={{ marginTop: "1.25rem", paddingTop: "1rem", borderTop: "1px solid var(--border)" }}>
                <label>Colab GPU Colorization</label>
                {book.encoded_styles.length > 0 && (
                  <div className="encoded-styles-row" style={{ marginBottom: "0.55rem" }}>
                    <span className="encoded-styles-label">Encoded:</span>
                    {book.encoded_styles.map((variant) => (
                      <button
                        key={variant.mode}
                        type="button"
                        className={`style-chip style-chip-${variant.mode} ${
                          variant.book_id === book.id ? "style-chip-current" : ""
                        }`}
                        title={`Open ${variant.title}`}
                        onClick={() => {
                          if (onOpenBookById && variant.book_id !== book.id) {
                            setShowControls(false);
                            flushProgress();
                            void onOpenBookById(variant.book_id, currentIndex + 1);
                          }
                        }}
                      >
                        {getColorizeModeMeta(variant.mode).shortLabel}
                      </button>
                    ))}
                  </div>
                )}
                <p style={{ fontSize: "0.78rem", color: "var(--text-muted)", margin: "0 0 0.55rem" }}>
                  Choose a style and submit to queue colorization (no re-upload):
                </p>
                <form
                  className="colab-inline-form"
                  onSubmit={(e) => {
                    e.preventDefault();
                    setShowControls(false);
                    onColorizeBook(selectedColorizeMode, selectedGpuMode);
                  }}
                >
                  <select
                    className="btn colab-select"
                    aria-label="Colorization style"
                    value={selectedColorizeMode}
                    onChange={(e) => setSelectedColorizeMode(e.target.value as ColorizeMode)}
                  >
                    {COLORIZE_MODE_OPTIONS.map((opt) => {
                      const already = book.encoded_styles.some((v) => v.mode === opt.value);
                      return (
                        <option key={opt.value} value={opt.value}>
                          {already ? `✓ ${opt.label}` : opt.label} ({opt.speed})
                        </option>
                      );
                    })}
                  </select>
                  <select
                    className="btn colab-select"
                    aria-label="GPU policy"
                    value={selectedGpuMode}
                    onChange={(e) => setSelectedGpuMode(e.target.value as ColabGpuMode)}
                  >
                    <option value="t4_only">T4 direct</option>
                    <option value="l4_only">L4 only</option>
                    <option value="l4_t4">L4 → T4 fallback</option>
                  </select>
                  <button type="submit" className="btn btn-primary" style={{ width: "100%" }}>
                    Queue Colorize
                  </button>
                </form>
              </div>
            )}
          </aside>
        )}
      </div>

      <footer
        className={`foliate-footer reader-footer ${chromeVisible ? "" : "chrome-hidden"}`}
        {...barHoverProps}
      >
        <button
          type="button"
          className="btn"
          disabled={settings.comic_direction === "rtl" ? currentIndex >= pages.length - 1 : currentIndex <= 0}
          onClick={settings.comic_direction === "rtl" ? goForward : goBackward}
        >
          ← {settings.comic_direction === "rtl" ? "Next" : "Prev"}
        </button>

        <div className="foliate-scrubber">
          <div className="foliate-chapter-label">
            {pageRangeLabel}
          </div>
          <input
            type="range"
            min={0}
            max={Math.max(0, pages.length - 1)}
            step={1}
            value={currentIndex}
            onChange={(e) => {
              const idx = Number(e.target.value);
              dirtyRef.current = true;
              setCurrentIndex(idx);
              if (settings.comic_layout === "webtoon") {
                programmaticScrollUntilRef.current = Date.now() + 600;
                webtoonRefs.current.get(idx)?.scrollIntoView({ behavior: "smooth", block: "start" });
              }
            }}
            aria-label="Comic page slider"
          />
        </div>

        <button
          type="button"
          className="btn"
          disabled={settings.comic_direction === "rtl" ? currentIndex <= 0 : currentIndex >= pages.length - 1}
          onClick={settings.comic_direction === "rtl" ? goBackward : goForward}
        >
          {settings.comic_direction === "rtl" ? "Prev" : "Next"} →
        </button>
      </footer>
    </div>
  );
}
