import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../api";
import { COLORIZE_MODE_OPTIONS, getColorizeModeMeta } from "../colorizeModes";
import { useAutoHideChrome } from "../hooks/useAutoHideChrome";
import { useFullscreen } from "../hooks/useFullscreen";
import type {
  AppSettings,
  BookSummary,
  ColorizeMode,
  ComicDirection,
  ComicFit,
  ComicLayout,
  ComicPageInfo,
} from "../types";

interface ComicReaderProps {
  book: BookSummary;
  settings: AppSettings;
  colabAvailable?: boolean;
  colabDefaultGpu?: string;
  onColorizeBook?: (mode?: ColorizeMode) => void;
  onOpenBookById?: (bookId: string) => Promise<void>;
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
  settings,
  colabAvailable = false,
  colabDefaultGpu = "L4",
  onColorizeBook,
  onOpenBookById,
  onSettingsChange,
  onSaveProgress,
  onBack,
}: ComicReaderProps) {
  const initialIndex = Math.max(0, (Number.parseInt(book.locator_value, 10) || 1) - 1);
  const [pages, setPages] = useState<ComicPageInfo[]>([]);
  const [currentIndex, setCurrentIndex] = useState<number>(initialIndex);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [showControls, setShowControls] = useState(false);
  const { isSupported: fsSupported, isFullscreen, toggleFullscreen, exitFullscreen } =
    useFullscreen();
  const { chromeVisible, reveal, toggle, barHoverProps } = useAutoHideChrome({
    pinned: showControls,
  });

  const saveTimerRef = useRef<number | null>(null);
  const webtoonRefs = useRef<Map<number, HTMLDivElement>>(new Map());
  const scrolledToInitialRef = useRef(false);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    scrolledToInitialRef.current = false;

    void (async () => {
      try {
        const manifest = await api.getComicPages(book.id);
        if (cancelled) return;
        setPages(manifest.pages);
        setCurrentIndex((idx) =>
          manifest.page_count > 0 ? Math.min(idx, manifest.page_count - 1) : 0,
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
      if (saveTimerRef.current !== null) {
        window.clearTimeout(saveTimerRef.current);
      }
    };
  }, [book.id]);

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

  // Persist reading progress (1-based page number)
  useEffect(() => {
    if (pages.length === 0) return;
    const pageNum = currentIndex + 1;
    const pct = Math.round(((pageNum / pages.length) * 100) * 10) / 10;
    if (saveTimerRef.current !== null) {
      window.clearTimeout(saveTimerRef.current);
    }
    saveTimerRef.current = window.setTimeout(() => {
      onSaveProgress(pageNum, pct);
    }, 500);
  }, [currentIndex, pages.length, onSaveProgress]);

  const stepSize = settings.comic_layout === "double" ? 2 : 1;

  const goForward = useCallback(() => {
    setCurrentIndex((idx) => Math.min(Math.max(0, pages.length - 1), idx + stepSize));
  }, [pages.length, stepSize]);

  const goBackward = useCallback(() => {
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

  // Webtoon scroll tracking & initial jump
  useEffect(() => {
    if (settings.comic_layout !== "webtoon" || pages.length === 0) return;

    if (!scrolledToInitialRef.current && currentIndex > 0) {
      scrolledToInitialRef.current = true;
      const el = webtoonRefs.current.get(currentIndex);
      if (el) {
        el.scrollIntoView({ behavior: "instant", block: "start" });
      }
    }

    const observer = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          if (entry.isIntersecting) {
            const idx = Number((entry.target as HTMLElement).dataset.pageIndex);
            if (!Number.isNaN(idx)) {
              setCurrentIndex(idx);
            }
          }
        }
      },
      { threshold: 0.45 },
    );

    webtoonRefs.current.forEach((node) => observer.observe(node));
    return () => observer.disconnect();
  }, [settings.comic_layout, pages.length]);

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

  const percent = pages.length > 0 ? Math.round(((currentIndex + 1) / pages.length) * 100) : 0;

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
          <span style={{ fontSize: "0.85rem", color: "var(--text-muted)" }}>
            {pages.length > 0 ? `${currentIndex + 1} / ${pages.length}` : "—"}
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
                <label>Colab GPU Colorization ({colabDefaultGpu})</label>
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
                            void onOpenBookById(variant.book_id);
                          }
                        }}
                      >
                        {getColorizeModeMeta(variant.mode).shortLabel}
                      </button>
                    ))}
                  </div>
                )}
                <p style={{ fontSize: "0.78rem", color: "var(--text-muted)", margin: "0 0 0.55rem" }}>
                  Re-encode from the original B&amp;W source in any richness stage (no re-upload):
                </p>
                <div className="segmented richness-segmented">
                  {COLORIZE_MODE_OPTIONS.map((opt) => {
                    const already = book.encoded_styles.some((v) => v.mode === opt.value);
                    return (
                      <button
                        key={opt.value}
                        type="button"
                        className={`btn ${already ? "btn-encoded-done" : ""}`}
                        style={{ padding: "0.28rem 0.45rem", fontSize: "0.78rem" }}
                        title={`${opt.label} (${opt.speed}) — ${opt.desc}`}
                        onClick={() => {
                          setShowControls(false);
                          onColorizeBook(opt.value);
                        }}
                      >
                        {already ? `✓ ${opt.shortLabel}` : opt.shortLabel}
                      </button>
                    );
                  })}
                </div>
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
            Page {currentIndex + 1} of {pages.length || "?"} ({percent}%)
          </div>
          <input
            type="range"
            min={0}
            max={Math.max(0, pages.length - 1)}
            step={1}
            value={currentIndex}
            onChange={(e) => {
              const idx = Number(e.target.value);
              setCurrentIndex(idx);
              if (settings.comic_layout === "webtoon") {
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
