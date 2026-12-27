import type {
  AppSettings,
  AuthStatusResponse,
  BookNote,
  BookNoteType,
  BookSummary,
  ColabJobSummary,
  ColabJobsListResponse,
  ColabUsageResponse,
  ComicPagesResponse,
  HealthResponse,
  ReadingProgressResponse,
  ReadingProgressUpdate,
  ScanResult,
  TrackedBook,
  TrackedBookPayload,
  TrackedBooksSummary,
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

  listBooks: (params?: { q?: string; status?: string; format?: string }) => {
    const search = new URLSearchParams();
    if (params?.q) search.set("q", params.q);
    if (params?.status) search.set("status", params.status);
    if (params?.format) search.set("format", params.format);
    const qs = search.toString();
    return request<BookSummary[]>(`/api/books${qs ? `?${qs}` : ""}`);
  },

  getBook: (id: string) => request<BookSummary>(`/api/books/${id}`),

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

  uploadBook: (file: File) => {
    const form = new FormData();
    form.append("file", file);
    return request<BookSummary>("/api/books/upload", {
      method: "POST",
      body: form,
    });
  },

  deleteBook: (id: string) =>
    request<void>(`/api/books/${id}`, {
      method: "DELETE",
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
    opts?: { gpu?: string; allow_t4_fallback?: boolean; colorize_mode?: "style" | "fast" },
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
    return request<ColabJobSummary>("/api/jobs/colab/upload", {
      method: "POST",
      body: form,
    });
  },

  startColabBookJob: (
    bookId: string,
    opts?: { gpu?: string; allow_t4_fallback?: boolean; colorize_mode?: "style" | "fast" },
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

  retryJob: (
    jobId: string,
    opts?: { gpu?: string; allow_t4_fallback?: boolean; colorize_mode?: "style" | "fast" },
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
