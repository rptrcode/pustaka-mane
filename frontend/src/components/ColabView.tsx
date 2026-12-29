import { useEffect, useRef, useState } from "react";
import { COLORIZE_MODE_OPTIONS, getColorizeModeMeta } from "../colorizeModes";
import type {
  BookSummary,
  ColabDirectoryInfo,
  ColabGpuMode,
  ColabJobSummary,
  ColabUsageResponse,
  ColorizeMode,
  UploadQueueStatus,
} from "../types";

export interface ColabViewProps {
  jobs: ColabJobSummary[];
  uploadedFiles: BookSummary[];
  uploadQueue: UploadQueueStatus;
  colabAvailable: boolean;
  usage: ColabUsageResponse | null;
  loadingUsage: boolean;
  notice: string | null;
  error: string | null;
  onRefreshUsage: () => Promise<void>;
  onRefreshUploadedFiles: () => Promise<void>;
  gpuMode: ColabGpuMode;
  onGpuModeChange: (mode: ColabGpuMode) => void;
  colorizeMode: ColorizeMode;
  onColorizeModeChange: (mode: ColorizeMode) => void;
  skipExistingUploads: boolean;
  onSkipExistingUploadsChange: (next: boolean) => void;
  directories: ColabDirectoryInfo[];
  onRefreshDirectories: () => Promise<void>;
  onConvertDirectory: (opts: {
    directory: string;
    recursive: boolean;
    colorize_mode: ColorizeMode;
    skip_already_encoded: boolean;
  }) => Promise<void>;
  onUploadForColab: (
    files: FileList | File[],
    opts?: { gpuMode?: ColabGpuMode; colorizeMode?: ColorizeMode; skipExisting?: boolean },
  ) => Promise<void>;
  onCancelJob: (jobId: string) => Promise<void>;
  onCancelAllJobs: () => Promise<void>;
  onRetryJob: (jobId: string, mode: ColabGpuMode, colorizeMode: ColorizeMode) => Promise<void>;
  onReencodeJob: (jobId: string, colorizeMode: ColorizeMode, gpuMode: ColabGpuMode) => Promise<void>;
  onColorizeBook: (
    book: BookSummary,
    mode?: ColorizeMode,
    gpuMode?: ColabGpuMode,
  ) => Promise<void>;
  onDeleteBook: (book: BookSummary) => Promise<void>;
  onOpenBookById: (bookId: string) => Promise<void>;
}

const ACTIVE_STATUSES = new Set(["queued", "provisioning", "uploading", "running", "downloading"]);
const RUNNING_STATUSES = new Set(["provisioning", "uploading", "running", "downloading"]);
const COMIC_FORMATS = new Set(["cbz", "cbr", "cb7"]);

const GPU_MODE_OPTIONS: { value: ColabGpuMode; label: string }[] = [
  { value: "t4_only", label: "T4 direct" },
  { value: "l4_only", label: "L4 only (5 retries)" },
  { value: "l4_t4", label: "L4 → T4 fallback" },
];

function formatFileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(0)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function formatJobTime(iso: string): string {
  try {
    return new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  } catch {
    return "";
  }
}

function gpuBadgeLabel(job: ColabJobSummary): string {
  if (job.gpu_used) return `${job.gpu_used} GPU`;
  if (job.allow_t4_fallback && job.gpu_requested === "L4") return "L4 → T4";
  return `${job.gpu_requested} only`;
}

function inferGpuMode(job: ColabJobSummary): ColabGpuMode {
  if (job.gpu_requested === "T4") return "t4_only";
  if (job.allow_t4_fallback) return "l4_t4";
  return "l4_only";
}

function InPlaceConsole({ text }: { text: string }) {
  const preRef = useRef<HTMLPreElement | null>(null);
  useEffect(() => {
    if (preRef.current) {
      preRef.current.scrollTop = preRef.current.scrollHeight;
    }
  }, [text]);

  return (
    <pre ref={preRef} className="job-console">
      {text}
    </pre>
  );
}

export function ColabView({
  jobs,
  uploadedFiles,
  uploadQueue,
  colabAvailable,
  usage,
  loadingUsage,
  notice,
  error,
  onRefreshUsage,
  onRefreshUploadedFiles,
  gpuMode,
  onGpuModeChange,
  colorizeMode,
  onColorizeModeChange,
  skipExistingUploads,
  onSkipExistingUploadsChange,
  directories,
  onRefreshDirectories,
  onConvertDirectory,
  onUploadForColab,
  onCancelJob,
  onCancelAllJobs,
  onRetryJob,
  onReencodeJob,
  onColorizeBook,
  onDeleteBook,
  onOpenBookById,
}: ColabViewProps) {
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const [cancelAllBusy, setCancelAllBusy] = useState(false);
  const folderInputRef = useRef<HTMLInputElement | null>(null);

  const [activeTab, setActiveTab] = useState<"jobs" | "uploads">("jobs");
  const [sourceMode, setSourceMode] = useState<"files" | "directory">("files");
  const [stagedFiles, setStagedFiles] = useState<File[]>([]);
  const [composerOpen, setComposerOpen] = useState<boolean>(() =>
    typeof window !== "undefined" ? window.innerWidth >= 960 || jobs.length === 0 : true,
  );

  const [dirPath, setDirPath] = useState("");
  const [dirRecursive, setDirRecursive] = useState(true);
  const [dirSkipEncoded, setDirSkipEncoded] = useState(true);
  const [submittingDir, setSubmittingDir] = useState(false);

  const [consoleOverrides, setConsoleOverrides] = useState<Record<string, boolean>>({});
  const [copiedJobId, setCopiedJobId] = useState<string | null>(null);

  // Inline explicit-submit form state for Retry / Re-encode on job cards & uploaded files
  const [retryForm, setRetryForm] = useState<{
    jobId: string;
    gpu: ColabGpuMode;
    mode: ColorizeMode;
  } | null>(null);
  const [reencodeForm, setReencodeForm] = useState<{
    jobId: string;
    gpu: ColabGpuMode;
    mode: ColorizeMode;
  } | null>(null);
  const [uploadEncodeForm, setUploadEncodeForm] = useState<{
    bookId: string;
    gpu: ColabGpuMode;
    mode: ColorizeMode;
  } | null>(null);

  const [notifPermission, setNotifPermission] = useState<NotificationPermission | "unsupported">(
    typeof window !== "undefined" && "Notification" in window
      ? window.Notification.permission
      : "unsupported",
  );

  const runningCount = jobs.filter((j) => RUNNING_STATUSES.has(j.status)).length;
  const queuedCount = jobs.filter((j) => j.status === "queued").length;
  const activeRichness = getColorizeModeMeta(colorizeMode);

  useEffect(() => {
    if (!dirPath && directories.length > 0) {
      setDirPath(directories[0].path);
    }
  }, [directories, dirPath]);

  useEffect(() => {
    if (sourceMode === "directory") {
      void onRefreshDirectories();
    }
  }, [onRefreshDirectories, sourceMode]);

  async function requestDesktopNotifications() {
    if (typeof window === "undefined" || !("Notification" in window)) return;
    const result = await window.Notification.requestPermission();
    setNotifPermission(result);
  }

  function stageFiles(files: FileList | File[]) {
    const comicFiles = Array.from(files).filter((f) => /\.(cbz|cbr|cb7)$/i.test(f.name));
    if (!comicFiles.length) return;
    setStagedFiles((prev) => {
      const seen = new Set(prev.map((f) => `${f.name}:${f.size}:${f.lastModified}`));
      const next = [...prev];
      for (const f of comicFiles) {
        const key = `${f.name}:${f.size}:${f.lastModified}`;
        if (!seen.has(key)) {
          seen.add(key);
          next.push(f);
        }
      }
      return next;
    });
  }

  function removeStagedFile(index: number) {
    setStagedFiles((prev) => prev.filter((_, i) => i !== index));
  }

  async function handleSubmitStagedFiles() {
    if (!stagedFiles.length || !colabAvailable) return;
    const batch = [...stagedFiles];
    setStagedFiles([]);
    setActiveTab("jobs");
    await onUploadForColab(batch, {
      gpuMode,
      colorizeMode,
      skipExisting: skipExistingUploads,
    });
  }

  async function handleSubmitDirectory() {
    const cleaned = dirPath.trim();
    if (!cleaned || !colabAvailable) return;
    setSubmittingDir(true);
    try {
      await onConvertDirectory({
        directory: cleaned,
        recursive: dirRecursive,
        colorize_mode: colorizeMode,
        skip_already_encoded: dirSkipEncoded,
      });
      setActiveTab("jobs");
    } finally {
      setSubmittingDir(false);
    }
  }

  async function handleCopyLog(jobId: string, text: string) {
    try {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(text);
      } else {
        const ta = document.createElement("textarea");
        ta.value = text;
        ta.style.position = "fixed";
        ta.style.opacity = "0";
        document.body.appendChild(ta);
        ta.select();
        document.execCommand("copy");
        document.body.removeChild(ta);
      }
      setCopiedJobId(jobId);
      window.setTimeout(() => {
        setCopiedJobId((curr) => (curr === jobId ? null : curr));
      }, 2000);
    } catch {
      // ignore clipboard errors
    }
  }

  return (
    <main className="main-container colab-page">
      {notice && <div className="banner">{notice}</div>}
      {error && <div className="banner error">{error}</div>}

      <section className="colab-page-header">
        <div>
          <h1 className="colab-page-title">Colab GPU Processing</h1>
          <p className="colab-page-sub">
            {colabAvailable
              ? "Sequential queue · 1 Colab GPU session at a time · Organized by collection"
              : "Colab CLI unavailable on host"}
          </p>
        </div>

        <div className="colab-header-actions">
          {(runningCount > 0 || queuedCount > 0 || uploadQueue.active) && (
            <button
              type="button"
              className="btn btn-danger"
              disabled={cancelAllBusy}
              onClick={() => {
                if (!window.confirm("Cancel all queued and active Colab jobs?")) return;
                setCancelAllBusy(true);
                void onCancelAllJobs().finally(() => setCancelAllBusy(false));
              }}
            >
              {cancelAllBusy ? "Cancelling…" : "Cancel all jobs"}
            </button>
          )}
          {notifPermission === "default" && (
            <button
              type="button"
              className="btn"
              onClick={() => void requestDesktopNotifications()}
            >
              Enable Alerts
            </button>
          )}
          {colabAvailable && (
            <div className="colab-quota-pillbar">
              <div className="colab-quota-metrics">
                <div className="colab-quota-item">
                  <span className="colab-quota-label">Balance</span>
                  <span
                    className={`colab-quota-value ${
                      usage?.balance_cu !== null &&
                      usage?.balance_cu !== undefined &&
                      usage.balance_cu < 10
                        ? "colab-quota-low"
                        : ""
                    }`}
                  >
                    {usage?.available && usage.balance_cu !== null
                      ? `${usage.balance_cu.toFixed(2)} CU`
                      : loadingUsage
                        ? "…"
                        : "—"}
                  </span>
                </div>
                <div className="colab-quota-item">
                  <span className="colab-quota-label">Rate</span>
                  <span className="colab-quota-value">
                    {usage?.available && usage.usage_rate_per_hr !== null
                      ? `${usage.usage_rate_per_hr.toFixed(2)}/hr`
                      : "—"}
                  </span>
                </div>
                <div className="colab-quota-item">
                  <span className="colab-quota-label">VMs</span>
                  <span className="colab-quota-value">
                    {usage?.available && usage.active_assignments !== null
                      ? String(usage.active_assignments)
                      : "—"}
                  </span>
                </div>
              </div>
              <button
                type="button"
                className="btn"
                style={{ padding: "0.24rem 0.55rem", fontSize: "0.78rem" }}
                disabled={loadingUsage}
                onClick={() => void onRefreshUsage()}
                title="Refresh Colab compute-unit quota"
              >
                {loadingUsage ? "…" : "↻ Quota"}
              </button>
            </div>
          )}
        </div>
      </section>

      {(runningCount > 0 || queuedCount > 0 || uploadQueue.active) && (
        <div className="queue-status-strip colab-status-banner">
          {runningCount > 0 && <span>{runningCount} running</span>}
          {queuedCount > 0 && <span>{queuedCount} queued</span>}
          {uploadQueue.active && (
            <span>
              Uploading {uploadQueue.done}/{uploadQueue.total} ({uploadQueue.currentName})
            </span>
          )}
        </div>
      )}

      {runningCount > 0 && queuedCount > 0 && (
        <p className="queue-session-note" role="status">
          The next compatible job uploads to the active Colab session while the current
          conversion runs, then starts conversion in that same session as soon as it is free.
          Its download and library indexing can finish in the background.
        </p>
      )}

      <div className="colab-layout">
        {/* Left / Top: Explicit-submit Job Composer */}
        <section className="colab-composer" aria-label="Queue new Colab job">
          <div className="colab-composer-header">
            <strong>New Colorization Job</strong>
            <button
              type="button"
              className="btn colab-composer-toggle"
              aria-expanded={composerOpen}
              onClick={() => setComposerOpen((v) => !v)}
            >
              {composerOpen ? "Hide ▴" : "Expand ▾"}
            </button>
          </div>

          {composerOpen && (
            <div className="colab-composer-body">
              <div className="colab-source-tabs" role="tablist" aria-label="Job source">
                <button
                  type="button"
                  role="tab"
                  aria-selected={sourceMode === "files"}
                  className={`btn ${sourceMode === "files" ? "btn-active" : ""}`}
                  onClick={() => setSourceMode("files")}
                >
                  Local Files
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={sourceMode === "directory"}
                  className={`btn ${sourceMode === "directory" ? "btn-active" : ""}`}
                  onClick={() => setSourceMode("directory")}
                >
                  Server Folder
                </button>
              </div>

              <div className="colab-form-grid">
                <label className="colab-field">
                  <span className="colab-field-label">GPU Policy</span>
                  <select
                    className="btn colab-select"
                    value={gpuMode}
                    onChange={(e) => onGpuModeChange(e.target.value as ColabGpuMode)}
                  >
                    {GPU_MODE_OPTIONS.map((opt) => (
                      <option key={opt.value} value={opt.value}>
                        {opt.label}
                      </option>
                    ))}
                  </select>
                </label>

                <label className="colab-field">
                  <span className="colab-field-label">Colorization Style</span>
                  <select
                    className="btn colab-select"
                    value={colorizeMode}
                    onChange={(e) => onColorizeModeChange(e.target.value as ColorizeMode)}
                  >
                    {COLORIZE_MODE_OPTIONS.map((opt) => (
                      <option key={opt.value} value={opt.value}>
                        {opt.label} ({opt.speed})
                      </option>
                    ))}
                  </select>
                  <span className="colab-field-hint">{activeRichness.desc}</span>
                </label>
              </div>

              {sourceMode === "files" ? (
                <div className="colab-source-section">
                  <div className="colab-picker-row">
                    <button
                      type="button"
                      className="btn"
                      disabled={!colabAvailable}
                      onClick={() => fileInputRef.current?.click()}
                    >
                      + Select Files
                    </button>
                    <button
                      type="button"
                      className="btn"
                      disabled={!colabAvailable}
                      onClick={() => folderInputRef.current?.click()}
                    >
                      + Select Folder
                    </button>
                    {stagedFiles.length > 0 && (
                      <button
                        type="button"
                        className="btn"
                        onClick={() => setStagedFiles([])}
                      >
                        Clear ({stagedFiles.length})
                      </button>
                    )}
                  </div>

                  {stagedFiles.length > 0 ? (
                    <ul className="colab-staged-list">
                      {stagedFiles.map((file, idx) => (
                        <li key={`${file.name}-${file.size}-${idx}`} className="colab-staged-item">
                          <span className="colab-staged-name" title={file.name}>
                            {file.name}
                          </span>
                          <span className="colab-staged-size">{formatFileSize(file.size)}</span>
                          <button
                            type="button"
                            className="btn colab-staged-remove"
                            aria-label={`Remove ${file.name}`}
                            onClick={() => removeStagedFile(idx)}
                          >
                            ✕
                          </button>
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <div className="colab-staged-empty">
                      Select <code>.cbz</code>, <code>.cbr</code>, or <code>.cb7</code> files above.
                      Nothing is queued until you click <strong>Queue</strong>.
                    </div>
                  )}

                  <label className="skip-dup-toggle">
                    <input
                      type="checkbox"
                      checked={skipExistingUploads}
                      onChange={(e) => onSkipExistingUploadsChange(e.target.checked)}
                    />
                    <span>Skip already-uploaded files</span>
                  </label>

                  <button
                    type="button"
                    className="btn btn-primary colab-submit-btn"
                    disabled={!colabAvailable || stagedFiles.length === 0}
                    onClick={() => void handleSubmitStagedFiles()}
                  >
                    {stagedFiles.length > 0
                      ? `Queue ${stagedFiles.length} Job${stagedFiles.length === 1 ? "" : "s"} (${activeRichness.shortLabel})`
                      : "Select Files to Queue"}
                  </button>
                </div>
              ) : (
                <div className="colab-source-section">
                  <div className="colab-field">
                    <div className="colab-field-row">
                      <span className="colab-field-label">Discovered Collection / Folder</span>
                      <button
                        type="button"
                        className="btn"
                        style={{ padding: "0.18rem 0.45rem", fontSize: "0.75rem" }}
                        onClick={() => void onRefreshDirectories()}
                      >
                        ↻ Refresh
                      </button>
                    </div>
                    <select
                      className="btn colab-select"
                      value={directories.some((d) => d.path === dirPath) ? dirPath : ""}
                      onChange={(e) => {
                        if (e.target.value) setDirPath(e.target.value);
                      }}
                    >
                      <option value="">Choose a server folder…</option>
                      {directories.map((d) => (
                        <option key={d.path} value={d.path}>
                          {d.label} ({d.comic_count} comic{d.comic_count === 1 ? "" : "s"})
                        </option>
                      ))}
                    </select>
                  </div>

                  <label className="colab-field">
                    <span className="colab-field-label">Or enter path directly</span>
                    <input
                      type="text"
                      className="search-input"
                      placeholder="/path/to/manga/folder"
                      value={dirPath}
                      onChange={(e) => setDirPath(e.target.value)}
                    />
                  </label>

                  <div className="colab-dir-flags">
                    <label className="skip-dup-toggle">
                      <input
                        type="checkbox"
                        checked={dirRecursive}
                        onChange={(e) => setDirRecursive(e.target.checked)}
                      />
                      <span>Include subdirectories</span>
                    </label>
                    <label className="skip-dup-toggle">
                      <input
                        type="checkbox"
                        checked={dirSkipEncoded}
                        onChange={(e) => setDirSkipEncoded(e.target.checked)}
                      />
                      <span>Skip already encoded ({activeRichness.shortLabel})</span>
                    </label>
                  </div>

                  <button
                    type="button"
                    className="btn btn-primary colab-submit-btn"
                    disabled={!colabAvailable || submittingDir || !dirPath.trim()}
                    onClick={() => void handleSubmitDirectory()}
                  >
                    {submittingDir
                      ? "Queuing…"
                      : `Queue Folder Jobs (${activeRichness.shortLabel})`}
                  </button>
                </div>
              )}

              <input
                ref={fileInputRef}
                type="file"
                accept=".cbz,.cbr,.cb7"
                multiple
                hidden
                onChange={(e) => {
                  if (e.target.files) {
                    stageFiles(e.target.files);
                    e.target.value = "";
                  }
                }}
              />
              <input
                ref={folderInputRef}
                type="file"
                accept=".cbz,.cbr,.cb7"
                multiple
                webkitdirectory=""
                hidden
                onChange={(e) => {
                  if (e.target.files) {
                    stageFiles(e.target.files);
                    e.target.value = "";
                  }
                }}
              />
            </div>
          )}
        </section>

        {/* Right / Bottom: Jobs & Uploaded Files */}
        <section className="colab-main-pane">
          <div className="colab-pane-tabs" role="tablist" aria-label="Colab views">
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === "jobs"}
              className={`btn ${activeTab === "jobs" ? "btn-active" : ""}`}
              onClick={() => setActiveTab("jobs")}
            >
              Jobs {runningCount + queuedCount > 0 ? `(${runningCount + queuedCount})` : `(${jobs.length})`}
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === "uploads"}
              className={`btn ${activeTab === "uploads" ? "btn-active" : ""}`}
              onClick={() => {
                setActiveTab("uploads");
                void onRefreshUploadedFiles();
              }}
            >
              Uploaded Files ({uploadedFiles.length})
            </button>
          </div>

          {activeTab === "uploads" ? (
            <div className="colab-cards-list">
              {uploadedFiles.length === 0 ? (
                <div className="empty-state" style={{ padding: "2.2rem 1rem" }}>
                  <p style={{ margin: "0 0 0.35rem" }}>No uploaded files yet.</p>
                  <p style={{ margin: 0, fontSize: "0.86rem" }}>
                    Files uploaded from Library, Comics &amp; Manga, or Colab appear here, organized by collection.
                  </p>
                </div>
              ) : (
                uploadedFiles.map((file) => {
                  const isComic = COMIC_FORMATS.has(file.format);
                  const encodedModes = new Set(file.encoded_styles.map((v) => v.mode));
                  const isFormOpen = uploadEncodeForm?.bookId === file.id;

                  return (
                    <div key={file.id} className="job-card">
                      <div className="job-card-top">
                        <div style={{ minWidth: 0 }}>
                          <div className="job-title">{file.title}</div>
                          <div className="job-subtitle" style={{ wordBreak: "break-all" }}>
                            {file.series_name ? `${file.series_name} · ` : ""}
                            {file.format.toUpperCase()} · {formatFileSize(file.file_size)}
                          </div>
                        </div>
                        {file.colorize_mode && (
                          <span className={`badge style-badge style-badge-${file.colorize_mode}`}>
                            {getColorizeModeMeta(file.colorize_mode).shortLabel}
                          </span>
                        )}
                      </div>

                      {isComic && file.encoded_styles.length > 0 && (
                        <div className="encoded-styles-row" style={{ marginTop: "0.35rem" }}>
                          <span className="encoded-styles-label">Encoded:</span>
                          {file.encoded_styles.map((v) => (
                            <button
                              key={`${file.id}-${v.mode}`}
                              type="button"
                              className={`style-chip style-chip-${v.mode} ${
                                v.book_id === file.id ? "style-chip-current" : ""
                              }`}
                              onClick={() => void onOpenBookById(v.book_id)}
                            >
                              {getColorizeModeMeta(v.mode).shortLabel}
                            </button>
                          ))}
                        </div>
                      )}

                      <div className="job-actions" style={{ marginTop: "0.55rem" }}>
                        <button
                          type="button"
                          className="btn btn-primary"
                          onClick={() => void onOpenBookById(file.id)}
                        >
                          Open
                        </button>
                        {isComic && colabAvailable && (
                          <button
                            type="button"
                            className={`btn ${isFormOpen ? "btn-active" : ""}`}
                            onClick={() =>
                              setUploadEncodeForm((cur) =>
                                cur?.bookId === file.id
                                  ? null
                                  : { bookId: file.id, gpu: gpuMode, mode: colorizeMode },
                              )
                            }
                          >
                            {file.encoded_styles.length > 0 ? "Re-encode" : "Colorize"}
                          </button>
                        )}
                        <button
                          type="button"
                          className="btn btn-danger"
                          onClick={() => {
                            if (window.confirm(`Delete uploaded file "${file.title}"?`)) {
                              void onDeleteBook(file);
                            }
                          }}
                        >
                          Delete
                        </button>
                      </div>

                      {isFormOpen && uploadEncodeForm && isComic && colabAvailable && (
                        <form
                          className="colab-inline-form"
                          onSubmit={(e) => {
                            e.preventDefault();
                            const chosen = uploadEncodeForm;
                            setUploadEncodeForm(null);
                            setActiveTab("jobs");
                            void onColorizeBook(file, chosen.mode, chosen.gpu);
                          }}
                        >
                          <select
                            className="btn colab-select"
                            aria-label="Colorization style"
                            value={uploadEncodeForm.mode}
                            onChange={(e) =>
                              setUploadEncodeForm({
                                ...uploadEncodeForm,
                                mode: e.target.value as ColorizeMode,
                              })
                            }
                          >
                            {COLORIZE_MODE_OPTIONS.map((opt) => (
                              <option key={opt.value} value={opt.value}>
                                {encodedModes.has(opt.value) ? `✓ ${opt.label}` : opt.label} ({opt.speed})
                              </option>
                            ))}
                          </select>
                          <select
                            className="btn colab-select"
                            aria-label="GPU policy"
                            value={uploadEncodeForm.gpu}
                            onChange={(e) =>
                              setUploadEncodeForm({
                                ...uploadEncodeForm,
                                gpu: e.target.value as ColabGpuMode,
                              })
                            }
                          >
                            {GPU_MODE_OPTIONS.map((opt) => (
                              <option key={opt.value} value={opt.value}>
                                {opt.label}
                              </option>
                            ))}
                          </select>
                          <div className="colab-inline-form-actions">
                            <button type="submit" className="btn btn-primary">
                              Queue Job
                            </button>
                            <button
                              type="button"
                              className="btn"
                              onClick={() => setUploadEncodeForm(null)}
                            >
                              Cancel
                            </button>
                          </div>
                        </form>
                      )}
                    </div>
                  );
                })
              )}
            </div>
          ) : (
            <div className="colab-cards-list">
              {jobs.length === 0 ? (
                <div className="empty-state" style={{ padding: "2.2rem 1rem" }}>
                  <p style={{ margin: "0 0 0.4rem" }}>No Colab jobs yet.</p>
                  <p style={{ margin: 0, fontSize: "0.86rem" }}>
                    Select comics in <strong>New Colorization Job</strong> and click{" "}
                    <strong>Queue</strong> to start processing.
                  </p>
                </div>
              ) : (
                jobs.map((job) => {
                  const isActive = ACTIVE_STATUSES.has(job.status);
                  const canRetry = job.status === "failed" || job.status === "cancelled";
                  const defaultShowConsole = isActive || job.status === "failed";
                  const showConsole =
                    consoleOverrides[job.id] !== undefined
                      ? consoleOverrides[job.id]
                      : defaultShowConsole;
                  const isRetryOpen = retryForm?.jobId === job.id;
                  const isReencodeOpen = reencodeForm?.jobId === job.id;

                  return (
                    <div key={job.id} className={`job-card job-status-${job.status}`}>
                      <div className="job-card-top">
                        <div style={{ minWidth: 0 }}>
                          <div className="job-title">{job.source_title}</div>
                          <div className="job-subtitle">
                            {gpuBadgeLabel(job)} · {getColorizeModeMeta(job.colorize_mode).label} ·{" "}
                            {formatJobTime(job.created_at)}
                          </div>
                        </div>
                        <span className={`job-pill job-pill-${job.status}`}>
                          {job.status === "queued" && job.queue_position
                            ? `Queue #${job.queue_position}`
                            : job.status}
                        </span>
                      </div>

                      <div className="job-stage">{job.stage_message || job.status}</div>

                      {(isActive || job.status === "completed") && (
                        <div className="progress-track" style={{ margin: "0.45rem 0" }}>
                          <div
                            className="progress-fill"
                            style={{
                              width: `${Math.min(100, Math.max(0, job.progress_percent))}%`,
                            }}
                          />
                        </div>
                      )}

                      {job.total_pages > 0 && (
                        <div className="job-meta">
                          <span>
                            Pages: {job.processed_pages}/{job.total_pages}
                            {job.skipped_color_pages > 0
                              ? ` (${job.skipped_color_pages} already color)`
                              : ""}
                          </span>
                          <span>{Math.round(job.progress_percent)}%</span>
                        </div>
                      )}

                      {job.error_message && <div className="job-error">{job.error_message}</div>}

                      {showConsole && job.log_tail && <InPlaceConsole text={job.log_tail} />}

                      <div className="job-actions">
                        {isActive && (
                          <button
                            type="button"
                            className="btn btn-danger"
                            onClick={() => void onCancelJob(job.id)}
                          >
                            Cancel
                          </button>
                        )}

                        {canRetry && colabAvailable && (
                          <button
                            type="button"
                            className={`btn ${isRetryOpen ? "btn-active" : "btn-primary"}`}
                            onClick={() => {
                              setReencodeForm(null);
                              setRetryForm((cur) =>
                                cur?.jobId === job.id
                                  ? null
                                  : {
                                      jobId: job.id,
                                      gpu: inferGpuMode(job),
                                      mode: job.colorize_mode,
                                    },
                              );
                            }}
                          >
                            Retry
                          </button>
                        )}

                        {job.status === "completed" && job.output_book_id && (
                          <button
                            type="button"
                            className="btn btn-primary"
                            onClick={() => void onOpenBookById(job.output_book_id!)}
                          >
                            Open Colorized
                          </button>
                        )}

                        {!isActive && colabAvailable && (
                          <button
                            type="button"
                            className={`btn ${isReencodeOpen ? "btn-active" : ""}`}
                            title="Re-encode this comic with a different style without re-uploading"
                            onClick={() => {
                              setRetryForm(null);
                              setReencodeForm((cur) =>
                                cur?.jobId === job.id
                                  ? null
                                  : {
                                      jobId: job.id,
                                      gpu: gpuMode,
                                      mode: job.colorize_mode,
                                    },
                              );
                            }}
                          >
                            Re-encode
                          </button>
                        )}

                        {job.log_tail && (
                          <>
                            <button
                              type="button"
                              className="btn"
                              onClick={() => void handleCopyLog(job.id, job.log_tail)}
                            >
                              {copiedJobId === job.id ? "Copied!" : "Copy Log"}
                            </button>
                            <button
                              type="button"
                              className="btn"
                              onClick={() =>
                                setConsoleOverrides((prev) => ({
                                  ...prev,
                                  [job.id]: !showConsole,
                                }))
                              }
                            >
                              {showConsole ? "Hide Console" : "Console"}
                            </button>
                          </>
                        )}
                      </div>

                      {isRetryOpen && retryForm && canRetry && colabAvailable && (
                        <form
                          className="colab-inline-form"
                          onSubmit={(e) => {
                            e.preventDefault();
                            const chosen = retryForm;
                            setRetryForm(null);
                            void onRetryJob(job.id, chosen.gpu, chosen.mode);
                          }}
                        >
                          <select
                            className="btn colab-select"
                            aria-label="Retry GPU policy"
                            value={retryForm.gpu}
                            onChange={(e) =>
                              setRetryForm({
                                ...retryForm,
                                gpu: e.target.value as ColabGpuMode,
                              })
                            }
                          >
                            {GPU_MODE_OPTIONS.map((opt) => (
                              <option key={opt.value} value={opt.value}>
                                {opt.label}
                              </option>
                            ))}
                          </select>
                          <select
                            className="btn colab-select"
                            aria-label="Retry colorization style"
                            value={retryForm.mode}
                            onChange={(e) =>
                              setRetryForm({
                                ...retryForm,
                                mode: e.target.value as ColorizeMode,
                              })
                            }
                          >
                            {COLORIZE_MODE_OPTIONS.map((opt) => (
                              <option key={opt.value} value={opt.value}>
                                {opt.label} ({opt.speed})
                              </option>
                            ))}
                          </select>
                          <div className="colab-inline-form-actions">
                            <button type="submit" className="btn btn-primary">
                              Queue Retry
                            </button>
                            <button
                              type="button"
                              className="btn"
                              onClick={() => setRetryForm(null)}
                            >
                              Cancel
                            </button>
                          </div>
                        </form>
                      )}

                      {isReencodeOpen && reencodeForm && !isActive && colabAvailable && (
                        <form
                          className="colab-inline-form"
                          onSubmit={(e) => {
                            e.preventDefault();
                            const chosen = reencodeForm;
                            setReencodeForm(null);
                            void onReencodeJob(job.id, chosen.mode, chosen.gpu);
                          }}
                        >
                          <select
                            className="btn colab-select"
                            aria-label="Re-encode style"
                            value={reencodeForm.mode}
                            onChange={(e) =>
                              setReencodeForm({
                                ...reencodeForm,
                                mode: e.target.value as ColorizeMode,
                              })
                            }
                          >
                            {COLORIZE_MODE_OPTIONS.map((opt) => (
                              <option key={opt.value} value={opt.value}>
                                {job.colorize_mode === opt.value ? `✓ ${opt.label}` : opt.label} ({opt.speed})
                              </option>
                            ))}
                          </select>
                          <select
                            className="btn colab-select"
                            aria-label="Re-encode GPU policy"
                            value={reencodeForm.gpu}
                            onChange={(e) =>
                              setReencodeForm({
                                ...reencodeForm,
                                gpu: e.target.value as ColabGpuMode,
                              })
                            }
                          >
                            {GPU_MODE_OPTIONS.map((opt) => (
                              <option key={opt.value} value={opt.value}>
                                {opt.label}
                              </option>
                            ))}
                          </select>
                          <div className="colab-inline-form-actions">
                            <button type="submit" className="btn btn-primary">
                              Queue Re-encode
                            </button>
                            <button
                              type="button"
                              className="btn"
                              onClick={() => setReencodeForm(null)}
                            >
                              Cancel
                            </button>
                          </div>
                        </form>
                      )}
                    </div>
                  );
                })
              )}
            </div>
          )}
        </section>
      </div>
    </main>
  );
}
