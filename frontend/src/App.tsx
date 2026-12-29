import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api } from "./api";
import { buildUploadCheckItems, getColorizeModeMeta } from "./colorizeModes";
import { groupComicEditions } from "./comicEditions";
import { t } from "./i18n";
import { BookTrackerView } from "./components/BookTrackerView";
import { ColabView } from "./components/ColabView";
import { ComicReader } from "./components/ComicReader";
import { ComicsView } from "./components/ComicsView";
import { FoliateReader } from "./components/FoliateReader";
import { LibraryView } from "./components/LibraryView";
import { LoginView } from "./components/LoginView";
import { MarkdownReader } from "./components/MarkdownReader";
import { PdfReader } from "./components/PdfReader";
import { SettingsView } from "./components/SettingsView";
import type {
  AppSettings,
  AuthStatusResponse,
  BookSummary,
  ColabDirectoryInfo,
  ColabGpuMode,
  ColabJobSummary,
  ColabUsageResponse,
  ColorizeMode,
  HealthResponse,
  ReadingStatus,
  UploadQueueStatus,
} from "./types";

type ViewState = "library" | "comics" | "colab" | "tracker" | "reader" | "settings";

const FOLIATE_FORMATS = new Set(["epub", "mobi", "azw3", "fb2"]);
const COMIC_FORMATS = new Set(["cbz", "cbr", "cb7"]);

const DEFAULT_SETTINGS: AppSettings = {
  ui_language: "kn",
  theme: "sepia",
  theme_style: "aurora",
  font_family: "serif",
  font_size_px: 18,
  line_height: 1.7,
  max_width_px: 740,
  reading_mode: "paginated",
  comic_layout: "single",
  comic_direction: "ltr",
  comic_fit: "fit-height",
  library_view: "grid",
  completion_sound: "chime",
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
  const [booksUploadedOnly, setBooksUploadedOnly] = useState(false);

  const [comics, setComics] = useState<BookSummary[]>([]);
  const [loadingComics, setLoadingComics] = useState(true);
  const [comicSearchQuery, setComicSearchQuery] = useState("");
  const [comicStatusFilter, setComicStatusFilter] = useState<ReadingStatus | "">("");
  const [comicFormatFilter, setComicFormatFilter] = useState("comic");
  const [comicsUploadedOnly, setComicsUploadedOnly] = useState(false);

  const [uploadedFiles, setUploadedFiles] = useState<BookSummary[]>([]);
  const [uploadQueue, setUploadQueue] = useState<UploadQueueStatus>({
    active: false,
    total: 0,
    done: 0,
    skipped: 0,
    currentName: "",
  });
  const colabUploadQueueRef = useRef<
    {
      file: File;
      gpuMode: ColabGpuMode;
      colorizeMode: ColorizeMode;
      skipExisting: boolean;
    }[]
  >([]);
  const colabUploadCancelRequestedRef = useRef(false);
  const colabUploadDrainingRef = useRef(false);

  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const [activeBook, setActiveBook] = useState<BookSummary | null>(null);
  const [activeContent, setActiveContent] = useState<string>("");
  const [readerTargetPage, setReaderTargetPage] = useState<number | null>(null);

  const [jobs, setJobs] = useState<ColabJobSummary[]>([]);
  const [activeJobCount, setActiveJobCount] = useState(0);
  const [unreadJobCount, setUnreadJobCount] = useState(0);
  const [colabGpuMode, setColabGpuMode] = useState<ColabGpuMode>("t4_only");
  const [colorizeMode, setColorizeMode] = useState<ColorizeMode>("style");
  const [skipExistingUploads, setSkipExistingUploads] = useState(true);
  const [colabDirectories, setColabDirectories] = useState<ColabDirectoryInfo[]>([]);
  const [colabUsage, setColabUsage] = useState<ColabUsageResponse | null>(null);
  const [loadingColabUsage, setLoadingColabUsage] = useState(false);
  const [toast, setToast] = useState<{
    message: string;
    kind: "info" | "success" | "error";
    bookId?: string;
  } | null>(null);
  const prevJobStatusRef = useRef<Map<string, string>>(new Map());
  const jobSeenVersionRef = useRef(0);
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

  const lang = settings.ui_language ?? "kn";

  useEffect(() => {
    const style = settings.theme_style ?? "aurora";
    document.documentElement.setAttribute("data-theme", settings.theme);
    document.documentElement.setAttribute("data-theme-style", style);
    const metaTheme = document.querySelector('meta[name="theme-color"]');
    if (metaTheme) {
      const bg = getComputedStyle(document.documentElement).getPropertyValue("--bg").trim();
      if (bg) metaTheme.setAttribute("content", bg);
    }
  }, [settings.theme, settings.theme_style]);

  useEffect(() => {
    document.documentElement.lang = lang;
    document.title = t(lang, "brandDocumentTitle");
  }, [lang]);

  const loadLibrary = useCallback(
    async (q: string, status: ReadingStatus | "", format: string, uploadedOnly = false) => {
      setLoadingBooks(true);
      setError(null);
      try {
        const list = await api.listBooks({
          q,
          status,
          format: format || "books",
          source_type: uploadedOnly ? "uploaded" : "",
        });
        setBooks(list);
      } catch (err) {
        setError(err instanceof Error ? err.message : "Failed to load library");
      } finally {
        setLoadingBooks(false);
      }
    },
    [],
  );

  const loadComics = useCallback(
    async () => {
      setLoadingComics(true);
      setError(null);
      try {
        // Keep all editions available to the picker even when one edition matches a filter.
        const list = await api.listBooks({ format: "comic" });
        setComics(list);
      } catch (err) {
        setError(err instanceof Error ? err.message : "Failed to load comics");
      } finally {
        setLoadingComics(false);
      }
    },
    [],
  );

  const loadUploadedFiles = useCallback(async () => {
    try {
      const list = await api.listBooks({ source_type: "uploaded" });
      setUploadedFiles(list);
    } catch {
      // ignore transient errors
    }
  }, []);

  const loadColabDirectories = useCallback(async () => {
    try {
      const dirs = await api.listColabDirectories();
      setColabDirectories(dirs);
    } catch {
      // ignore transient directory fetch errors
    }
  }, []);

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

  const playConversionFinishedSound = useCallback(() => {
    try {
      const AudioContextClass = window.AudioContext ??
        (window as typeof window & { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
      if (!AudioContextClass) return;
      const context = new AudioContextClass();
      const now = context.currentTime;
      const sound = settings.completion_sound ?? "chime";
      if (sound === "off") {
        void context.close();
        return;
      }
      const patterns = {
        soft: [[0, 520]],
        bright: [[0, 1040]],
        chime: [[0, 660], [0.13, 880], [0.26, 1100]],
        double: [[0, 820], [0.22, 820]],
        off: [],
      } as const;
      for (const [offset, frequency] of patterns[sound]) {
        const oscillator = context.createOscillator();
        const gain = context.createGain();
        oscillator.type = "sine";
        oscillator.frequency.value = frequency;
        gain.gain.setValueAtTime(0.0001, now + offset);
        gain.gain.exponentialRampToValueAtTime(0.12, now + offset + 0.015);
        gain.gain.exponentialRampToValueAtTime(0.0001, now + offset + 0.11);
        oscillator.connect(gain);
        gain.connect(context.destination);
        oscillator.start(now + offset);
        oscillator.stop(now + offset + 0.12);
      }
      window.setTimeout(() => void context.close(), 600);
    } catch {
      // Audio can be unavailable until the browser receives a user gesture.
    }
  }, [settings.completion_sound]);

  const loadJobs = useCallback(async () => {
    try {
      const seenVersion = jobSeenVersionRef.current;
      const data = await api.listJobs();
      const prevMap = prevJobStatusRef.current;
      let anyCompleted = false;
      let completedCount = 0;

      for (const job of data.jobs) {
        const prevStatus = prevMap.get(job.id);
        if (
          prevStatus &&
          prevStatus !== job.status &&
          (job.status === "completed" || job.status === "failed")
        ) {
          if (job.status === "completed") {
            anyCompleted = true;
            completedCount += 1;
            const msg = `Colab finished colorizing "${job.source_title}"`;
            showToast(msg, "success", job.output_book_id ?? undefined);
            if (
              typeof window !== "undefined" &&
              "Notification" in window &&
              window.Notification.permission === "granted" &&
              document.hidden
            ) {
              new window.Notification(`${t(lang, "brandName")} — Colab Ready`, { body: msg });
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
              new window.Notification(`${t(lang, "brandName")} — Colab Failed`, { body: msg });
            }
          }
        }
        prevMap.set(job.id, job.status);
      }

      if (completedCount > 0) playConversionFinishedSound();

      setJobs(data.jobs);
      setActiveJobCount(data.active_count);
      if (seenVersion === jobSeenVersionRef.current) setUnreadJobCount(data.unread_count);

      if (anyCompleted) {
        void loadLibrary(searchQuery, statusFilter, formatFilter, booksUploadedOnly);
        void loadComics();
        void loadUploadedFiles();
        void loadColabUsage(true);
      }
    } catch {
      // ignore transient polling errors
    }
  }, [
    booksUploadedOnly,
    comicFormatFilter,
    comicSearchQuery,
    comicStatusFilter,
    comicsUploadedOnly,
    formatFilter,
    lang,
    loadColabUsage,
    loadComics,
    loadLibrary,
    loadUploadedFiles,
    playConversionFinishedSound,
    searchQuery,
    showToast,
    statusFilter,
  ]);

  const bootstrap = useCallback(async () => {
    try {
      const [h, a] = await Promise.all([api.getHealth(), api.getAuthStatus()]);
      setHealth(h);
      setAuth(a);
      if (a.authenticated) {
        const s = await api.getSettings();
        setSettings(s);
        await Promise.all([
          loadLibrary("", "", "", false),
          loadComics(),
          loadUploadedFiles(),
          loadJobs(),
        ]);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to reach Pustaka Mane server");
      setLoadingBooks(false);
      setLoadingComics(false);
    }
  }, [loadComics, loadJobs, loadLibrary, loadUploadedFiles]);

  useEffect(() => {
    void bootstrap();
  }, [bootstrap]);

  // Adaptive polling for active Colab GPU jobs
  useEffect(() => {
    if (!auth?.authenticated) return;
    if (activeJobCount === 0 && view !== "colab") return;
    const intervalMs = activeJobCount > 0 ? 3000 : 12000;
    const id = window.setInterval(() => {
      void loadJobs();
    }, intervalMs);
    return () => window.clearInterval(id);
  }, [activeJobCount, auth?.authenticated, loadJobs, view]);

  useEffect(() => {
    if (!auth?.authenticated) return;
    const timer = window.setTimeout(() => {
      void loadLibrary(searchQuery, statusFilter, formatFilter, booksUploadedOnly);
    }, 150);
    return () => window.clearTimeout(timer);
  }, [auth?.authenticated, searchQuery, statusFilter, formatFilter, booksUploadedOnly, loadLibrary]);

  useEffect(() => {
    if (!auth?.authenticated) return;
    const timer = window.setTimeout(() => {
      void loadComics();
    }, 150);
    return () => window.clearTimeout(timer);
  }, [
    auth?.authenticated,
    loadComics,
  ]);

  async function handleLogin(password: string) {
    const res = await api.login(password);
    setAuth(res);
    const s = await api.getSettings();
    setSettings(s);
    await Promise.all([loadLibrary("", "", ""), loadComics()]);
  }

  async function handleLogout() {
    const res = await api.logout();
    setAuth(res);
    setBooks([]);
    setComics([]);
    setActiveBook(null);
    setView("library");
  }

  const handleSettingsChange = useCallback((next: AppSettings) => {
    setSettings(next);
    void api.updateSettings(next).catch((err) => {
      setError(err instanceof Error ? err.message : "Failed to save settings");
    });
  }, []);

  async function handleOpenBook(book: BookSummary, targetPage: number | null = null) {
    setError(null);
    setNotice(null);
    try {
      const fresh = await api.getBook(book.id);
      setReaderTargetPage(targetPage);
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

  async function filterAlreadyUploaded(
    rawFiles: File[],
  ): Promise<{ toUpload: File[]; skipped: string[] }> {
    if (!skipExistingUploads || rawFiles.length === 0) {
      return { toUpload: rawFiles, skipped: [] };
    }
    try {
      const items = await buildUploadCheckItems(rawFiles);
      const res = await api.checkUploadedFiles(items);
      const toUpload: File[] = [];
      const skipped: string[] = [];
      rawFiles.forEach((file, idx) => {
        const match = res.results[idx];
        if (match?.exists) {
          skipped.push(file.name);
        } else {
          toUpload.push(file);
        }
      });
      return { toUpload, skipped };
    } catch {
      return { toUpload: rawFiles, skipped: [] };
    }
  }

  async function handleUploadFiles(files: FileList | File[]) {
    setError(null);
    setNotice(null);
    const fileArr = Array.from(files);
    const { toUpload, skipped } = await filterAlreadyUploaded(fileArr);
    let uploaded = 0;
    let skippedCount = skipped.length;
    for (const file of toUpload) {
      try {
        const res = await api.uploadBook(file, { ignore_duplicates: skipExistingUploads });
        if (res.duplicateSkipped) {
          skippedCount += 1;
        } else {
          uploaded += 1;
        }
      } catch (err) {
        setError(err instanceof Error ? err.message : `Failed to upload ${file.name}`);
      }
    }
    if (uploaded > 0 || skippedCount > 0) {
      const parts: string[] = [];
      if (uploaded > 0) parts.push(`Added ${uploaded} item${uploaded === 1 ? "" : "s"}`);
      if (skippedCount > 0) {
        parts.push(`ignored ${skippedCount} already-uploaded file${skippedCount === 1 ? "" : "s"}`);
      }
      setNotice(`${parts.join(" · ")}.`);
      await Promise.all([
        loadLibrary(searchQuery, statusFilter, formatFilter, booksUploadedOnly),
        loadComics(),
        loadUploadedFiles(),
      ]);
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
      await Promise.all([
        loadLibrary(searchQuery, statusFilter, formatFilter, booksUploadedOnly),
        loadComics(),
        loadUploadedFiles(),
      ]);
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
      await Promise.all([
        loadLibrary(searchQuery, statusFilter, formatFilter, booksUploadedOnly),
        loadComics(),
        loadUploadedFiles(),
      ]);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to remove book");
    }
  }

  async function handleDeleteBooks(booksToDelete: BookSummary[]) {
    setError(null);
    setNotice(null);
    try {
      await api.deleteBooks(booksToDelete.map((book) => book.id));
      setNotice(`Removed ${booksToDelete.length} edition${booksToDelete.length === 1 ? "" : "s"}.`);
      await Promise.all([
        loadLibrary(searchQuery, statusFilter, formatFilter, booksUploadedOnly),
        loadComics(),
        loadUploadedFiles(),
      ]);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to remove editions");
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

  async function drainColabUploadQueue() {
    if (colabUploadDrainingRef.current) return;
    colabUploadDrainingRef.current = true;
    let totalQueued = 0;
    let totalSkipped = 0;
    let doneCount = 0;
    try {
      while (colabUploadQueueRef.current.length > 0) {
        const nextItem = colabUploadQueueRef.current.shift()!;
        const remaining = colabUploadQueueRef.current.length;
        const total = doneCount + 1 + remaining;
        setUploadQueue({
          active: true,
          total,
          done: doneCount,
          skipped: totalSkipped,
          currentName: nextItem.file.name,
        });

        let shouldUpload = true;
        if (nextItem.skipExisting) {
          try {
            const checkItems = await buildUploadCheckItems([nextItem.file]);
            const checkRes = await api.checkUploadedFiles(checkItems);
            if (checkRes.results[0]?.exists) {
              shouldUpload = false;
              totalSkipped += 1;
            }
          } catch {
            // fallback to server-side duplicate check
          }
        }

        if (shouldUpload && !colabUploadCancelRequestedRef.current) {
          try {
            const job = await api.uploadForColab(nextItem.file, {
              ...gpuModeToOpts(nextItem.gpuMode),
              colorize_mode: nextItem.colorizeMode,
              ignore_duplicates: nextItem.skipExisting,
            });
            if (colabUploadCancelRequestedRef.current) {
              await api.cancelJob(job.id);
            } else {
              totalQueued += 1;
            }
            await loadJobs();
          } catch (err) {
            const msg =
              err instanceof Error ? err.message : `Failed to queue ${nextItem.file.name} for Colab`;
            if (nextItem.skipExisting && msg.toLowerCase().includes("already uploaded")) {
              totalSkipped += 1;
            } else {
              setError(msg);
            }
          }
        }
        doneCount += 1;
        setUploadQueue({
          active: colabUploadQueueRef.current.length > 0,
          total: doneCount + colabUploadQueueRef.current.length,
          done: doneCount,
          skipped: totalSkipped,
          currentName: colabUploadQueueRef.current[0]?.file.name ?? "",
        });
      }

      if (totalQueued > 0) {
        const skipNote = totalSkipped > 0 ? ` (${totalSkipped} already-uploaded ignored)` : "";
        showToast(
          `Queued ${totalQueued} comic${totalQueued === 1 ? "" : "s"} for sequential Colab processing${skipNote}.`,
          "info",
        );
        await Promise.all([
          loadComics(),
          loadUploadedFiles(),
          loadJobs(),
        ]);
      } else if (totalSkipped > 0) {
        const msg = `Ignored ${totalSkipped} already-uploaded comic${totalSkipped === 1 ? "" : "s"}. Use Re-encode in Comics & Manga to encode with a new style.`;
        setNotice(msg);
        showToast(msg, "info");
      }
    } finally {
      colabUploadDrainingRef.current = false;
      setUploadQueue({ active: false, total: 0, done: 0, skipped: 0, currentName: "" });
    }
  }

  async function handleUploadForColab(
    files: FileList | File[],
    opts?: { gpuMode?: ColabGpuMode; colorizeMode?: ColorizeMode; skipExisting?: boolean },
  ) {
    colabUploadCancelRequestedRef.current = false;
    setError(null);
    setNotice(null);
    const fileArr = Array.from(files);
    if (!fileArr.length) return;

    const effGpu = opts?.gpuMode ?? colabGpuMode;
    const effColorize = opts?.colorizeMode ?? colorizeMode;
    const effSkip = opts?.skipExisting ?? skipExistingUploads;

    for (const file of fileArr) {
      colabUploadQueueRef.current.push({
        file,
        gpuMode: effGpu,
        colorizeMode: effColorize,
        skipExisting: effSkip,
      });
    }
    setView("colab");
    void drainColabUploadQueue();
  }

  async function handleColorizeBook(
    book: BookSummary,
    modeOverride?: ColorizeMode,
    gpuOverride?: ColabGpuMode,
  ) {
    setError(null);
    const effMode = modeOverride ?? colorizeMode;
    const effGpu = gpuOverride ?? colabGpuMode;
    try {
      await api.startColabBookJob(book.id, {
        ...gpuModeToOpts(effGpu),
        colorize_mode: effMode,
      });
      showToast(
        `Queued "${book.title}" for Colab ${gpuModeLabel(effGpu)} [${getColorizeModeMeta(effMode).label}].`,
        "info",
      );
      setView("colab");
      await loadJobs();
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Failed to start Colab job";
      setError(msg);
      showToast(msg, "error");
    }
  }

  async function handleColorizeSeries(bookIds: string[], mode: ColorizeMode, gpu: ColabGpuMode) {
    setError(null);
    try {
      const jobs = await api.startColabBookBatch(bookIds, {
        ...gpuModeToOpts(gpu), colorize_mode: mode,
      });
      showToast(`Queued ${jobs.length} series volumes on ${gpuModeLabel(gpu)} [${getColorizeModeMeta(mode).label}].`, "info");
      setView("colab");
      await loadJobs();
    } catch (err) {
      const message = err instanceof Error ? err.message : "Failed to queue series";
      setError(message);
      showToast(message, "error");
    }
  }

  async function handleReencodeJob(
    jobId: string,
    nextMode: ColorizeMode,
    gpuOverride?: ColabGpuMode,
  ) {
    const effGpu = gpuOverride ?? colabGpuMode;
    try {
      await api.reencodeJob(jobId, {
        ...gpuModeToOpts(effGpu),
        colorize_mode: nextMode,
      });
      showToast(
        `Queued re-encode on Colab ${gpuModeLabel(effGpu)} [${getColorizeModeMeta(nextMode).label}].`,
        "info",
      );
      await loadJobs();
    } catch (err) {
      showToast(err instanceof Error ? err.message : "Failed to re-encode job", "error");
    }
  }

  async function handleConvertDirectory(opts: {
    directory: string;
    recursive: boolean;
    colorize_mode: ColorizeMode;
    skip_already_encoded: boolean;
  }) {
    setError(null);
    try {
      const res = await api.startColabDirectoryJob({
        ...opts,
        ...gpuModeToOpts(colabGpuMode),
      });
      const modeLabel = getColorizeModeMeta(opts.colorize_mode).label;
      if (res.queued_count > 0) {
        showToast(
          `Queued ${res.queued_count} comic${res.queued_count === 1 ? "" : "s"} from folder [${modeLabel}]` +
            (res.skipped_count > 0 ? ` (${res.skipped_count} skipped)` : "") +
            ".",
          "info",
        );
        setView("colab");
        await Promise.all([
          loadComics(),
          loadJobs(),
        ]);
      } else {
        const msg = `No new comics to convert in "${res.directory}" (${res.skipped_count} skipped).`;
        setNotice(msg);
        showToast(msg, "info");
      }
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Failed to convert directory";
      setError(msg);
      showToast(msg, "error");
    }
  }

  async function handleRetryJob(
    jobId: string,
    mode: ColabGpuMode,
    nextColorizeMode?: ColorizeMode,
  ) {
    const effMode = nextColorizeMode ?? colorizeMode;
    try {
      await api.retryJob(jobId, { ...gpuModeToOpts(mode), colorize_mode: effMode });
      showToast(
        `Retrying job on Colab ${gpuModeLabel(mode)} [${getColorizeModeMeta(effMode).shortLabel}].`,
        "info",
      );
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

  async function handleCancelAllJobs() {
    colabUploadCancelRequestedRef.current = true;
    colabUploadQueueRef.current = [];
    try {
      let cancelledCount: number;
      try {
        cancelledCount = (await api.cancelAllJobs()).cancelled_count;
      } catch {
        // The deployed backend may still be finishing jobs on the previous worker version.
        const current = await api.listJobs(100);
        const active = current.jobs.filter((job) =>
          ["queued", "provisioning", "uploading", "running", "downloading"].includes(job.status),
        );
        await Promise.all(active.map((job) => api.cancelJob(job.id)));
        cancelledCount = active.length;
      }
      showToast(`Cancelled ${cancelledCount} Colab job${cancelledCount === 1 ? "" : "s"}.`, "info");
      await loadJobs();
    } catch (err) {
      showToast(err instanceof Error ? err.message : "Failed to cancel all jobs", "error");
    }
  }

  async function handleOpenBookById(bookId: string, targetPage?: number) {
    try {
      const fresh = await api.getBook(bookId);
      await handleOpenBook(fresh, targetPage ?? null);
    } catch (err) {
      showToast(err instanceof Error ? err.message : "Failed to open colorized comic", "error");
    }
  }

  const activeComicEditions = useMemo(() => {
    if (!activeBook || !COMIC_FORMATS.has(activeBook.format)) return [];
    const pool = comics.some((c) => c.id === activeBook.id) ? comics : [...comics, activeBook];
    const group = groupComicEditions(pool).find((g) =>
      g.editions.some((ed) => ed.id === activeBook.id),
    );
    return group ? group.editions : [activeBook];
  }, [activeBook, comics]);

  async function handleOpenColabPage() {
    setView("colab");
    void Promise.all([loadJobs(), loadColabUsage(false), loadUploadedFiles()]);
  }

  useEffect(() => {
    if (view !== "colab" || !auth?.authenticated) return;
    jobSeenVersionRef.current += 1;
    const seenVersion = jobSeenVersionRef.current;
    void api.markJobsSeen().then(() => {
      if (seenVersion !== jobSeenVersionRef.current) return;
      setUnreadJobCount(0);
      void loadJobs();
    }).catch(() => {});
  }, [auth?.authenticated, loadJobs, view]);

  if (auth && auth.auth_enabled && !auth.authenticated) {
    return (
      <div className="app-shell">
        <LoginView lang={lang} onLogin={handleLogin} />
      </div>
    );
  }

  return (
    <div className="app-shell">
      {view !== "reader" && (
        <header className="topbar">
          <div className="topbar-row">
            <button
              type="button"
              className="brand"
              onClick={() => {
                setView("library");
                void loadLibrary(searchQuery, statusFilter, formatFilter);
              }}
            >
              <img src="/icon.svg" alt="" />
              <span className="brand-wordmark">{t(lang, "brandName")}</span>
            </button>

            <div className="topbar-utils">
              {auth?.auth_enabled && (
                <button type="button" className="btn" onClick={() => void handleLogout()}>
                  {t(lang, "navLogout")}
                </button>
              )}
            </div>
          </div>

          <nav className="primary-nav" aria-label="Primary navigation">
            <button
              type="button"
              className={`nav-pill ${view === "library" ? "btn-active" : ""}`}
              onClick={() => {
                setView("library");
                void loadLibrary(searchQuery, statusFilter, formatFilter);
              }}
            >
              <svg className="nav-svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20" />
                <path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z" />
              </svg>
              <span>{t(lang, "navLibrary")}</span>
            </button>
            <button
              type="button"
              className={`nav-pill ${view === "comics" ? "btn-active" : ""}`}
              onClick={() => {
                setView("comics");
                void loadComics();
              }}
            >
              <svg className="nav-svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <rect x="3" y="3" width="8" height="8" rx="1" />
                <rect x="13" y="3" width="8" height="5" rx="1" />
                <rect x="13" y="10" width="8" height="11" rx="1" />
                <rect x="3" y="13" width="8" height="8" rx="1" />
              </svg>
              <span>{t(lang, "navComics")}</span>
            </button>
            <button
              type="button"
              className={`nav-pill ${view === "colab" ? "btn-active" : ""}`}
              onClick={() => void handleOpenColabPage()}
              style={{ position: "relative" }}
            >
              <svg className="nav-svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2" />
              </svg>
              <span>
                {activeJobCount > 0 ? `${t(lang, "navColabJobs")} (${activeJobCount})` : t(lang, "navColabJobs")}
              </span>
              {unreadJobCount > 0 && <span className="nav-badge">{unreadJobCount}</span>}
            </button>
            <button
              type="button"
              className={`nav-pill ${view === "tracker" ? "btn-active" : ""}`}
              onClick={() => setView("tracker")}
            >
              <svg className="nav-svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <path d="M9 11l3 3L22 4" />
                <path d="M21 12v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11" />
              </svg>
              <span>{t(lang, "navTracker")}</span>
            </button>
            <button
              type="button"
              className={`nav-pill ${view === "settings" ? "btn-active" : ""}`}
              onClick={() => setView("settings")}
            >
              <svg className="nav-svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <circle cx="12" cy="12" r="3" />
                <path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3h.1a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8v.1a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z" />
              </svg>
              <span>{t(lang, "navSettings")}</span>
            </button>
          </nav>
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
          uploadedOnly={booksUploadedOnly}
          onSearchChange={setSearchQuery}
          onStatusFilterChange={setStatusFilter}
          onFormatFilterChange={setFormatFilter}
          onUploadedOnlyChange={setBooksUploadedOnly}
          onToggleView={() =>
            handleSettingsChange({
              ...settings,
              library_view: settings.library_view === "grid" ? "list" : "grid",
            })
          }
          onOpenBook={(book) => void handleOpenBook(book)}
          onUploadFiles={handleUploadFiles}
          skipExistingUploads={skipExistingUploads}
          onSkipExistingUploadsChange={setSkipExistingUploads}
          onScan={handleScan}
          onDeleteBook={handleDeleteBook}
        />
      )}

      {view === "comics" && (
        <ComicsView
          comics={comics}
          settings={settings}
          loading={loadingComics}
          notice={notice}
          error={error}
          searchQuery={comicSearchQuery}
          statusFilter={comicStatusFilter}
          formatFilter={comicFormatFilter}
          uploadedOnly={comicsUploadedOnly}
          onSearchChange={setComicSearchQuery}
          onStatusFilterChange={setComicStatusFilter}
          onFormatFilterChange={setComicFormatFilter}
          onUploadedOnlyChange={setComicsUploadedOnly}
          onToggleView={() =>
            handleSettingsChange({
              ...settings,
              library_view: settings.library_view === "grid" ? "list" : "grid",
            })
          }
          onOpenBook={(book) => void handleOpenBook(book)}
          onUploadFiles={handleUploadFiles}
          onColorizeBook={handleColorizeBook}
          onColorizeSeries={handleColorizeSeries}
          colabAvailable={Boolean(health?.capabilities.colab_available)}
          colorizeMode={colorizeMode}
          gpuMode={colabGpuMode}
          skipExistingUploads={skipExistingUploads}
          onOpenColab={() => void handleOpenColabPage()}
          onScan={handleScan}
          onDeleteBook={handleDeleteBook}
          onDeleteBooks={handleDeleteBooks}
        />
      )}

      {view === "colab" && (
        <ColabView
          jobs={jobs}
          uploadedFiles={uploadedFiles}
          uploadQueue={uploadQueue}
          colabAvailable={Boolean(health?.capabilities.colab_available)}
          usage={colabUsage}
          loadingUsage={loadingColabUsage}
          notice={notice}
          error={error}
          onRefreshUsage={() => loadColabUsage(true)}
          onRefreshUploadedFiles={loadUploadedFiles}
          gpuMode={colabGpuMode}
          onGpuModeChange={setColabGpuMode}
          colorizeMode={colorizeMode}
          onColorizeModeChange={setColorizeMode}
          skipExistingUploads={skipExistingUploads}
          onSkipExistingUploadsChange={setSkipExistingUploads}
          directories={colabDirectories}
          onRefreshDirectories={loadColabDirectories}
          onConvertDirectory={handleConvertDirectory}
          onUploadForColab={handleUploadForColab}
          onCancelJob={handleCancelJob}
          onCancelAllJobs={handleCancelAllJobs}
          onRetryJob={handleRetryJob}
          onReencodeJob={handleReencodeJob}
          onColorizeBook={handleColorizeBook}
          onDeleteBook={handleDeleteBook}
          onOpenBookById={handleOpenBookById}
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
          editions={activeComicEditions}
          targetPage={readerTargetPage}
          settings={settings}
          colabAvailable={Boolean(health?.capabilities.colab_available)}
          gpuMode={colabGpuMode}
          onColorizeBook={(mode, gpu) => void handleColorizeBook(activeBook, mode, gpu)}
          onOpenBookById={handleOpenBookById}
          onSettingsChange={handleSettingsChange}
          onSaveProgress={handleSavePageProgress}
          onBack={() => {
            setReaderTargetPage(null);
            setView("comics");
            void loadComics();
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

      {view === "tracker" && <BookTrackerView lang={lang} />}

      {view === "settings" && (
        <SettingsView
          settings={settings}
          health={health}
          onChange={handleSettingsChange}
          onBack={() => setView("library")}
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
              {t(lang, "openBtn")}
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
