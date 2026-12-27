import { useCallback, useEffect, useRef, useState } from "react";
import type { PDFDocumentProxy, RenderTask } from "pdfjs-dist";
import { useAutoHideChrome } from "../hooks/useAutoHideChrome";
import { useFullscreen } from "../hooks/useFullscreen";
import type { BookSummary } from "../types";

interface PdfReaderProps {
  book: BookSummary;
  onSaveProgress: (page: number, percent: number) => void;
  onBack: () => void;
}

interface PdfOutlineItem {
  title: string;
  pageNumber: number | null;
  items: PdfOutlineItem[];
}

type FitMode = "fit-width" | "fit-page" | "custom";

function OutlineTree({
  items,
  depth = 0,
  onJump,
}: {
  items: PdfOutlineItem[];
  depth?: number;
  onJump: (page: number) => void;
}) {
  return (
    <ul className="toc-list" style={{ marginTop: depth === 0 ? "0.75rem" : "0.2rem" }}>
      {items.map((item, idx) => (
        <li key={`${item.title}-${idx}`} className="toc-item">
          <button
            type="button"
            style={{ paddingLeft: `${0.45 + depth * 0.75}rem` }}
            disabled={item.pageNumber === null}
            onClick={() => {
              if (item.pageNumber !== null) onJump(item.pageNumber);
            }}
          >
            {item.title}
            {item.pageNumber !== null && (
              <span style={{ float: "right", color: "var(--text-muted)", fontSize: "0.78rem" }}>
                {item.pageNumber}
              </span>
            )}
          </button>
          {item.items.length > 0 && (
            <OutlineTree items={item.items} depth={depth + 1} onJump={onJump} />
          )}
        </li>
      ))}
    </ul>
  );
}

export function PdfReader({ book, onSaveProgress, onBack }: PdfReaderProps) {
  const initialPage = Math.max(1, Number.parseInt(book.locator_value, 10) || 1);
  const [pdfDoc, setPdfDoc] = useState<PDFDocumentProxy | null>(null);
  const [numPages, setNumPages] = useState<number>(book.page_count || 0);
  const [currentPage, setCurrentPage] = useState<number>(initialPage);
  const [fitMode, setFitMode] = useState<FitMode>("fit-width");
  const [zoom, setZoom] = useState<number>(1.0);
  const [outline, setOutline] = useState<PdfOutlineItem[]>([]);
  const [showOutline, setShowOutline] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const { isSupported: fsSupported, isFullscreen, toggleFullscreen, exitFullscreen } =
    useFullscreen();
  const { chromeVisible, reveal, toggle, barHoverProps } = useAutoHideChrome({
    pinned: showOutline,
  });

  const stageRef = useRef<HTMLDivElement | null>(null);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const textLayerRef = useRef<HTMLDivElement | null>(null);
  const renderTaskRef = useRef<RenderTask | null>(null);
  const saveTimerRef = useRef<number | null>(null);

  // Load PDF document via pdfjs-dist
  useEffect(() => {
    let cancelled = false;
    let loadingTask: { destroy: () => Promise<void> } | null = null;

    setLoading(true);
    setError(null);
    setOutline([]);

    void (async () => {
      try {
        const pdfjs = await import("pdfjs-dist");
        pdfjs.GlobalWorkerOptions.workerSrc = new URL(
          "pdfjs-dist/build/pdf.worker.min.mjs",
          import.meta.url,
        ).toString();

        const task = pdfjs.getDocument({
          url: `/api/books/${book.id}/file`,
          withCredentials: true,
        });
        loadingTask = task;
        const doc = await task.promise;
        if (cancelled) {
          await task.destroy();
          return;
        }

        setPdfDoc(doc);
        setNumPages(doc.numPages);
        setCurrentPage((p) => Math.min(Math.max(1, p), doc.numPages));

        // Resolve PDF outline if present
        const rawOutline = await doc.getOutline();
        if (!cancelled && rawOutline && rawOutline.length > 0) {
          const resolveNodes = async (
            nodes: Awaited<ReturnType<PDFDocumentProxy["getOutline"]>>,
          ): Promise<PdfOutlineItem[]> => {
            if (!nodes) return [];
            const out: PdfOutlineItem[] = [];
            for (const node of nodes) {
              let pageNumber: number | null = null;
              try {
                let dest = node.dest;
                if (typeof dest === "string") {
                  dest = await doc.getDestination(dest);
                }
                if (Array.isArray(dest) && dest[0]) {
                  const ref = dest[0];
                  if (typeof ref === "number") {
                    pageNumber = ref + 1;
                  } else {
                    pageNumber = (await doc.getPageIndex(ref)) + 1;
                  }
                }
              } catch {
                // ignore unresolvable outline destination
              }
              out.push({
                title: node.title || "Untitled",
                pageNumber,
                items: await resolveNodes(node.items),
              });
            }
            return out;
          };
          const resolved = await resolveNodes(rawOutline);
          if (!cancelled) setOutline(resolved);
        }

        if (!cancelled) setLoading(false);
      } catch (err) {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : "Failed to load PDF");
          setLoading(false);
        }
      }
    })();

    return () => {
      cancelled = true;
      if (saveTimerRef.current !== null) {
        window.clearTimeout(saveTimerRef.current);
      }
      if (loadingTask) {
        void loadingTask.destroy();
      }
    };
  }, [book.id]);

  // Render active page + selectable text layer
  const renderPage = useCallback(async () => {
    if (!pdfDoc || !canvasRef.current || !stageRef.current) return;

    if (renderTaskRef.current) {
      try {
        renderTaskRef.current.cancel();
      } catch {
        // ignore cancel error
      }
      renderTaskRef.current = null;
    }

    try {
      const page = await pdfDoc.getPage(currentPage);
      const baseViewport = page.getViewport({ scale: 1 });
      const stageRect = stageRef.current.getBoundingClientRect();
      const pad = window.innerWidth <= 640 ? 12 : 32;
      const availWidth = Math.max(260, stageRect.width - pad);
      const availHeight = Math.max(260, stageRect.height - pad);

      let scale = zoom;
      if (fitMode === "fit-width") {
        scale = availWidth / baseViewport.width;
      } else if (fitMode === "fit-page") {
        scale = Math.min(availWidth / baseViewport.width, availHeight / baseViewport.height);
      }

      const dpr = window.devicePixelRatio || 1;
      const cssViewport = page.getViewport({ scale });
      const renderViewport = page.getViewport({ scale: scale * dpr });

      const canvas = canvasRef.current;
      const ctx = canvas.getContext("2d");
      if (!ctx) return;

      canvas.width = Math.floor(renderViewport.width);
      canvas.height = Math.floor(renderViewport.height);
      canvas.style.width = `${Math.floor(cssViewport.width)}px`;
      canvas.style.height = `${Math.floor(cssViewport.height)}px`;

      const task = page.render({ canvas, canvasContext: ctx, viewport: renderViewport });
      renderTaskRef.current = task;
      await task.promise;
      renderTaskRef.current = null;

      // Render selectable text layer
      if (textLayerRef.current) {
        const textEl = textLayerRef.current;
        textEl.innerHTML = "";
        textEl.style.width = `${Math.floor(cssViewport.width)}px`;
        textEl.style.height = `${Math.floor(cssViewport.height)}px`;
        textEl.style.setProperty("--scale-factor", String(scale));

        const pdfjs = await import("pdfjs-dist");
        const textContent = await page.getTextContent();
        const textLayer = new pdfjs.TextLayer({
          textContentSource: textContent,
          container: textEl,
          viewport: cssViewport,
        });
        await textLayer.render();
      }
    } catch (err) {
      if (err instanceof Error && err.name === "RenderingCancelledException") {
        return;
      }
      setError(err instanceof Error ? err.message : "Failed to render PDF page");
    }
  }, [pdfDoc, currentPage, fitMode, zoom]);

  useEffect(() => {
    void renderPage();
  }, [renderPage]);

  // Re-render on window resize or fullscreen toggle for fit modes
  useEffect(() => {
    if (fitMode === "custom") return;
    const onResize = () => void renderPage();
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, [fitMode, isFullscreen, renderPage]);

  // Persist reading progress when page changes
  useEffect(() => {
    if (numPages <= 0) return;
    const pct = Math.round(((currentPage / numPages) * 100) * 10) / 10;
    if (saveTimerRef.current !== null) {
      window.clearTimeout(saveTimerRef.current);
    }
    saveTimerRef.current = window.setTimeout(() => {
      onSaveProgress(currentPage, pct);
    }, 500);
  }, [currentPage, numPages, onSaveProgress]);

  // Keyboard navigation
  useEffect(() => {
    function handleKeyDown(e: KeyboardEvent) {
      if (e.target instanceof HTMLInputElement || e.target instanceof HTMLTextAreaElement) return;
      if (e.key === "ArrowRight" || e.key === "PageDown") {
        e.preventDefault();
        setCurrentPage((p) => Math.min(numPages || 1, p + 1));
      } else if (e.key === "ArrowLeft" || e.key === "PageUp") {
        e.preventDefault();
        setCurrentPage((p) => Math.max(1, p - 1));
      }
    }
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [numPages]);

  const percent = numPages > 0 ? Math.round((currentPage / numPages) * 100) : 0;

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
          <button
            type="button"
            className={`btn ${fitMode === "fit-width" ? "btn-active" : ""}`}
            onClick={() => setFitMode("fit-width")}
          >
            Fit Width
          </button>
          <button
            type="button"
            className={`btn ${fitMode === "fit-page" ? "btn-active" : ""}`}
            onClick={() => setFitMode("fit-page")}
          >
            Fit Page
          </button>
          <button
            type="button"
            className="btn"
            onClick={() => {
              setFitMode("custom");
              setZoom((z) => Math.max(0.5, Math.round((z - 0.15) * 100) / 100));
            }}
            aria-label="Zoom out"
          >
            −
          </button>
          <button
            type="button"
            className="btn"
            onClick={() => {
              setFitMode("custom");
              setZoom((z) => Math.min(3.0, Math.round((z + 0.15) * 100) / 100));
            }}
            aria-label="Zoom in"
          >
            +
          </button>
          {outline.length > 0 && (
            <button
              type="button"
              className={`btn ${showOutline ? "btn-active" : ""}`}
              onClick={() => setShowOutline((v) => !v)}
            >
              Outline
            </button>
          )}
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
        {showOutline && outline.length > 0 && (
          <div
            className="reader-sheet-backdrop"
            onClick={() => setShowOutline(false)}
          />
        )}
        {showOutline && outline.length > 0 && (
          <aside className="reader-sidebar" aria-label="PDF Outline">
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
              <strong>Outline</strong>
              <button type="button" className="btn" onClick={() => setShowOutline(false)}>
                ✕
              </button>
            </div>
            <OutlineTree
              items={outline}
              onJump={(page) => {
                setCurrentPage(page);
                if (window.innerWidth <= 900) setShowOutline(false);
              }}
            />
          </aside>
        )}

        <div
          ref={stageRef}
          className="pdf-stage"
          onClick={(e) => {
            const target = e.target as HTMLElement | null;
            if (target?.closest("a, button, input")) return;
            const sel = window.getSelection?.();
            if (sel && sel.toString().length > 0) return;
            const rect = e.currentTarget.getBoundingClientRect();
            const relX = rect.width > 0 ? (e.clientX - rect.left) / rect.width : 0.5;
            if (relX < 0.22) {
              setCurrentPage((p) => Math.max(1, p - 1));
            } else if (relX > 0.78) {
              setCurrentPage((p) => (numPages > 0 ? Math.min(numPages, p + 1) : p));
            } else {
              toggle();
            }
          }}
        >
          {loading && <div className="foliate-overlay">Loading PDF…</div>}
          {error && <div className="foliate-overlay error">{error}</div>}
          <div className="pdf-page-frame">
            <canvas ref={canvasRef} className="pdf-canvas" />
            <div ref={textLayerRef} className="pdf-text-layer" />
          </div>
        </div>
      </div>

      <footer
        className={`foliate-footer reader-footer ${chromeVisible ? "" : "chrome-hidden"}`}
        {...barHoverProps}
      >
        <button
          type="button"
          className="btn"
          disabled={currentPage <= 1}
          onClick={() => setCurrentPage((p) => Math.max(1, p - 1))}
        >
          ← Prev
        </button>

        <div className="foliate-scrubber">
          <div className="foliate-chapter-label">
            Page {currentPage} of {numPages || "?"} ({percent}%)
          </div>
          <input
            type="range"
            min={1}
            max={Math.max(1, numPages)}
            step={1}
            value={currentPage}
            onChange={(e) => setCurrentPage(Number(e.target.value))}
            aria-label="PDF page slider"
          />
        </div>

        <button
          type="button"
          className="btn"
          disabled={numPages > 0 && currentPage >= numPages}
          onClick={() => setCurrentPage((p) => Math.min(numPages || 1, p + 1))}
        >
          Next →
        </button>
      </footer>
    </div>
  );
}
