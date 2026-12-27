import { useEffect, useRef, useState } from "react";
import type { ColabGpuMode, ColabJobSummary, ColabUsageResponse, ColorizeMode } from "../types";

interface JobsDrawerProps {
  jobs: ColabJobSummary[];
  colabAvailable: boolean;
  usage: ColabUsageResponse | null;
  loadingUsage: boolean;
  onRefreshUsage: () => Promise<void>;
  gpuMode: ColabGpuMode;
  onGpuModeChange: (mode: ColabGpuMode) => void;
  colorizeMode: ColorizeMode;
  onColorizeModeChange: (mode: ColorizeMode) => void;
  onClose: () => void;
  onUploadForColab: (files: FileList | File[]) => Promise<void>;
  onCancelJob: (jobId: string) => Promise<void>;
  onRetryJob: (jobId: string, mode: ColabGpuMode) => Promise<void>;
  onOpenBookById: (bookId: string) => Promise<void>;
}

const ACTIVE_STATUSES = new Set(["queued", "provisioning", "uploading", "running", "downloading"]);

const GPU_MODE_OPTIONS: { value: ColabGpuMode; label: string; desc: string }[] = [
  { value: "l4_only", label: "L4 only", desc: "Keep at L4 (5 retries)" },
  { value: "l4_t4", label: "L4 → T4", desc: "Try L4, fallback to T4" },
  { value: "t4_only", label: "T4 direct", desc: "Use T4 directly" },
];

const COLORIZE_MODE_OPTIONS: { value: ColorizeMode; label: string; desc: string }[] = [
  {
    value: "style",
    label: "Style-Matched (Watercolor)",
    desc: "ControlNet + IP-Adapter matched to comic's own color pages (~3-4s/page)",
  },
  {
    value: "fast",
    label: "Fast (MangaColorV2)",
    desc: "Fast U-Net colorization (~0.5s/page)",
  },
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
  colabAvailable,
  usage,
  loadingUsage,
  onRefreshUsage,
  gpuMode,
  onGpuModeChange,
  colorizeMode,
  onColorizeModeChange,
  onClose,
  onUploadForColab,
  onCancelJob,
  onRetryJob,
  onOpenBookById,
}: JobsDrawerProps) {
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const [consoleOverrides, setConsoleOverrides] = useState<Record<string, boolean>>({});
  const [copiedJobId, setCopiedJobId] = useState<string | null>(null);
  const [uploading, setUploading] = useState(false);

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

  async function handleFiles(files: FileList | File[]) {
    if (!files.length) return;
    setUploading(true);
    try {
      await onUploadForColab(files);
    } finally {
      setUploading(false);
    }
  }

  const activeModeLabel =
    GPU_MODE_OPTIONS.find((m) => m.value === gpuMode)?.label ?? "L4 only";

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
            <div style={{ fontSize: "0.8rem", color: "var(--text-muted)", marginTop: "0.15rem" }}>
              {colabAvailable
                ? "Host colab CLI connected · 5 provision retries"
                : "Colab CLI unavailable on host"}
            </div>
          </div>
          <button type="button" className="btn" onClick={onClose}>
            ✕
          </button>
        </div>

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

        <div className="jobs-drawer-actions">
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
            <div className="segmented">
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
              Colorization Engine
            </div>
            <div className="segmented">
              {COLORIZE_MODE_OPTIONS.map((opt) => (
                <button
                  key={opt.value}
                  type="button"
                  className={`btn ${colorizeMode === opt.value ? "btn-active" : ""}`}
                  style={{ padding: "0.32rem 0.5rem", fontSize: "0.78rem" }}
                  title={opt.desc}
                  onClick={() => onColorizeModeChange(opt.value)}
                >
                  {opt.label}
                </button>
              ))}
            </div>
          </div>

          <button
            type="button"
            className="btn btn-primary"
            disabled={!colabAvailable || uploading}
            onClick={() => fileInputRef.current?.click()}
          >
            {uploading ? "Uploading…" : `Upload Comic (${activeModeLabel})`}
          </button>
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

          {notifPermission === "default" && (
            <button
              type="button"
              className="btn"
              onClick={() => void requestDesktopNotifications()}
            >
              Enable Alerts
            </button>
          )}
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
                        {gpuBadgeLabel(job)} · {formatJobTime(job.created_at)}
                      </div>
                    </div>
                    <span className={`job-pill job-pill-${job.status}`}>{job.status}</span>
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
                </div>
              );
            })
          )}
        </div>
      </aside>
    </div>
  );
}
