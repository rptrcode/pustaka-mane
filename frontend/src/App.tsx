import { useCallback, useEffect, useState } from "react";
import { api } from "./api";
import { LibraryView } from "./components/LibraryView";
import { LoginView } from "./components/LoginView";
import { MarkdownReader } from "./components/MarkdownReader";
import { SettingsView } from "./components/SettingsView";
import type {
  AppSettings,
  AuthStatusResponse,
  BookSummary,
  HealthResponse,
  ReadingStatus,
} from "./types";

type ViewState = "library" | "reader" | "settings";

const DEFAULT_SETTINGS: AppSettings = {
  theme: "sepia",
  font_family: "serif",
  font_size_px: 18,
  line_height: 1.7,
  max_width_px: 740,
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
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const [activeBook, setActiveBook] = useState<BookSummary | null>(null);
  const [activeContent, setActiveContent] = useState<string>("");

  // Apply active theme to <html>
  useEffect(() => {
    document.documentElement.setAttribute("data-theme", settings.theme);
  }, [settings.theme]);

  const loadLibrary = useCallback(async (q: string, status: ReadingStatus | "") => {
    setLoadingBooks(true);
    setError(null);
    try {
      const list = await api.listBooks({ q, status });
      setBooks(list);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load library");
    } finally {
      setLoadingBooks(false);
    }
  }, []);

  const bootstrap = useCallback(async () => {
    try {
      const [h, a] = await Promise.all([api.getHealth(), api.getAuthStatus()]);
      setHealth(h);
      setAuth(a);
      if (a.authenticated) {
        const s = await api.getSettings();
        setSettings(s);
        await loadLibrary("", "");
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to reach Pustaka Mane server");
      setLoadingBooks(false);
    }
  }, [loadLibrary]);

  useEffect(() => {
    void bootstrap();
  }, [bootstrap]);

  useEffect(() => {
    if (!auth?.authenticated) return;
    const timer = window.setTimeout(() => {
      void loadLibrary(searchQuery, statusFilter);
    }, 150);
    return () => window.clearTimeout(timer);
  }, [auth?.authenticated, searchQuery, statusFilter, loadLibrary]);

  async function handleLogin(password: string) {
    const res = await api.login(password);
    setAuth(res);
    const s = await api.getSettings();
    setSettings(s);
    await loadLibrary("", "");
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
      const [fresh, text] = await Promise.all([api.getBook(book.id), api.getBookText(book.id)]);
      setActiveBook(fresh);
      setActiveContent(text);
      setView("reader");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to open document");
    }
  }

  const handleSaveProgress = useCallback(
    (scrollRatio: number, percent: number) => {
      if (!activeBook) return;
      void api
        .updateProgress(activeBook.id, {
          locator_type: "scroll",
          locator_value: scrollRatio.toFixed(4),
          progress_percent: percent,
        })
        .catch(() => {
          // ignore transient save errors while scrolling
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
      setNotice(`Added ${uploaded} document${uploaded === 1 ? "" : "s"} to your library.`);
      await loadLibrary(searchQuery, statusFilter);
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
      await loadLibrary(searchQuery, statusFilter);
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
      await loadLibrary(searchQuery, statusFilter);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to remove document");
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
              void loadLibrary(searchQuery, statusFilter);
            }}
          >
            <img src="/icon.svg" alt="" />
            <span>Pustaka Mane</span>
          </button>

          <div className="nav-actions">
            <button
              type="button"
              className={`btn ${view === "library" ? "btn-active" : ""}`}
              onClick={() => {
                setView("library");
                void loadLibrary(searchQuery, statusFilter);
              }}
            >
              Library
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
          onSearchChange={setSearchQuery}
          onStatusFilterChange={setStatusFilter}
          onToggleView={() =>
            handleSettingsChange({
              ...settings,
              library_view: settings.library_view === "grid" ? "list" : "grid",
            })
          }
          onOpenBook={(book) => void handleOpenBook(book)}
          onUploadFiles={handleUploadFiles}
          onScan={handleScan}
          onDeleteBook={handleDeleteBook}
        />
      )}

      {view === "reader" && activeBook && (
        <MarkdownReader
          book={activeBook}
          content={activeContent}
          settings={settings}
          onSettingsChange={handleSettingsChange}
          onSaveProgress={handleSaveProgress}
          onBack={() => {
            setView("library");
            void loadLibrary(searchQuery, statusFilter);
          }}
        />
      )}

      {view === "settings" && (
        <SettingsView
          settings={settings}
          health={health}
          onChange={handleSettingsChange}
          onBack={() => setView("library")}
        />
      )}
    </div>
  );
}
