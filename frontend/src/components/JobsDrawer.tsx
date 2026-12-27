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

interface JobsDrawerProps {
  jobs: ColabJobSummary[];
  uploadedFiles: BookSummary[];
  uploadQueue: UploadQueueStatus;
  colabAvailable: boolean;
  usage: ColabUsageResponse | null;
  loadingUsage: boolean;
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
  onClose: () => void;
  onUploadForColab: (files: FileList | File[]) => Promise<void>;
  onCancelJob: (jobId: string) => Promise<void>;
  onRetryJob: (jobId: string, mode: ColabGpuMode) => Promise<void>;
  onReencodeJob: (jobId: string, colorizeMode: ColorizeMode) => Promise<void>;
  onColorizeBook: (book: BookSummary, mode?: ColorizeMode) => Promise<void>;
  onDeleteBook: (book: BookSummary) => Promise<void>;
  onOpenBookById: (bookId: string) => Promise<void>;
}

const ACTIVE_STATUSES = new Set(["queued", "provisioning", "uploading", "running", "downloading"]);
const RUNNING_STATUSES = new Set(["provisioning", "uploading", "running", "downloading"]);
const COMIC_FORMATS = new Set(["cbz", "cbr", "cb7"]);

function formatFileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(0)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

const GPU_MODE_OPTIONS: { value: ColabGpuMode; label: string; desc: string }[] = [
  { value: "l4_only", label: "L4 only", desc: "Keep at L4 (5 retries)" },
  { value: "l4_t4", label: "L4 → T4", desc: "Try L4, fallback to T4" },
  { value: "t4_only", label: "T4 direct", desc: "Use T4 directly" },
];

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

export function JobsDrawer({
  jobs,
  uploadedFiles,
  uploadQueue,
  colabAvailable,
  usage,
  loadingUsage,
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
  onClose,
  onUploadForColab,
  onCancelJob,
  onRetryJob,
  onReencodeJob,
  onColorizeBook,
  onDeleteBook,
  onOpenBookById,
}: JobsDrawerProps) {
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const folderInputRef = useRef<HTMLInputElement | null>(null);
  const [drawerTab, setDrawerTab] = useState<"jobs" | "uploads">("jobs");
  const [consoleOverrides, setConsoleOverrides] = useState<Record<string, boolean>>({});
  const [reencodeJobId, setReencodeJobId] = useState<string | null>(null);
  const [reencodeBookId, setReencodeBookId] = useState<string | null>(null);
  const [controlsOpen, setControlsOpen] = useState<boolean>(() =>
    typeof window !== "undefined" ? window.innerWidth >= 768 || jobs.length === 0 : true,
  );
  const [showDirBatch, setShowDirBatch] = useState(false);
  const [dirPath, setDirPath] = useState("");
  const [dirRecursive, setDirRecursive] = useState(true);
  const [dirSkipEncoded, setDirSkipEncoded] = useState(true);
  const [copiedJobId, setCopiedJobId] = useState<string | null>(null);
  const [uploading, setUploading] = useState(false);

  const runningCount = jobs.filter((j) => RUNNING_STATUSES.has(j.status)).length;
  const queuedCount = jobs.filter((j) => j.status === "queued").length;

  useEffect(() => {
    if (!dirPath && directories.length > 0) {
      setDirPath(directories[0].path);
    }
  }, [directories, dirPath]);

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
  const [notifPermission, setNotifPermission] = useState<NotificationPermission | "unsupported">(
    typeof window !== "undefined" && "Notification" in window
      ? window.Notification.permission
      : "unsupported",
  );

  async function requestDesktopNotifications() {
    if (typeof window === "undefined" || !("Notification" in window)) return;
    const result = await window.Notification.requestPermission();
    setNotifPermission(result);
  }

  function handleFiles(files: FileList | File[]) {
    const comicFiles = Array.from(files).filter((f) => /\.(cbz|cbr|cb7)$/i.test(f.name));
    if (!comicFiles.length) return;
    void onUploadForColab(comicFiles);
  }

  async function handleConvertDir() {
    const cleaned = dirPath.trim();
    if (!cleaned) return;
    setUploading(true);
    try {
      await onConvertDirectory({
        directory: cleaned,
        recursive: dirRecursive,
        colorize_mode: colorizeMode,
        skip_already_encoded: dirSkipEncoded,
      });
    } finally {
      setUploading(false);
    }
  }

  const activeModeLabel =
    GPU_MODE_OPTIONS.find((m) => m.value === gpuMode)?.label ?? "L4 only";
  const activeRichness = getColorizeModeMeta(colorizeMode);

  return (
    <div className="jobs-drawer-backdrop" onClick={onClose}>
      <aside
        className="jobs-drawer"
        aria-label="Colab GPU Processing Jobs"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="jobs-drawer-header">
          <div>
            <strong>Colab GPU Processing</strong>
            <div style={{ fontSize: "0.78rem", color: "var(--text-muted)", marginTop: "0.12rem" }}>
              {colabAvailable
                ? "Sequential queue · 1 Colab session at a time"
                : "Colab CLI unavailable on host"}
            </div>
          </div>
          <button type="button" className="btn" onClick={onClose}>
            ✕
          </button>
        </div>

        <div className="drawer-tabs" role="tablist" aria-label="Colab drawer views">
          <button
            type="button"
            role="tab"
            aria-selected={drawerTab === "jobs"}
            className={`btn ${drawerTab === "jobs" ? "btn-active" : ""}`}
            onClick={() => setDrawerTab("jobs")}
          >
            Jobs {runningCount + queuedCount > 0 ? `(${runningCount + queuedCount})` : ""}
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={drawerTab === "uploads"}
            className={`btn ${drawerTab === "uploads" ? "btn-active" : ""}`}
            onClick={() => {
              setDrawerTab("uploads");
              void onRefreshUploadedFiles();
            }}
          >
            Uploaded Files ({uploadedFiles.length})
          </button>
        </div>

        {drawerTab === "uploads" ? (
          <div className="jobs-list">
            {uploadedFiles.length === 0 ? (
              <div className="empty-state" style={{ padding: "2rem 1rem" }}>
                <p style={{ margin: "0 0 0.35rem" }}>No uploaded files yet.</p>
                <p style={{ margin: 0, fontSize: "0.84rem" }}>
                  Files you upload from Library, Comics &amp; Manga, or Colab appear here.
                </p>
              </div>
            ) : (
              uploadedFiles.map((file) => {
                const isComic = COMIC_FORMATS.has(file.format);
                const encodedModes = new Set(file.encoded_styles.map((v) => v.mode));
                const showPicker = reencodeBookId === file.id;

                return (
                  <div key={file.id} className="job-card">
                    <div className="job-card-top">
                      <div style={{ minWidth: 0 }}>
                        <div className="job-title">{file.title}</div>
                        <div className="job-subtitle" style={{ wordBreak: "break-all" }}>
                          {file.filename || file.title} · {file.format.toUpperCase()} ·{" "}
                          {formatFileSize(file.file_size)}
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
                            onClick={() => {
                              onClose();
                              void onOpenBookById(v.book_id);
                            }}
                          >
                            {getColorizeModeMeta(v.mode).shortLabel}
                          </button>
                        ))}
                      </div>
                    )}

                    <div className="job-actions" style={{ marginTop: "0.5rem" }}>
                      <button
                        type="button"
                        className="btn btn-primary"
                        style={{ padding: "0.22rem 0.55rem", fontSize: "0.78rem" }}
                        onClick={() => {
                          onClose();
                          void onOpenBookById(file.id);
                        }}
                      >
                        Open
                      </button>
                      {isComic && colabAvailable && (
                        <button
                          type="button"
                          className={`btn ${showPicker ? "btn-active" : ""}`}
                          style={{ padding: "0.22rem 0.55rem", fontSize: "0.78rem" }}
                          onClick={() =>
                            setReencodeBookId((cur) => (cur === file.id ? null : file.id))
                          }
                        >
                          {file.encoded_styles.length > 0 ? "Re-encode" : "Colorize"}
                        </button>
                      )}
                      <button
                        type="button"
                        className="btn btn-danger"
                        style={{ padding: "0.22rem 0.55rem", fontSize: "0.78rem" }}
                        onClick={() => {
                          if (window.confirm(`Delete uploaded file "${file.title}"?`)) {
                            void onDeleteBook(file);
                          }
                        }}
                      >
                        Delete
                      </button>
                    </div>

                    {showPicker && isComic && colabAvailable && (
                      <div className="reencode-inline-picker" style={{ marginTop: "0.45rem" }}>
                        <div className="reencode-inline-title">
                          Encode / re-encode without re-uploading:
                        </div>
                        <div className="reencode-inline-buttons">
                          {COLORIZE_MODE_OPTIONS.map((opt) => {
                            const already = encodedModes.has(opt.value);
                            return (
                              <button
                                key={opt.value}
                                type="button"
                                className={`btn ${already ? "btn-encoded-done" : ""}`}
                                style={{ padding: "0.2rem 0.45rem", fontSize: "0.74rem" }}
                                onClick={() => {
                                  setReencodeBookId(null);
                                  setDrawerTab("jobs");
                                  void onColorizeBook(file, opt.value);
                                }}
                              >
                                {already ? `✓ ${opt.shortLabel}` : opt.shortLabel}
                              </button>
                            );
                          })}
                        </div>
                      </div>
                    )}
                  </div>
                );
              })
            )}
          </div>
        ) : (
          <>

        {colabAvailable && (
          <div className="colab-quota-bar">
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
                <span className="colab-quota-label">Burn Rate</span>
                <span className="colab-quota-value">
                  {usage?.available && usage.usage_rate_per_hr !== null
                    ? `${usage.usage_rate_per_hr.toFixed(2)}/hr`
                    : "—"}
                </span>
              </div>
              <div className="colab-quota-item">
                <span className="colab-quota-label">Active VMs</span>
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
              style={{ padding: "0.22rem 0.55rem", fontSize: "0.76rem" }}
              disabled={loadingUsage}
              onClick={() => void onRefreshUsage()}
              title="Refresh Colab compute-unit quota"
            >
              {loadingUsage ? "…" : "↻ Quota"}
            </button>
          </div>
        )}

        {(runningCount > 0 || queuedCount > 0 || uploadQueue.active) && (
          <div className="queue-status-strip">
            {runningCount > 0 && <span>{runningCount} running</span>}
            {queuedCount > 0 && <span>{queuedCount} queued</span>}
            {uploadQueue.active && (
              <span>
                Uploading {uploadQueue.done}/{uploadQueue.total} ({uploadQueue.currentName})
              </span>
            )}
          </div>
        )}

        <div className="jobs-drawer-actions">
          <div className="colab-studio-summary" style={{ width: "100%" }}>
            <div className="colab-studio-summary-text">
              <span className="colab-studio-pill">
                {activeModeLabel} · {activeRichness.shortLabel}
              </span>
            </div>
            <div className="colab-studio-summary-actions">
              <button
                type="button"
                className="btn btn-primary"
                style={{ padding: "0.28rem 0.6rem", fontSize: "0.78rem" }}
                disabled={!colabAvailable}
                onClick={() => fileInputRef.current?.click()}
              >
                {uploadQueue.active ? "+ Add Files" : "Upload"}
              </button>
              <button
                type="button"
                className={`btn ${controlsOpen ? "btn-active" : ""}`}
                style={{ padding: "0.28rem 0.6rem", fontSize: "0.78rem" }}
                aria-expanded={controlsOpen}
                onClick={() => setControlsOpen((v) => !v)}
              >
                {controlsOpen ? "Hide ▴" : "Options ▾"}
              </button>
            </div>
          </div>

          {controlsOpen && (
            <>
              <div style={{ width: "100%" }}>
                <div
                  style={{
                    fontSize: "0.78rem",
                    fontWeight: 600,
                    color: "var(--text-muted)",
                    marginBottom: "0.35rem",
                  }}
                >
                  GPU Policy for New Jobs
                </div>
                <div className="segmented gpu-segmented">
                  {GPU_MODE_OPTIONS.map((opt) => (
                    <button
                      key={opt.value}
                      type="button"
                      className={`btn ${gpuMode === opt.value ? "btn-active" : ""}`}
                      style={{ padding: "0.32rem 0.5rem", fontSize: "0.8rem" }}
                      title={opt.desc}
                      onClick={() => onGpuModeChange(opt.value)}
                    >
                      {opt.label}
                    </button>
                  ))}
                </div>
              </div>

              <div style={{ width: "100%" }}>
                <div
                  style={{
                    fontSize: "0.78rem",
                    fontWeight: 600,
                    color: "var(--text-muted)",
                    marginBottom: "0.35rem",
                  }}
                >
                  Colorization Richness: <strong>{activeRichness.label}</strong> ({activeRichness.speed})
                </div>
                <div className="segmented richness-segmented">
                  {COLORIZE_MODE_OPTIONS.map((opt) => (
                    <button
                      key={opt.value}
                      type="button"
                      className={`btn ${colorizeMode === opt.value ? "btn-active" : ""}`}
                      style={{ padding: "0.32rem 0.5rem", fontSize: "0.78rem" }}
                      title={`${opt.label} (${opt.speed}) — ${opt.desc}`}
                      onClick={() => onColorizeModeChange(opt.value)}
                    >
                      {opt.shortLabel}
                    </button>
                  ))}
                </div>
                <div style={{ fontSize: "0.74rem", color: "var(--text-muted)", marginTop: "0.28rem" }}>
                  {activeRichness.desc}
                </div>
              </div>

              <div className="colab-studio-actions" style={{ width: "100%" }}>
                <button
                  type="button"
                  className="btn"
                  disabled={!colabAvailable || uploading}
                  onClick={() => folderInputRef.current?.click()}
                  title="Upload all comics from a local folder"
                >
                  Local Folder
                </button>
                <button
                  type="button"
                  className={`btn ${showDirBatch ? "btn-active" : ""}`}
                  disabled={!colabAvailable || uploading}
                  onClick={() => {
                    const next = !showDirBatch;
                    setShowDirBatch(next);
                    if (next) void onRefreshDirectories();
                  }}
                >
                  Server Folder
                </button>
                <label className="skip-dup-toggle">
                  <input
                    type="checkbox"
                    checked={skipExistingUploads}
                    onChange={(e) => onSkipExistingUploadsChange(e.target.checked)}
                  />
                  <span>Skip uploaded</span>
                </label>
              </div>

              {showDirBatch && (
                <div className="colab-dir-panel" style={{ width: "100%" }}>
                  {directories.length > 0 && (
                    <select
                      className="btn"
                      style={{ width: "100%", marginBottom: "0.35rem", fontSize: "0.78rem" }}
                      value={directories.some((d) => d.path === dirPath) ? dirPath : ""}
                      onChange={(e) => {
                        if (e.target.value) setDirPath(e.target.value);
                      }}
                    >
                      <option value="">Select discovered folder…</option>
                      {directories.map((d) => (
                        <option key={d.path} value={d.path}>
                          {d.label} ({d.comic_count})
                        </option>
                      ))}
                    </select>
                  )}
                  <input
                    type="text"
                    className="search-input"
                    style={{ width: "100%", marginBottom: "0.35rem", fontSize: "0.8rem" }}
                    placeholder="/path/to/manga/folder"
                    value={dirPath}
                    onChange={(e) => setDirPath(e.target.value)}
                  />
                  <div className="colab-dir-flags" style={{ marginBottom: "0.4rem" }}>
                    <label className="skip-dup-toggle">
                      <input
                        type="checkbox"
                        checked={dirRecursive}
                        onChange={(e) => setDirRecursive(e.target.checked)}
                      />
                      <span>Recursive</span>
                    </label>
                    <label className="skip-dup-toggle">
                      <input
                        type="checkbox"
                        checked={dirSkipEncoded}
                        onChange={(e) => setDirSkipEncoded(e.target.checked)}
                      />
                      <span>Skip encoded</span>
                    </label>
                  </div>
                  <button
                    type="button"
                    className="btn btn-primary"
                    style={{ width: "100%", fontSize: "0.8rem" }}
                    disabled={!colabAvailable || uploading || !dirPath.trim()}
                    onClick={() => void handleConvertDir()}
                  >
                    Convert All in Directory ({activeRichness.shortLabel})
                  </button>
                </div>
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
            </>
          )}

          <input
            ref={fileInputRef}
            type="file"
            accept=".cbz,.cbr,.cb7"
            multiple
            hidden
            onChange={(e) => {
              if (e.target.files) {
                void handleFiles(e.target.files);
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
                void handleFiles(e.target.files);
                e.target.value = "";
              }
            }}
          />
        </div>

        <div className="jobs-list">
          {jobs.length === 0 ? (
            <div className="empty-state" style={{ padding: "2rem 1rem" }}>
              <p style={{ margin: "0 0 0.4rem" }}>No Colab jobs yet.</p>
              <p style={{ margin: 0, fontSize: "0.85rem" }}>
                Upload a comic above or click <strong>Colorize</strong> on any comic in your
                library to colorize B&amp;W pages while keeping existing color pages untouched.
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
                        style={{ padding: "0.22rem 0.55rem", fontSize: "0.78rem" }}
                        onClick={() => void onCancelJob(job.id)}
                      >
                        Cancel
                      </button>
                    )}

                    {canRetry && colabAvailable && (
                      <>
                        <button
                          type="button"
                          className="btn btn-primary"
                          style={{ padding: "0.22rem 0.55rem", fontSize: "0.78rem" }}
                          onClick={() => void onRetryJob(job.id, "l4_only")}
                        >
                          Retry L4
                        </button>
                        <button
                          type="button"
                          className="btn"
                          style={{ padding: "0.22rem 0.55rem", fontSize: "0.78rem" }}
                          onClick={() => void onRetryJob(job.id, "l4_t4")}
                        >
                          Retry L4 → T4
                        </button>
                        <button
                          type="button"
                          className="btn"
                          style={{ padding: "0.22rem 0.55rem", fontSize: "0.78rem" }}
                          onClick={() => void onRetryJob(job.id, "t4_only")}
                        >
                          Try T4
                        </button>
                      </>
                    )}

                    {job.status === "completed" && job.output_book_id && (
                      <button
                        type="button"
                        className="btn btn-primary"
                        style={{ padding: "0.22rem 0.6rem", fontSize: "0.78rem" }}
                        onClick={() => {
                          onClose();
                          void onOpenBookById(job.output_book_id!);
                        }}
                      >
                        Open Colorized
                      </button>
                    )}

                    {!isActive && colabAvailable && (
                      <button
                        type="button"
                        className={`btn ${reencodeJobId === job.id ? "btn-active" : ""}`}
                        style={{ padding: "0.22rem 0.55rem", fontSize: "0.78rem" }}
                        title="Re-encode this comic with a different richness stage without re-uploading"
                        onClick={() =>
                          setReencodeJobId((cur) => (cur === job.id ? null : job.id))
                        }
                      >
                        Re-encode
                      </button>
                    )}

                    {job.log_tail && (
                      <>
                        <button
                          type="button"
                          className="btn"
                          style={{ padding: "0.22rem 0.55rem", fontSize: "0.78rem" }}
                          onClick={() => void handleCopyLog(job.id, job.log_tail)}
                        >
                          {copiedJobId === job.id ? "Copied!" : "Copy Log"}
                        </button>
                        <button
                          type="button"
                          className="btn"
                          style={{ padding: "0.22rem 0.55rem", fontSize: "0.78rem" }}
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

                  {reencodeJobId === job.id && !isActive && colabAvailable && (
                    <div className="reencode-inline-picker" style={{ marginTop: "0.5rem" }}>
                      <div className="reencode-inline-title">
                        Re-encode with new richness (no re-upload):
                      </div>
                      <div className="reencode-inline-buttons">
                        {COLORIZE_MODE_OPTIONS.map((opt) => (
                          <button
                            key={opt.value}
                            type="button"
                            className={`btn ${job.colorize_mode === opt.value ? "btn-encoded-done" : ""}`}
                            style={{ padding: "0.2rem 0.45rem", fontSize: "0.74rem" }}
                            title={`${opt.label} (${opt.speed}) — ${opt.desc}`}
                            onClick={() => {
                              setReencodeJobId(null);
                              void onReencodeJob(job.id, opt.value);
                            }}
                          >
                            {job.colorize_mode === opt.value ? `✓ ${opt.shortLabel}` : opt.shortLabel}
                          </button>
                        ))}
                      </div>
                    </div>
                  )}
                </div>
              );
            })
          )}
        </div>
          </>
        )}
      </aside>
    </div>
  );
}
