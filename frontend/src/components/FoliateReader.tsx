import { useEffect, useRef, useState, type FormEvent } from "react";
import type {
  FoliateRelocateDetail,
  FoliateTocItem,
  FoliateViewElement,
} from "foliate-js/view.js";
import { api } from "../api";
import { useAutoHideChrome } from "../hooks/useAutoHideChrome";
import { useFullscreen } from "../hooks/useFullscreen";
import type { AppSettings, BookSummary, FontFamily, ReaderTheme, ReadingMode } from "../types";

interface FoliateReaderProps {
  book: BookSummary;
  settings: AppSettings;
  onSettingsChange: (next: AppSettings) => void;
  onSaveProgress: (cfi: string, percent: number) => void;
  onBack: () => void;
}

interface SearchHit {
  cfi: string;
  label: string;
  pre: string;
  match: string;
  post: string;
}

const THEMES: { value: ReaderTheme; label: string }[] = [
  { value: "light", label: "Light" },
  { value: "sepia", label: "Sepia" },
  { value: "dark", label: "Dark" },
  { value: "oled", label: "OLED" },
];

const FONTS: { value: FontFamily; label: string }[] = [
  { value: "serif", label: "Serif" },
  { value: "sans", label: "Sans" },
  { value: "mono", label: "Mono" },
];

const READING_MODES: { value: ReadingMode; label: string }[] = [
  { value: "paginated", label: "Paginated" },
  { value: "scrolled", label: "Scrolled" },
];

const THEME_PALETTES: Record<
  ReaderTheme,
  { bg: string; fg: string; link: string; scheme: "light" | "dark" }
> = {
  light: { bg: "#ffffff", fg: "#1e293b", link: "#2563eb", scheme: "light" },
  sepia: { bg: "#f8f3e8", fg: "#3b2f21", link: "#9a5b13", scheme: "light" },
  dark: { bg: "#16181d", fg: "#e5e9f0", link: "#60a5fa", scheme: "dark" },
  oled: { bg: "#000000", fg: "#e2e8f0", link: "#60a5fa", scheme: "dark" },
};

const FONT_STACKS: Record<FontFamily, string> = {
  serif: '"Iowan Old Style", "Palatino Linotype", "Book Antiqua", Georgia, serif',
  sans: 'system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif',
  mono: 'ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace',
};

function buildReaderCss(settings: AppSettings): string {
  const palette = THEME_PALETTES[settings.theme];
  const fontStack = FONT_STACKS[settings.font_family];
  return `
    html, body {
      color-scheme: ${palette.scheme};
      background-color: ${palette.bg} !important;
      color: ${palette.fg} !important;
      font-family: ${fontStack} !important;
      font-size: ${settings.font_size_px}px !important;
      line-height: ${settings.line_height} !important;
    }
    p, li, blockquote, dd, div {
      line-height: ${settings.line_height} !important;
    }
    a:link, a:visited {
      color: ${palette.link} !important;
    }
    img, svg {
      max-width: 100% !important;
      height: auto !important;
    }
    pre {
      white-space: pre-wrap !important;
    }
  `;
}

function TocTree({
  items,
  depth = 0,
  onSelect,
}: {
  items: FoliateTocItem[];
  depth?: number;
  onSelect: (href: string) => void;
}) {
  return (
    <ul className="toc-list" style={{ marginTop: depth === 0 ? "0.75rem" : "0.2rem" }}>
      {items.map((item, idx) => (
        <li key={`${item.href}-${idx}`} className="toc-item">
          <button
            type="button"
            style={{ paddingLeft: `${0.45 + depth * 0.75}rem` }}
            onClick={() => onSelect(item.href)}
          >
            {item.label}
          </button>
          {item.subitems && item.subitems.length > 0 && (
            <TocTree items={item.subitems} depth={depth + 1} onSelect={onSelect} />
          )}
        </li>
      ))}
    </ul>
  );
}

export function FoliateReader({
  book,
  settings,
  onSettingsChange,
  onSaveProgress,
  onBack,
}: FoliateReaderProps) {
  const mountRef = useRef<HTMLDivElement | null>(null);
  const viewRef = useRef<FoliateViewElement | null>(null);
  const saveTimerRef = useRef<number | null>(null);
  const settingsRef = useRef(settings);
  settingsRef.current = settings;

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [toc, setToc] = useState<FoliateTocItem[]>([]);
  const [chapterLabel, setChapterLabel] = useState<string>("");
  const [percent, setPercent] = useState<number>(book.progress_percent || 0);

  const [showToc, setShowToc] = useState(false);
  const [showSearch, setShowSearch] = useState(false);
  const [showControls, setShowControls] = useState(false);
  const { isSupported: fsSupported, isFullscreen, toggleFullscreen, exitFullscreen } =
    useFullscreen();
  const { chromeVisible, reveal, toggle, barHoverProps } = useAutoHideChrome({
    pinned: showToc || showSearch || showControls,
  });
  const toggleRef = useRef(toggle);
  toggleRef.current = toggle;

  const [searchQuery, setSearchQuery] = useState("");
  const [searching, setSearching] = useState(false);
  const [searchHits, setSearchHits] = useState<SearchHit[]>([]);

  // Open book in <foliate-view>
  useEffect(() => {
    let cancelled = false;
    let activeView: FoliateViewElement | null = null;

    setLoading(true);
    setError(null);
    setToc([]);
    setSearchHits([]);

    void (async () => {
      try {
        await import("foliate-js/view.js");
        const file = await api.getBookFile(book.id, book.format);
        if (cancelled || !mountRef.current) return;

        const view = document.createElement("foliate-view") as FoliateViewElement;
        view.style.width = "100%";
        view.style.height = "100%";
        view.style.display = "block";
        mountRef.current.innerHTML = "";
        mountRef.current.appendChild(view);
        activeView = view;
        viewRef.current = view;

        await view.open(file);
        if (cancelled) return;

        const applyCurrentAppearance = (s: AppSettings) => {
          view.renderer?.setAttribute("flow", s.reading_mode);
          view.renderer?.setAttribute("max-inline-size", `${s.max_width_px}px`);
          view.renderer?.setAttribute("gap", "6%");
          view.renderer?.setStyles?.(buildReaderCss(s));
        };

        applyCurrentAppearance(settingsRef.current);

        view.addEventListener("load", (ev: Event) => {
          applyCurrentAppearance(settingsRef.current);
          const doc = (ev as CustomEvent<{ doc?: Document }>).detail?.doc;
          if (doc) {
            doc.addEventListener("click", (clickEv) => {
              const target = clickEv.target as HTMLElement | null;
              if (target?.closest("a, button, input, summary")) return;
              const sel = doc.getSelection?.();
              if (sel && sel.toString().length > 0) return;

              if (settingsRef.current.reading_mode === "paginated") {
                const winWidth = doc.defaultView?.innerWidth || window.innerWidth;
                const relX = winWidth > 0 ? clickEv.clientX / winWidth : 0.5;
                if (relX < 0.22) {
                  void view.prev();
                  return;
                }
                if (relX > 0.78) {
                  void view.next();
                  return;
                }
              }
              toggleRef.current();
            });
          }
        });

        view.addEventListener("relocate", (ev: Event) => {
          const detail = (ev as CustomEvent<FoliateRelocateDetail>).detail;
          if (!detail) return;
          const pct = Math.round(((detail.fraction ?? 0) * 100) * 10) / 10;
          setPercent(pct);
          if (detail.tocItem?.label) {
            setChapterLabel(detail.tocItem.label);
          }
          if (detail.cfi) {
            const cfi = detail.cfi;
            if (saveTimerRef.current !== null) {
              window.clearTimeout(saveTimerRef.current);
            }
            saveTimerRef.current = window.setTimeout(() => {
              onSaveProgress(cfi, pct);
            }, 600);
          }
        });

        setToc(view.book?.toc ?? []);

        const lastLocation =
          book.locator_type === "cfi" && book.locator_value ? book.locator_value : undefined;
        await view.init({ lastLocation, showTextStart: !lastLocation });

        if (!cancelled) {
          setLoading(false);
        }
      } catch (err) {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : "Failed to open ebook");
          setLoading(false);
        }
      }
    })();

    return () => {
      cancelled = true;
      if (saveTimerRef.current !== null) {
        window.clearTimeout(saveTimerRef.current);
      }
      if (activeView) {
        try {
          activeView.close();
        } catch {
          // ignore cleanup errors
        }
        activeView.remove();
      }
      viewRef.current = null;
    };
  }, [book.id, book.format, book.locator_type, book.locator_value, onSaveProgress]);

  // Apply appearance & reading mode changes live
  useEffect(() => {
    const view = viewRef.current;
    if (!view?.renderer) return;
    view.renderer.setAttribute("flow", settings.reading_mode);
    view.renderer.setAttribute("max-inline-size", `${settings.max_width_px}px`);
    view.renderer.setStyles?.(buildReaderCss(settings));
  }, [settings]);

  // Keyboard navigation (Left / Right arrows)
  useEffect(() => {
    function handleKeyDown(e: KeyboardEvent) {
      if (e.target instanceof HTMLInputElement || e.target instanceof HTMLTextAreaElement) {
        return;
      }
      if (e.key === "ArrowRight") {
        e.preventDefault();
        void viewRef.current?.next();
      } else if (e.key === "ArrowLeft") {
        e.preventDefault();
        void viewRef.current?.prev();
      }
    }
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, []);

  async function handleSearch(e: FormEvent) {
    e.preventDefault();
    const view = viewRef.current;
    const q = searchQuery.trim();
    if (!view || !q) return;

    setSearching(true);
    setSearchHits([]);
    const collected: SearchHit[] = [];
    try {
      for await (const item of view.search({ query: q })) {
        if (item.subitems && item.subitems.length > 0) {
          for (const sub of item.subitems) {
            collected.push({
              cfi: sub.cfi,
              label: item.label || "",
              pre: sub.excerpt?.pre || "",
              match: sub.excerpt?.match || q,
              post: sub.excerpt?.post || "",
            });
            if (collected.length >= 60) break;
          }
        } else if (item.cfi) {
          collected.push({
            cfi: item.cfi,
            label: item.label || "",
            pre: item.excerpt?.pre || "",
            match: item.excerpt?.match || q,
            post: item.excerpt?.post || "",
          });
        }
        if (collected.length >= 60) break;
      }
      setSearchHits(collected);
    } catch {
      // ignore search cancellation/errors
    } finally {
      setSearching(false);
    }
  }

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
            {Math.round(percent)}%
          </span>
          {toc.length > 0 && (
            <button
              type="button"
              className={`btn ${showToc ? "btn-active" : ""}`}
              onClick={() => {
                setShowToc((v) => !v);
                setShowSearch(false);
              }}
            >
              TOC
            </button>
          )}
          <button
            type="button"
            className={`btn ${showSearch ? "btn-active" : ""}`}
            onClick={() => {
              setShowSearch((v) => !v);
              setShowToc(false);
            }}
          >
            Search
          </button>
          <button
            type="button"
            className={`btn ${showControls ? "btn-active" : ""}`}
            onClick={() => setShowControls((v) => !v)}
          >
            Aa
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
        {(showToc || showSearch || showControls) && (
          <div
            className="reader-sheet-backdrop"
            onClick={() => {
              setShowToc(false);
              setShowSearch(false);
              setShowControls(false);
            }}
          />
        )}
        {showToc && toc.length > 0 && (
          <aside className="reader-sidebar" aria-label="Table of contents">
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
              <strong>Contents</strong>
              <button type="button" className="btn" onClick={() => setShowToc(false)}>
                ✕
              </button>
            </div>
            <TocTree
              items={toc}
              onSelect={(href) => {
                void viewRef.current?.goTo(href);
                if (window.innerWidth <= 900) setShowToc(false);
              }}
            />
          </aside>
        )}

        {showSearch && (
          <aside className="reader-sidebar" aria-label="Search in book">
            <div
              style={{
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
                marginBottom: "0.75rem",
              }}
            >
              <strong>Search in Book</strong>
              <button
                type="button"
                className="btn"
                onClick={() => {
                  setShowSearch(false);
                  viewRef.current?.clearSearch();
                }}
              >
                ✕
              </button>
            </div>
            <form onSubmit={handleSearch} style={{ display: "flex", gap: "0.4rem" }}>
              <input
                type="search"
                className="search-input"
                style={{ minWidth: 0, flex: 1, padding: "0.4rem 0.6rem" }}
                placeholder="Find text..."
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                autoFocus
              />
              <button type="submit" className="btn btn-primary" disabled={searching}>
                Go
              </button>
            </form>
            <div style={{ marginTop: "0.75rem", fontSize: "0.82rem", color: "var(--text-muted)" }}>
              {searching
                ? "Searching..."
                : searchHits.length > 0
                  ? `${searchHits.length} result${searchHits.length === 1 ? "" : "s"}`
                  : searchQuery
                    ? "No matches yet."
                    : "Enter a word or phrase."}
            </div>
            <ul className="toc-list">
              {searchHits.map((hit, idx) => (
                <li key={`${hit.cfi}-${idx}`} className="toc-item">
                  <button
                    type="button"
                    onClick={() => {
                      void viewRef.current?.goTo(hit.cfi);
                      if (window.innerWidth <= 900) setShowSearch(false);
                    }}
                  >
                    {hit.label && (
                      <div style={{ fontSize: "0.75rem", color: "var(--text-muted)" }}>
                        {hit.label}
                      </div>
                    )}
                    <div>
                      {hit.pre}
                      <mark>{hit.match}</mark>
                      {hit.post}
                    </div>
                  </button>
                </li>
              ))}
            </ul>
          </aside>
        )}

        <div className="foliate-viewport-wrap">
          {loading && <div className="foliate-overlay">Opening {book.format.toUpperCase()}…</div>}
          {error && <div className="foliate-overlay error">{error}</div>}
          <div ref={mountRef} className="foliate-mount" />
        </div>

        {showControls && (
          <aside className="reader-controls-drawer" aria-label="Reader appearance controls">
            <div
              style={{
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
                marginBottom: "1rem",
              }}
            >
              <strong>Appearance</strong>
              <button type="button" className="btn" onClick={() => setShowControls(false)}>
                ✕
              </button>
            </div>

            <div className="control-group">
              <label>Reading Mode</label>
              <div className="segmented">
                {READING_MODES.map((m) => (
                  <button
                    key={m.value}
                    type="button"
                    className={`btn ${settings.reading_mode === m.value ? "btn-active" : ""}`}
                    onClick={() => onSettingsChange({ ...settings, reading_mode: m.value })}
                  >
                    {m.label}
                  </button>
                ))}
              </div>
            </div>

            <div className="control-group">
              <label>Theme</label>
              <div className="segmented">
                {THEMES.map((t) => (
                  <button
                    key={t.value}
                    type="button"
                    className={`btn ${settings.theme === t.value ? "btn-active" : ""}`}
                    onClick={() => onSettingsChange({ ...settings, theme: t.value })}
                  >
                    {t.label}
                  </button>
                ))}
              </div>
            </div>

            <div className="control-group">
              <label>Font</label>
              <div className="segmented">
                {FONTS.map((f) => (
                  <button
                    key={f.value}
                    type="button"
                    className={`btn ${settings.font_family === f.value ? "btn-active" : ""}`}
                    onClick={() => onSettingsChange({ ...settings, font_family: f.value })}
                  >
                    {f.label}
                  </button>
                ))}
              </div>
            </div>

            <div className="control-group">
              <label>
                <span>Font Size</span>
                <span>{settings.font_size_px}px</span>
              </label>
              <input
                type="range"
                min={12}
                max={32}
                step={1}
                style={{ width: "100%" }}
                value={settings.font_size_px}
                onChange={(e) =>
                  onSettingsChange({ ...settings, font_size_px: Number(e.target.value) })
                }
              />
            </div>

            <div className="control-group">
              <label>
                <span>Line Height</span>
                <span>{settings.line_height.toFixed(1)}</span>
              </label>
              <input
                type="range"
                min={1.2}
                max={2.4}
                step={0.1}
                style={{ width: "100%" }}
                value={settings.line_height}
                onChange={(e) =>
                  onSettingsChange({ ...settings, line_height: Number(e.target.value) })
                }
              />
            </div>

            <div className="control-group">
              <label>
                <span>Width</span>
                <span>{settings.max_width_px}px</span>
              </label>
              <input
                type="range"
                min={520}
                max={1200}
                step={20}
                style={{ width: "100%" }}
                value={settings.max_width_px}
                onChange={(e) =>
                  onSettingsChange({ ...settings, max_width_px: Number(e.target.value) })
                }
              />
            </div>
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
          onClick={() => void viewRef.current?.prev()}
          disabled={loading}
        >
          ← Prev
        </button>

        <div className="foliate-scrubber">
          <div className="foliate-chapter-label">{chapterLabel || book.title}</div>
          <input
            type="range"
            min={0}
            max={100}
            step={0.5}
            value={percent}
            onChange={(e) => {
              const nextPct = Number(e.target.value);
              setPercent(nextPct);
              void viewRef.current?.goToFraction(nextPct / 100);
            }}
            aria-label="Reading progress"
          />
        </div>

        <button
          type="button"
          className="btn"
          onClick={() => void viewRef.current?.next()}
          disabled={loading}
        >
          Next →
        </button>
      </footer>
    </div>
  );
}
