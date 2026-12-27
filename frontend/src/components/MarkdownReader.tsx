import { useEffect, useMemo, useRef, useState } from "react";
import DOMPurify from "dompurify";
import hljs from "highlight.js/lib/common";
import MarkdownIt from "markdown-it";
import { useAutoHideChrome } from "../hooks/useAutoHideChrome";
import { useFullscreen } from "../hooks/useFullscreen";
import type { AppSettings, BookSummary, FontFamily, ReaderTheme } from "../types";

interface MarkdownReaderProps {
  book: BookSummary;
  content: string;
  settings: AppSettings;
  onSettingsChange: (next: AppSettings) => void;
  onSaveProgress: (scrollRatio: number, percent: number) => void;
  onBack: () => void;
}

interface TocHeading {
  id: string;
  text: string;
  level: number;
}

const FRONTMATTER_RE = /^---\s*\r?\n[\s\S]*?\r?\n---\s*(?:\r?\n|$)/;

function stripFrontmatter(raw: string): string {
  return raw.replace(FRONTMATTER_RE, "");
}

function slugify(text: string): string {
  return (
    text
      .toLowerCase()
      .replace(/[^a-z0-9\s-]/g, "")
      .trim()
      .replace(/\s+/g, "-") || "section"
  );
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

export function MarkdownReader({
  book,
  content,
  settings,
  onSettingsChange,
  onSaveProgress,
  onBack,
}: MarkdownReaderProps) {
  const [showToc, setShowToc] = useState(false);
  const [showControls, setShowControls] = useState(false);
  const [percent, setPercent] = useState<number>(book.progress_percent || 0);
  const { isSupported: fsSupported, isFullscreen, toggleFullscreen, exitFullscreen } =
    useFullscreen();
  const { chromeVisible, reveal, toggle, barHoverProps } = useAutoHideChrome({
    pinned: showToc || showControls,
  });
  const bodyRef = useRef<HTMLDivElement | null>(null);
  const restoredRef = useRef(false);
  const saveTimerRef = useRef<number | null>(null);

  const { sanitizedHtml, headings, mermaidBlocks } = useMemo(() => {
    if (book.format === "txt") {
      return {
        sanitizedHtml: "",
        headings: [] as TocHeading[],
        mermaidBlocks: [] as string[],
      };
    }

    if (book.format === "mermaid") {
      return {
        sanitizedHtml: '<div class="mermaid-diagram" data-mermaid-index="0">Rendering diagram…</div>',
        headings: [] as TocHeading[],
        mermaidBlocks: [content.trim()],
      };
    }

    const body = stripFrontmatter(content);
    const diagrams: string[] = [];

    const md = new MarkdownIt({
      html: false,
      linkify: true,
      typographer: true,
      highlight(str: string, lang: string): string {
        if (lang && hljs.getLanguage(lang)) {
          try {
            return `<pre class="hljs"><code>${hljs.highlight(str, { language: lang }).value}</code></pre>`;
          } catch {
            // fall through to escaped plain code block
          }
        }
        return `<pre class="hljs"><code>${md.utils.escapeHtml(str)}</code></pre>`;
      },
    });

    const defaultFence = md.renderer.rules.fence;
    md.renderer.rules.fence = (tokens, idx, options, env, self) => {
      const token = tokens[idx];
      const info = token.info.trim().split(/\s+/)[0]?.toLowerCase() ?? "";
      if (info === "mermaid") {
        const diagramIdx = diagrams.length;
        diagrams.push(token.content.trim());
        return `<div class="mermaid-diagram" data-mermaid-index="${diagramIdx}">Rendering diagram…</div>\n`;
      }
      if (defaultFence) {
        return defaultFence(tokens, idx, options, env, self);
      }
      return self.renderToken(tokens, idx, options);
    };

    const rawHtml = md.render(body);
    const cleanHtml = DOMPurify.sanitize(rawHtml);

    // Inject stable heading IDs and extract TOC
    const parser = new DOMParser();
    const doc = parser.parseFromString(cleanHtml, "text/html");
    const seen = new Map<string, number>();
    const toc: TocHeading[] = [];

    doc.querySelectorAll("h1, h2, h3, h4").forEach((el) => {
      const text = (el.textContent || "").trim();
      if (!text) return;
      const base = slugify(text);
      const count = seen.get(base) || 0;
      seen.set(base, count + 1);
      const id = count === 0 ? base : `${base}-${count}`;
      el.setAttribute("id", id);
      toc.push({
        id,
        text,
        level: Number(el.tagName.slice(1)),
      });
    });

    return {
      sanitizedHtml: doc.body.innerHTML,
      headings: toc,
      mermaidBlocks: diagrams,
    };
  }, [book.format, content]);

  // Lazy-load and render Mermaid diagrams with active reader theme
  useEffect(() => {
    if (mermaidBlocks.length === 0 || !bodyRef.current) return;
    let cancelled = false;
    const container = bodyRef.current;

    const mermaidTheme =
      settings.theme === "dark" || settings.theme === "oled"
        ? "dark"
        : settings.theme === "sepia"
          ? "neutral"
          : "default";

    void (async () => {
      const { default: mermaid } = await import("mermaid");
      if (cancelled) return;

      mermaid.initialize({
        startOnLoad: false,
        securityLevel: "strict",
        theme: mermaidTheme,
      });

      const slots = container.querySelectorAll<HTMLElement>("[data-mermaid-index]");
      for (const slot of Array.from(slots)) {
        if (cancelled) return;
        const idx = Number(slot.dataset.mermaidIndex);
        const source = mermaidBlocks[idx];
        if (!source) continue;

        try {
          const renderId = `pm-mermaid-${book.id.slice(0, 8)}-${idx}-${Date.now()}`;
          const { svg, bindFunctions } = await mermaid.render(renderId, source);
          if (cancelled) return;
          slot.classList.remove("mermaid-error");
          slot.innerHTML = svg;
          bindFunctions?.(slot);
        } catch (err) {
          if (cancelled) return;
          slot.classList.add("mermaid-error");
          slot.textContent = "";
          const msg = document.createElement("div");
          msg.className = "mermaid-error-title";
          msg.textContent = `Mermaid render error: ${err instanceof Error ? err.message : "Invalid diagram syntax"}`;
          const pre = document.createElement("pre");
          const code = document.createElement("code");
          code.textContent = source;
          pre.appendChild(code);
          slot.appendChild(msg);
          slot.appendChild(pre);
        }
      }
    })();

    return () => {
      cancelled = true;
    };
  }, [book.id, mermaidBlocks, settings.theme]);

  // Restore saved scroll ratio on initial load
  useEffect(() => {
    if (restoredRef.current) return;
    restoredRef.current = true;
    const savedRatio = Number.parseFloat(book.locator_value);
    if (!Number.isNaN(savedRatio) && savedRatio > 0) {
      window.requestAnimationFrame(() => {
        const scrollable = document.documentElement.scrollHeight - window.innerHeight;
        if (scrollable > 0) {
          window.scrollTo({ top: Math.round(scrollable * savedRatio), behavior: "instant" });
        }
      });
    } else {
      window.scrollTo({ top: 0, behavior: "instant" });
    }
  }, [book.id, book.locator_value]);

  // Track scroll progress with debounce
  useEffect(() => {
    function handleScroll() {
      const scrollable = document.documentElement.scrollHeight - window.innerHeight;
      const ratio = scrollable > 0 ? Math.min(1, Math.max(0, window.scrollY / scrollable)) : 1;
      const pct = Math.round(ratio * 1000) / 10;
      setPercent(pct);

      if (saveTimerRef.current !== null) {
        window.clearTimeout(saveTimerRef.current);
      }
      saveTimerRef.current = window.setTimeout(() => {
        onSaveProgress(ratio, pct);
      }, 600);
    }

    window.addEventListener("scroll", handleScroll, { passive: true });
    return () => {
      window.removeEventListener("scroll", handleScroll);
      if (saveTimerRef.current !== null) {
        window.clearTimeout(saveTimerRef.current);
      }
    };
  }, [onSaveProgress]);

  function jumpToHeading(id: string) {
    const target = document.getElementById(id);
    if (target) {
      target.scrollIntoView({ behavior: "smooth", block: "start" });
      if (window.innerWidth <= 900) {
        setShowToc(false);
      }
    }
  }

  return (
    <>
      <div className="reader-progress-bar" style={{ width: `${percent}%` }} />
      <div className="chrome-reveal-top" onPointerEnter={reveal} />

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
          {headings.length > 0 && (
            <button
              type="button"
              className={`btn ${showToc ? "btn-active" : ""}`}
              onClick={() => setShowToc((v) => !v)}
            >
              TOC
            </button>
          )}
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

      <div className="reader-layout">
        {(showToc || showControls) && (
          <div
            className="reader-sheet-backdrop"
            onClick={() => {
              setShowToc(false);
              setShowControls(false);
            }}
          />
        )}
        {showToc && headings.length > 0 && (
          <aside className="reader-sidebar" aria-label="Table of contents">
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
              <strong>Contents</strong>
              <button type="button" className="btn" onClick={() => setShowToc(false)}>
                ✕
              </button>
            </div>
            <ul className="toc-list">
              {headings.map((h) => (
                <li
                  key={h.id}
                  className="toc-item"
                  style={{ paddingLeft: `${(h.level - 1) * 0.75}rem` }}
                >
                  <button type="button" onClick={() => jumpToHeading(h.id)}>
                    {h.text}
                  </button>
                </li>
              ))}
            </ul>
          </aside>
        )}

        <div
          className="reader-content-wrap"
          onClick={(e) => {
            const target = e.target as HTMLElement | null;
            if (target?.closest("a, button, input, summary, pre, code")) return;
            const sel = window.getSelection?.();
            if (sel && sel.toString().length > 0) return;
            toggle();
          }}
        >
          <article
            className={`reader-article font-${settings.font_family}`}
            style={{
              maxWidth: `${settings.max_width_px}px`,
              fontSize: `${settings.font_size_px}px`,
              lineHeight: settings.line_height,
            }}
          >
            <header className="reader-doc-header">
              <h1>{book.title}</h1>
              <p>
                {book.author ? `${book.author} · ` : ""}
                {book.word_count.toLocaleString()} words · ~{book.estimated_read_minutes} min read
              </p>
            </header>

            {book.format === "txt" ? (
              <pre className="txt-body">{content}</pre>
            ) : (
              <div
                ref={bodyRef}
                className="markdown-body"
                dangerouslySetInnerHTML={{ __html: sanitizedHtml }}
              />
            )}
          </article>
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
    </>
  );
}
