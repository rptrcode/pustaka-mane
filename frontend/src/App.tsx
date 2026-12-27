import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "./api";
import { BookTrackerView } from "./components/BookTrackerView";
import { ComicReader } from "./components/ComicReader";
import { FoliateReader } from "./components/FoliateReader";
import { JobsDrawer } from "./components/JobsDrawer";
import { LibraryView } from "./components/LibraryView";
import { LoginView } from "./components/LoginView";
import { MarkdownReader } from "./components/MarkdownReader";
import { PdfReader } from "./components/PdfReader";
import { SettingsView } from "./components/SettingsView";
import type {
  AppSettings,
  AuthStatusResponse,
  BookSummary,
  ColabGpuMode,
  ColabJobSummary,
  ColabUsageResponse,
  HealthResponse,
  ReadingStatus,
} from "./types";

type ViewState = "library" | "tracker" | "reader" | "settings";

const FOLIATE_FORMATS = new Set(["epub", "mobi", "azw3", "fb2"]);
const COMIC_FORMATS = new Set(["cbz", "cbr", "cb7"]);

const DEFAULT_SETTINGS: AppSettings = {
  theme: "sepia",
  font_family: "serif",
  font_size_px: 18,
  line_height: 1.7,
  max_width_px: 740,
  reading_mode: "paginated",
  comic_layout: "single",
  comic_direction: "ltr",
  comic_fit: "fit-height",
  library_view: "grid",
};

export function App() {
  const [view, setView] = useState<ViewState>("library");
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [auth, setAuth] = useState<AuthStatusResponse | null>(null);
  const [settings, setSettings] = useState<AppSettings>(DEFAULT_SETTINGS);
  const [books, setBooks] = useState<BookSummary[]>([]);
  const [loadingBooks, setLoadingBooks] = useState(true);
  const [searchQuery, setSearchQuery] = useState("");
  const [statusFilter, setStatusFilter] = useState<ReadingStatus | "">("");
  const [formatFilter, setFormatFilter] = useState("");
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const [activeBook, setActiveBook] = useState<BookSummary | null>(null);
  const [activeContent, setActiveContent] = useState<string>("");

  const [jobs, setJobs] = useState<ColabJobSummary[]>([]);
  const [activeJobCount, setActiveJobCount] = useState(0);
  const [unreadJobCount, setUnreadJobCount] = useState(0);
  const [showJobsDrawer, setShowJobsDrawer] = useState(false);
  const [colabGpuMode, setColabGpuMode] = useState<ColabGpuMode>("l4_only");
  const [colabUsage, setColabUsage] = useState<ColabUsageResponse | null>(null);
  const [loadingColabUsage, setLoadingColabUsage] = useState(false);
  const [toast, setToast] = useState<{
    message: string;
    kind: "info" | "success" | "error";
    bookId?: string;
  } | null>(null);
  const prevJobStatusRef = useRef<Map<string, string>>(new Map());
  const toastTimerRef = useRef<number | null>(null);

  const showToast = useCallback(
    (message: string, kind: "info" | "success" | "error" = "info", bookId?: string) => {
      setToast({ message, kind, bookId });
      if (toastTimerRef.current !== null) {
        window.clearTimeout(toastTimerRef.current);
      }
      toastTimerRef.current = window.setTimeout(() => {
        setToast(null);
      }, 7000);
    },
    [],
  );

  useEffect(() => {
    document.documentElement.setAttribute("data-theme", settings.theme);
  }, [settings.theme]);

  const loadLibrary = useCallback(
    async (q: string, status: ReadingStatus | "", format: string) => {
      setLoadingBooks(true);
      setError(null);
      try {
        const list = await api.listBooks({ q, status, format });
        setBooks(list);
      } catch (err) {
        setError(err instanceof Error ? err.message : "Failed to load library");
      } finally {
        setLoadingBooks(false);
      }
    },
    [],
  );

  const loadColabUsage = useCallback(async (refresh = false) => {
    setLoadingColabUsage(true);
    try {
      const info = await api.getColabUsage(refresh);
      setColabUsage(info);
    } catch {
      // ignore transient quota fetch errors
    } finally {
      setLoadingColabUsage(false);
    }
  }, []);

  const loadJobs = useCallback(async () => {
    try {
      const data = await api.listJobs();
      const prevMap = prevJobStatusRef.current;
      let anyCompleted = false;

      for (const job of data.jobs) {
        const prevStatus = prevMap.get(job.id);
        if (
          prevStatus &&
          prevStatus !== job.status &&
          (job.status === "completed" || job.status === "failed")
        ) {
          if (job.status === "completed") {
            anyCompleted = true;
            const msg = `Colab finished colorizing "${job.source_title}"`;
            showToast(msg, "success", job.output_book_id ?? undefined);
            if (
              typeof window !== "undefined" &&
              "Notification" in window &&
              window.Notification.permission === "granted" &&
              document.hidden
            ) {
              new window.Notification("Pustaka Mane — Colab Ready", { body: msg });
            }
          } else {
            const msg = `Colab job failed for "${job.source_title}": ${job.error_message || "Unknown error"}`;
            showToast(msg, "error");
            if (
              typeof window !== "undefined" &&
              "Notification" in window &&
              window.Notification.permission === "granted" &&
              document.hidden
            ) {
              new window.Notification("Pustaka Mane — Colab Failed", { body: msg });
            }
          }
        }
        prevMap.set(job.id, job.status);
      }

      setJobs(data.jobs);
      setActiveJobCount(data.active_count);
      setUnreadJobCount(data.unread_count);

      if (anyCompleted) {
        void loadLibrary(searchQuery, statusFilter, formatFilter);
        void loadColabUsage(true);
      }
    } catch {
      // ignore transient polling errors
    }
  }, [formatFilter, loadColabUsage, loadLibrary, searchQuery, showToast, statusFilter]);

  const bootstrap = useCallback(async () => {
    try {
      const [h, a] = await Promise.all([api.getHealth(), api.getAuthStatus()]);
      setHealth(h);
      setAuth(a);
      if (a.authenticated) {
        const s = await api.getSettings();
        setSettings(s);
        await Promise.all([loadLibrary("", "", ""), loadJobs()]);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to reach Pustaka Mane server");
      setLoadingBooks(false);
    }
  }, [loadJobs, loadLibrary]);

  useEffect(() => {
    void bootstrap();
  }, [bootstrap]);

  // Adaptive polling for active Colab GPU jobs
  useEffect(() => {
    if (!auth?.authenticated) return;
    if (activeJobCount === 0 && !showJobsDrawer) return;
    const intervalMs = activeJobCount > 0 ? 3000 : 12000;
    const id = window.setInterval(() => {
      void loadJobs();
    }, intervalMs);
    return () => window.clearInterval(id);
  }, [activeJobCount, auth?.authenticated, loadJobs, showJobsDrawer]);

  useEffect(() => {
    if (!auth?.authenticated) return;
    const timer = window.setTimeout(() => {
      void loadLibrary(searchQuery, statusFilter, formatFilter);
    }, 150);
    return () => window.clearTimeout(timer);
  }, [auth?.authenticated, searchQuery, statusFilter, formatFilter, loadLibrary]);

  async function handleLogin(password: string) {
    const res = await api.login(password);
    setAuth(res);
    const s = await api.getSettings();
    setSettings(s);
    await loadLibrary("", "", "");
  }

  async function handleLogout() {
    const res = await api.logout();
    setAuth(res);
    setBooks([]);
    setActiveBook(null);
    setView("library");
  }

  const handleSettingsChange = useCallback((next: AppSettings) => {
    setSettings(next);
    void api.updateSettings(next).catch((err) => {
      setError(err instanceof Error ? err.message : "Failed to save settings");
    });
  }, []);

  async function handleOpenBook(book: BookSummary) {
    setError(null);
    setNotice(null);
    try {
      const fresh = await api.getBook(book.id);
      if (
        FOLIATE_FORMATS.has(fresh.format) ||
        COMIC_FORMATS.has(fresh.format) ||
        fresh.format === "pdf"
      ) {
        setActiveBook(fresh);
        setActiveContent("");
        setView("reader");
      } else {
        const text = await api.getBookText(book.id);
        setActiveBook(fresh);
        setActiveContent(text);
        setView("reader");
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to open document");
    }
  }

  const handleSaveScrollProgress = useCallback(
    (scrollRatio: number, percent: number) => {
      if (!activeBook) return;
      void api
        .updateProgress(activeBook.id, {
          locator_type: "scroll",
          locator_value: scrollRatio.toFixed(4),
          progress_percent: percent,
        })
        .catch(() => {
          // ignore transient save errors
        });
    },
    [activeBook],
  );

  const handleSaveCfiProgress = useCallback(
    (cfi: string, percent: number) => {
      if (!activeBook) return;
      void api
        .updateProgress(activeBook.id, {
          locator_type: "cfi",
          locator_value: cfi,
          progress_percent: percent,
        })
        .catch(() => {
          // ignore transient save errors
        });
    },
    [activeBook],
  );

  const handleSavePageProgress = useCallback(
    (page: number, percent: number) => {
      if (!activeBook) return;
      void api
        .updateProgress(activeBook.id, {
          locator_type: "page",
          locator_value: String(page),
          progress_percent: percent,
        })
        .catch(() => {
          // ignore transient save errors
        });
    },
    [activeBook],
  );

  async function handleUploadFiles(files: FileList | File[]) {
    setError(null);
    setNotice(null);
    let uploaded = 0;
    for (const file of Array.from(files)) {
      try {
        await api.uploadBook(file);
        uploaded += 1;
      } catch (err) {
        setError(err instanceof Error ? err.message : `Failed to upload ${file.name}`);
      }
    }
    if (uploaded > 0) {
      setNotice(`Added ${uploaded} item${uploaded === 1 ? "" : "s"} to your library.`);
      await loadLibrary(searchQuery, statusFilter, formatFilter);
    }
  }

  async function handleScan() {
    setError(null);
    setNotice(null);
    try {
      const result = await api.scanLibrary();
      setNotice(
        `Scan complete: ${result.added} added, ${result.updated} updated, ${result.removed} removed (${result.total_books} total).`,
      );
      await loadLibrary(searchQuery, statusFilter, formatFilter);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Library scan failed");
    }
  }

  async function handleDeleteBook(book: BookSummary) {
    setError(null);
    setNotice(null);
    try {
      await api.deleteBook(book.id);
      setNotice(`Removed "${book.title}".`);
      await loadLibrary(searchQuery, statusFilter, formatFilter);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to remove book");
    }
  }

  function gpuModeToOpts(mode: ColabGpuMode): { gpu: string; allow_t4_fallback: boolean } {
    if (mode === "t4_only") return { gpu: "T4", allow_t4_fallback: false };
    if (mode === "l4_t4") return { gpu: "L4", allow_t4_fallback: true };
    return { gpu: "L4", allow_t4_fallback: false };
  }

  function gpuModeLabel(mode: ColabGpuMode): string {
    if (mode === "t4_only") return "T4";
    if (mode === "l4_t4") return "L4 → T4";
    return "L4";
  }

  async function handleUploadForColab(files: FileList | File[]) {
    setError(null);
    setNotice(null);
    const opts = gpuModeToOpts(colabGpuMode);
    let queued = 0;
    for (const file of Array.from(files)) {
      try {
        await api.uploadForColab(file, opts);
        queued += 1;
      } catch (err) {
        setError(err instanceof Error ? err.message : `Failed to queue ${file.name} for Colab`);
      }
    }
    if (queued > 0) {
      showToast(
        `Queued ${queued} comic${queued === 1 ? "" : "s"} for Colab ${gpuModeLabel(colabGpuMode)} colorization.`,
        "info",
      );
      setShowJobsDrawer(true);
      await Promise.all([loadLibrary(searchQuery, statusFilter, formatFilter), loadJobs()]);
    }
  }

  async function handleColorizeBook(book: BookSummary) {
    setError(null);
    try {
      await api.startColabBookJob(book.id, gpuModeToOpts(colabGpuMode));
      showToast(
        `Queued "${book.title}" for Colab ${gpuModeLabel(colabGpuMode)} colorization.`,
        "info",
      );
      setShowJobsDrawer(true);
      await loadJobs();
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Failed to start Colab job";
      setError(msg);
      showToast(msg, "error");
    }
  }

  async function handleRetryJob(jobId: string, mode: ColabGpuMode) {
    try {
      await api.retryJob(jobId, gpuModeToOpts(mode));
      showToast(`Retrying job on Colab ${gpuModeLabel(mode)}.`, "info");
      await loadJobs();
    } catch (err) {
      showToast(err instanceof Error ? err.message : "Failed to retry job", "error");
    }
  }

  async function handleCancelJob(jobId: string) {
    try {
      await api.cancelJob(jobId);
      await loadJobs();
    } catch (err) {
      showToast(err instanceof Error ? err.message : "Failed to cancel job", "error");
    }
  }

  async function handleOpenBookById(bookId: string) {
    try {
      const fresh = await api.getBook(bookId);
      await handleOpenBook(fresh);
    } catch (err) {
      showToast(err instanceof Error ? err.message : "Failed to open colorized comic", "error");
    }
  }

  async function handleOpenJobsDrawer() {
    setShowJobsDrawer(true);
    await Promise.all([loadJobs(), loadColabUsage(false)]);
    if (unreadJobCount > 0) {
      await api.markJobsSeen().catch(() => {});
      setUnreadJobCount(0);
    }
  }

  if (auth && auth.auth_enabled && !auth.authenticated) {
    return (
      <div className="app-shell">
        <LoginView onLogin={handleLogin} />
      </div>
    );
  }

  return (
    <div className="app-shell">
      {view !== "reader" && (
        <header className="topbar">
          <button
            type="button"
            className="brand"
            onClick={() => {
              setView("library");
              void loadLibrary(searchQuery, statusFilter, formatFilter);
            }}
          >
            <img src="/icon.svg" alt="" />
            <span>Pustaka Mane</span>
          </button>

          <div className="nav-actions">
            <button
              type="button"
              className={`btn ${showJobsDrawer ? "btn-active" : ""}`}
              onClick={() => void handleOpenJobsDrawer()}
              title="Colab GPU processing jobs & notifications"
              style={{ position: "relative" }}
            >
              {activeJobCount > 0 ? `Colab (${activeJobCount} running)` : "Colab Jobs"}
              {unreadJobCount > 0 && <span className="notif-dot">{unreadJobCount}</span>}
            </button>
            <button
              type="button"
              className={`btn ${view === "library" ? "btn-active" : ""}`}
              onClick={() => {
                setView("library");
                void loadLibrary(searchQuery, statusFilter, formatFilter);
              }}
            >
              Library
            </button>
            <button
              type="button"
              className={`btn ${view === "tracker" ? "btn-active" : ""}`}
              onClick={() => setView("tracker")}
            >
              Book Tracker
            </button>
            <button
              type="button"
              className={`btn ${view === "settings" ? "btn-active" : ""}`}
              onClick={() => setView("settings")}
            >
              Settings
            </button>
            {auth?.auth_enabled && (
              <button type="button" className="btn" onClick={() => void handleLogout()}>
                Logout
              </button>
            )}
          </div>
        </header>
      )}

      {view === "library" && (
        <LibraryView
          books={books}
          settings={settings}
          loading={loadingBooks}
          notice={notice}
          error={error}
          searchQuery={searchQuery}
          statusFilter={statusFilter}
          formatFilter={formatFilter}
          onSearchChange={setSearchQuery}
          onStatusFilterChange={setStatusFilter}
          onFormatFilterChange={setFormatFilter}
          onToggleView={() =>
            handleSettingsChange({
              ...settings,
              library_view: settings.library_view === "grid" ? "list" : "grid",
            })
          }
          onOpenBook={(book) => void handleOpenBook(book)}
          onUploadFiles={handleUploadFiles}
          onUploadForColab={handleUploadForColab}
          onColorizeBook={handleColorizeBook}
          colabAvailable={Boolean(health?.capabilities.colab_available)}
          colabDefaultGpu={health?.capabilities.colab_default_gpu ?? "L4"}
          onScan={handleScan}
          onDeleteBook={handleDeleteBook}
        />
      )}

      {view === "reader" && activeBook && FOLIATE_FORMATS.has(activeBook.format) && (
        <FoliateReader
          book={activeBook}
          settings={settings}
          onSettingsChange={handleSettingsChange}
          onSaveProgress={handleSaveCfiProgress}
          onBack={() => {
            setView("library");
            void loadLibrary(searchQuery, statusFilter, formatFilter);
          }}
        />
      )}

      {view === "reader" && activeBook && activeBook.format === "pdf" && (
        <PdfReader
          book={activeBook}
          onSaveProgress={handleSavePageProgress}
          onBack={() => {
            setView("library");
            void loadLibrary(searchQuery, statusFilter, formatFilter);
          }}
        />
      )}

      {view === "reader" && activeBook && COMIC_FORMATS.has(activeBook.format) && (
        <ComicReader
          book={activeBook}
          settings={settings}
          colabAvailable={Boolean(health?.capabilities.colab_available)}
          colabDefaultGpu={health?.capabilities.colab_default_gpu ?? "L4"}
          onColorizeBook={() => void handleColorizeBook(activeBook)}
          onSettingsChange={handleSettingsChange}
          onSaveProgress={handleSavePageProgress}
          onBack={() => {
            setView("library");
            void loadLibrary(searchQuery, statusFilter, formatFilter);
          }}
        />
      )}

      {view === "reader" &&
        activeBook &&
        !FOLIATE_FORMATS.has(activeBook.format) &&
        !COMIC_FORMATS.has(activeBook.format) &&
        activeBook.format !== "pdf" && (
          <MarkdownReader
            book={activeBook}
            content={activeContent}
            settings={settings}
            onSettingsChange={handleSettingsChange}
            onSaveProgress={handleSaveScrollProgress}
            onBack={() => {
              setView("library");
              void loadLibrary(searchQuery, statusFilter, formatFilter);
            }}
          />
        )}

      {view === "tracker" && <BookTrackerView />}

      {view === "settings" && (
        <SettingsView
          settings={settings}
          health={health}
          onChange={handleSettingsChange}
          onBack={() => setView("library")}
        />
      )}

      {showJobsDrawer && (
        <JobsDrawer
          jobs={jobs}
          colabAvailable={Boolean(health?.capabilities.colab_available)}
          usage={colabUsage}
          loadingUsage={loadingColabUsage}
          onRefreshUsage={() => loadColabUsage(true)}
          gpuMode={colabGpuMode}
          onGpuModeChange={setColabGpuMode}
          onClose={() => setShowJobsDrawer(false)}
          onUploadForColab={handleUploadForColab}
          onCancelJob={handleCancelJob}
          onRetryJob={handleRetryJob}
          onOpenBookById={handleOpenBookById}
        />
      )}

      {toast && (
        <div className={`toast toast-${toast.kind}`} role="status" aria-live="polite">
          <span>{toast.message}</span>
          {toast.bookId && (
            <button
              type="button"
              className="btn btn-primary"
              style={{ padding: "0.2rem 0.55rem", fontSize: "0.78rem" }}
              onClick={() => {
                const id = toast.bookId!;
                setToast(null);
                void handleOpenBookById(id);
              }}
            >
              Open
            </button>
          )}
          <button
            type="button"
            className="btn"
            style={{ padding: "0.15rem 0.45rem", fontSize: "0.75rem" }}
            onClick={() => setToast(null)}
          >
            ✕
          </button>
        </div>
      )}
    </div>
  );
}
