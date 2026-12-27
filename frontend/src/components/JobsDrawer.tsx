import { useRef, useState } from "react";
import type { ColabJobSummary } from "../types";

interface JobsDrawerProps {
  jobs: ColabJobSummary[];
  colabAvailable: boolean;
  defaultGpu: string;
  onClose: () => void;
  onUploadForColab: (files: FileList | File[]) => Promise<void>;
  onCancelJob: (jobId: string) => Promise<void>;
  onOpenBookById: (bookId: string) => Promise<void>;
}

const ACTIVE_STATUSES = new Set(["queued", "provisioning", "uploading", "running", "downloading"]);

function formatJobTime(iso: string): string {
  try {
    return new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  } catch {
    return "";
  }
}

export function JobsDrawer({
  jobs,
  colabAvailable,
  defaultGpu,
  onClose,
  onUploadForColab,
  onCancelJob,
  onOpenBookById,
}: JobsDrawerProps) {
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const [expandedLogs, setExpandedLogs] = useState<Record<string, boolean>>({});
  const [uploading, setUploading] = useState(false);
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
                ? `Connected via host colab CLI · Default GPU: ${defaultGpu}`
                : "Colab CLI unavailable on host"}
            </div>
          </div>
          <button type="button" className="btn" onClick={onClose}>
            ✕
          </button>
        </div>

        <div className="jobs-drawer-actions">
          <button
            type="button"
            className="btn btn-primary"
            disabled={!colabAvailable || uploading}
            onClick={() => fileInputRef.current?.click()}
          >
            {uploading ? "Uploading…" : `Upload Comic → Colab ${defaultGpu}`}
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
                library to colorize B&amp;W pages on Colab {defaultGpu} while keeping existing color
                pages untouched.
              </p>
            </div>
          ) : (
            jobs.map((job) => {
              const isActive = ACTIVE_STATUSES.has(job.status);
              const showLog = Boolean(expandedLogs[job.id]);
              return (
                <div key={job.id} className={`job-card job-status-${job.status}`}>
                  <div className="job-card-top">
                    <div style={{ minWidth: 0 }}>
                      <div className="job-title">{job.source_title}</div>
                      <div className="job-subtitle">
                        {job.gpu_used || job.gpu_requested} GPU · {formatJobTime(job.created_at)}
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

                  {job.error_message && (
                    <div className="job-error">{job.error_message}</div>
                  )}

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
                      <button
                        type="button"
                        className="btn"
                        style={{ padding: "0.22rem 0.55rem", fontSize: "0.78rem" }}
                        onClick={() =>
                          setExpandedLogs((prev) => ({ ...prev, [job.id]: !prev[job.id] }))
                        }
                      >
                        {showLog ? "Hide Log" : "Log"}
                      </button>
                    )}
                  </div>

                  {showLog && job.log_tail && (
                    <pre className="job-log-tail">{job.log_tail}</pre>
                  )}
                </div>
              );
            })
          )}
        </div>
      </aside>
    </div>
  );
}
