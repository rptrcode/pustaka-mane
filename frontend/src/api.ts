import type {
  AppSettings,
  AuthStatusResponse,
  BookNote,
  BookNoteType,
  BookSummary,
  ColabDirectoryInfo,
  ColabDirectoryJobResponse,
  ColabJobSummary,
  ColabJobsListResponse,
  ColabUsageResponse,
  ColorizeMode,
  ComicPagesResponse,
  HealthResponse,
  ReadingProgressResponse,
  ReadingProgressUpdate,
  ScanResult,
  TrackedBook,
  TrackedBookPayload,
  TrackedBooksSummary,
  UploadCheckItem,
  UploadCheckResponse,
} from "./types";

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    credentials: "include",
    ...init,
  });
  if (!res.ok) {
    let message = `Request failed (${res.status})`;
    try {
      const data = (await res.json()) as { detail?: string };
      if (data.detail) message = data.detail;
    } catch {
      // ignore non-JSON error body
    }
    throw new Error(message);
  }
  if (res.status === 204) {
    return undefined as T;
  }
  return (await res.json()) as T;
}

export const api = {
  getHealth: () => request<HealthResponse>("/api/health"),

  getAuthStatus: () => request<AuthStatusResponse>("/api/auth/status"),

  login: (password: string) =>
    request<AuthStatusResponse>("/api/auth/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ password }),
    }),

  logout: () =>
    request<AuthStatusResponse>("/api/auth/logout", {
      method: "POST",
    }),

  getSettings: () => request<AppSettings>("/api/settings"),

  updateSettings: (settings: AppSettings) =>
    request<AppSettings>("/api/settings", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(settings),
    }),

  listBooks: (params?: { q?: string; status?: string; format?: string; source_type?: string }) => {
    const search = new URLSearchParams();
    if (params?.q) search.set("q", params.q);
    if (params?.status) search.set("status", params.status);
    if (params?.format) search.set("format", params.format);
    if (params?.source_type) search.set("source_type", params.source_type);
    const qs = search.toString();
    return request<BookSummary[]>(`/api/books${qs ? `?${qs}` : ""}`);
  },

  getBook: (id: string) => request<BookSummary>(`/api/books/${id}`),

  updateBookMetadata: (
    id: string,
    payload: { title?: string; series_name?: string; series_index?: number | null },
  ) =>
    request<BookSummary>(`/api/books/${id}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  getComicPages: (id: string) => request<ComicPagesResponse>(`/api/books/${id}/pages`),

  getBookText: async (id: string): Promise<string> => {
    const res = await fetch(`/api/books/${id}/file`, { credentials: "include" });
    if (!res.ok) {
      throw new Error(`Failed to load document (${res.status})`);
    }
    return res.text();
  },

  getBookFile: async (id: string, format: string): Promise<File> => {
    const res = await fetch(`/api/books/${id}/file`, { credentials: "include" });
    if (!res.ok) {
      throw new Error(`Failed to load book (${res.status})`);
    }
    const blob = await res.blob();
    return new File([blob], `book.${format}`, { type: blob.type });
  },

  checkUploadedFiles: (files: UploadCheckItem[]) =>
    request<UploadCheckResponse>("/api/books/check-uploaded", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ files }),
    }),

  uploadBook: async (
    file: File,
    opts?: { ignore_duplicates?: boolean },
  ): Promise<{ book: BookSummary; duplicateSkipped: boolean }> => {
    const form = new FormData();
    form.append("file", file);
    if (opts?.ignore_duplicates !== undefined) {
      form.append("ignore_duplicates", String(opts.ignore_duplicates));
    }
    const res = await fetch("/api/books/upload", {
      method: "POST",
      credentials: "include",
      body: form,
    });
    if (!res.ok) {
      let message = `Request failed (${res.status})`;
      try {
        const data = (await res.json()) as { detail?: string };
        if (data.detail) message = data.detail;
      } catch {
        // ignore non-JSON error body
      }
      throw new Error(message);
    }
    const book = (await res.json()) as BookSummary;
    const duplicateSkipped = res.headers.get("X-Pustaka-Duplicate") === "true";
    return { book, duplicateSkipped };
  },

  deleteBook: (id: string) =>
    request<void>(`/api/books/${id}`, {
      method: "DELETE",
    }),

  deleteBooks: (ids: string[]) => request<void>("/api/books/delete-batch", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(ids),
  }),

  scanLibrary: () =>
    request<ScanResult>("/api/library/scan", {
      method: "POST",
    }),

  updateProgress: (id: string, payload: ReadingProgressUpdate) =>
    request<ReadingProgressResponse>(`/api/books/${id}/progress`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  listJobs: (limit = 30) => request<ColabJobsListResponse>(`/api/jobs?limit=${limit}`),

  getColabUsage: (refresh = false) =>
    request<ColabUsageResponse>(`/api/jobs/colab/usage${refresh ? "?refresh=true" : ""}`),

  getJob: (jobId: string) => request<ColabJobSummary>(`/api/jobs/${jobId}`),

  uploadForColab: (
    file: File,
    opts?: {
      gpu?: string;
      allow_t4_fallback?: boolean;
      colorize_mode?: ColorizeMode;
      ignore_duplicates?: boolean;
    },
  ) => {
    const form = new FormData();
    form.append("file", file);
    form.append("job_type", "comic_colorize");
    if (opts?.gpu) form.append("gpu", opts.gpu);
    if (opts?.allow_t4_fallback !== undefined) {
      form.append("allow_t4_fallback", String(opts.allow_t4_fallback));
    }
    if (opts?.colorize_mode) {
      form.append("colorize_mode", opts.colorize_mode);
    }
    if (opts?.ignore_duplicates !== undefined) {
      form.append("ignore_duplicates", String(opts.ignore_duplicates));
    }
    return request<ColabJobSummary>("/api/jobs/colab/upload", {
      method: "POST",
      body: form,
    });
  },

  startColabBookJob: (
    bookId: string,
    opts?: { gpu?: string; allow_t4_fallback?: boolean; colorize_mode?: ColorizeMode },
  ) =>
    request<ColabJobSummary>(`/api/jobs/colab/books/${bookId}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        job_type: "comic_colorize",
        gpu: opts?.gpu,
        allow_t4_fallback: opts?.allow_t4_fallback,
        colorize_mode: opts?.colorize_mode ?? "style",
      }),
    }),

  startColabBookBatch: (
    bookIds: string[],
    opts: { gpu: string; allow_t4_fallback: boolean; colorize_mode: ColorizeMode },
  ) => request<ColabJobSummary[]>("/api/jobs/colab/books/batch", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ book_ids: bookIds, job_type: "comic_colorize", ...opts }),
  }),

  reencodeJob: (
    jobId: string,
    opts: { colorize_mode: ColorizeMode; gpu?: string; allow_t4_fallback?: boolean },
  ) =>
    request<ColabJobSummary>(`/api/jobs/${jobId}/reencode`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(opts),
    }),

  listColabDirectories: () => request<ColabDirectoryInfo[]>("/api/jobs/colab/directories"),

  startColabDirectoryJob: (payload: {
    directory: string;
    recursive?: boolean;
    colorize_mode: ColorizeMode;
    gpu?: string;
    allow_t4_fallback?: boolean;
    skip_already_encoded?: boolean;
  }) =>
    request<ColabDirectoryJobResponse>("/api/jobs/colab/directory", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  retryJob: (
    jobId: string,
    opts?: { gpu?: string; allow_t4_fallback?: boolean; colorize_mode?: ColorizeMode },
  ) =>
    request<ColabJobSummary>(`/api/jobs/${jobId}/retry`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        gpu: opts?.gpu,
        allow_t4_fallback: opts?.allow_t4_fallback,
        colorize_mode: opts?.colorize_mode,
      }),
    }),

  cancelJob: (jobId: string) =>
    request<ColabJobSummary>(`/api/jobs/${jobId}/cancel`, {
      method: "POST",
    }),

  cancelAllJobs: () => request<{ cancelled_count: number }>("/api/jobs/cancel-all", {
    method: "POST",
  }),

  markJobsSeen: () =>
    request<{ marked_seen: number }>("/api/jobs/mark-seen", {
      method: "POST",
    }),

  getTrackerSummary: () => request<TrackedBooksSummary>("/api/tracker/books/summary"),

  listTrackedBooks: (params?: {
    status?: string;
    format?: string;
    q?: string;
    lent_only?: boolean;
  }) => {
    const search = new URLSearchParams();
    if (params?.status) search.set("status", params.status);
    if (params?.format) search.set("format", params.format);
    if (params?.q) search.set("q", params.q);
    if (params?.lent_only) search.set("lent_only", "true");
    const qs = search.toString();
    return request<TrackedBook[]>(`/api/tracker/books${qs ? `?${qs}` : ""}`);
  },

  createTrackedBook: (payload: TrackedBookPayload) =>
    request<TrackedBook>("/api/tracker/books", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  updateTrackedBook: (bookId: string, payload: TrackedBookPayload) =>
    request<TrackedBook>(`/api/tracker/books/${bookId}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  deleteTrackedBook: (bookId: string) =>
    request<void>(`/api/tracker/books/${bookId}`, {
      method: "DELETE",
    }),

  addBookNote: (
    bookId: string,
    payload: { note_type: BookNoteType; page_number?: number | null; chapter?: string; content: string },
  ) =>
    request<BookNote>(`/api/tracker/books/${bookId}/notes`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  deleteBookNote: (bookId: string, noteId: string) =>
    request<void>(`/api/tracker/books/${bookId}/notes/${noteId}`, {
      method: "DELETE",
    }),
};
