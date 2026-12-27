import type {
  AppSettings,
  FontFamily,
  HealthResponse,
  LibraryViewMode,
  ReaderTheme,
  ReadingMode,
} from "../types";

interface SettingsViewProps {
  settings: AppSettings;
  health: HealthResponse | null;
  onChange: (next: AppSettings) => void;
  onBack: () => void;
}

const THEMES: { value: ReaderTheme; label: string }[] = [
  { value: "light", label: "Light" },
  { value: "sepia", label: "Sepia" },
  { value: "dark", label: "Dark" },
  { value: "oled", label: "OLED" },
];

const FONTS: { value: FontFamily; label: string }[] = [
  { value: "serif", label: "Serif" },
  { value: "sans", label: "Sans" },
  { value: "mono", label: "Mono" },
];

const READING_MODES: { value: ReadingMode; label: string }[] = [
  { value: "paginated", label: "Paginated" },
  { value: "scrolled", label: "Scrolled" },
];

const VIEWS: { value: LibraryViewMode; label: string }[] = [
  { value: "grid", label: "Grid" },
  { value: "list", label: "List" },
];

export function SettingsView({ settings, health, onChange, onBack }: SettingsViewProps) {
  return (
    <div className="main-container" style={{ maxWidth: 720 }}>
      <div className="toolbar" style={{ justifyContent: "space-between" }}>
        <h1 style={{ margin: 0, fontSize: "1.45rem" }}>Settings</h1>
        <button className="btn" onClick={onBack}>
          Back to Library
        </button>
      </div>

      <div className="settings-card">
        <h2>Reader Appearance</h2>
        <div className="control-group">
          <label>Theme</label>
          <div className="segmented">
            {THEMES.map((t) => (
              <button
                key={t.value}
                type="button"
                className={`btn ${settings.theme === t.value ? "btn-active" : ""}`}
                onClick={() => onChange({ ...settings, theme: t.value })}
              >
                {t.label}
              </button>
            ))}
          </div>
        </div>

        <div className="control-group">
          <label>Font Family</label>
          <div className="segmented">
            {FONTS.map((f) => (
              <button
                key={f.value}
                type="button"
                className={`btn ${settings.font_family === f.value ? "btn-active" : ""}`}
                onClick={() => onChange({ ...settings, font_family: f.value })}
              >
                {f.label}
              </button>
            ))}
          </div>
        </div>

        <div className="control-group">
          <label>
            <span>Font Size</span>
            <span>{settings.font_size_px}px</span>
          </label>
          <input
            type="range"
            min={12}
            max={32}
            step={1}
            style={{ width: "100%" }}
            value={settings.font_size_px}
            onChange={(e) => onChange({ ...settings, font_size_px: Number(e.target.value) })}
          />
        </div>

        <div className="control-group">
          <label>
            <span>Line Height</span>
            <span>{settings.line_height.toFixed(1)}</span>
          </label>
          <input
            type="range"
            min={1.2}
            max={2.4}
            step={0.1}
            style={{ width: "100%" }}
            value={settings.line_height}
            onChange={(e) => onChange({ ...settings, line_height: Number(e.target.value) })}
          />
        </div>

        <div className="control-group">
          <label>
            <span>Reading Width</span>
            <span>{settings.max_width_px}px</span>
          </label>
          <input
            type="range"
            min={520}
            max={1200}
            step={20}
            style={{ width: "100%" }}
            value={settings.max_width_px}
            onChange={(e) => onChange({ ...settings, max_width_px: Number(e.target.value) })}
          />
        </div>

        <div className="control-group">
          <label>Default Ebook Reading Mode</label>
          <div className="segmented">
            {READING_MODES.map((m) => (
              <button
                key={m.value}
                type="button"
                className={`btn ${settings.reading_mode === m.value ? "btn-active" : ""}`}
                onClick={() => onChange({ ...settings, reading_mode: m.value })}
              >
                {m.label}
              </button>
            ))}
          </div>
        </div>

        <div className="control-group" style={{ marginBottom: 0 }}>
          <label>Default Library View</label>
          <div className="segmented">
            {VIEWS.map((v) => (
              <button
                key={v.value}
                type="button"
                className={`btn ${settings.library_view === v.value ? "btn-active" : ""}`}
                onClick={() => onChange({ ...settings, library_view: v.value })}
              >
                {v.label}
              </button>
            ))}
          </div>
        </div>
      </div>

      {health && (
        <div className="settings-card">
          <h2>Server Status & Capabilities</h2>
          <div style={{ display: "grid", gap: "0.45rem", fontSize: "0.9rem" }}>
            <div>
              <strong>Version:</strong> {health.version}
            </div>
            <div>
              <strong>Auth:</strong> {health.auth_enabled ? "Password enabled" : "Disabled (LAN/Local)"}
            </div>
            <div>
              <strong>Reflowable Ebooks:</strong> EPUB, MOBI, AZW3, FB2 (Ready)
            </div>
            <div>
              <strong>Markdown / Mermaid / TXT:</strong> Ready
            </div>
            <div>
              <strong>CBR Comic Extractor:</strong>{" "}
              {health.capabilities.cbr_available
                ? `Available (${health.capabilities.cbr_tool})`
                : "Missing (install unrar, unar, or bsdtar)"}
            </div>
          </div>
          <p style={{ margin: "0.85rem 0 0", fontSize: "0.82rem", color: "var(--text-muted)" }}>
            Library folders, upload path, and server host/port are configured in server-side{" "}
            <code>config.yaml</code>.
          </p>
        </div>
      )}
    </div>
  );
}
