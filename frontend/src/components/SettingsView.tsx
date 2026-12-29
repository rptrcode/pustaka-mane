import { t } from "../i18n";
import type {
  AppSettings,
  ComicDirection,
  ComicFit,
  ComicLayout,
  CompletionSound,
  FontFamily,
  HealthResponse,
  LibraryViewMode,
  ReaderTheme,
  ReadingMode,
  ThemeStyle,
  UiLanguage,
} from "../types";

interface SettingsViewProps {
  settings: AppSettings;
  health: HealthResponse | null;
  onChange: (next: AppSettings) => void;
  onBack: () => void;
}

const LANGUAGES: { value: UiLanguage; label: string }[] = [
  { value: "kn", label: "ಕನ್ನಡ" },
  { value: "en", label: "English" },
];

export function SettingsView({ settings, health, onChange, onBack }: SettingsViewProps) {
  const lang = settings.ui_language ?? "kn";
  const sounds: { value: CompletionSound; label: string }[] = [
    { value: "off", label: "Off" },
    { value: "soft", label: "Soft beep" },
    { value: "bright", label: "Bright beep" },
    { value: "chime", label: "Three-note chime" },
    { value: "double", label: "Double beep" },
  ];

  function previewSound(sound: CompletionSound) {
    if (sound === "off") return;
    const context = new AudioContext();
    const pattern = sound === "soft" ? [[0, 520]] : sound === "bright" ? [[0, 1040]] :
      sound === "double" ? [[0, 820], [0.22, 820]] : [[0, 660], [0.13, 880], [0.26, 1100]];
    for (const [offset, frequency] of pattern) {
      const oscillator = context.createOscillator();
      const gain = context.createGain();
      const start = context.currentTime + offset;
      oscillator.frequency.value = frequency;
      gain.gain.setValueAtTime(0.0001, start);
      gain.gain.exponentialRampToValueAtTime(0.1, start + 0.015);
      gain.gain.exponentialRampToValueAtTime(0.0001, start + 0.12);
      oscillator.connect(gain);
      gain.connect(context.destination);
      oscillator.start(start);
      oscillator.stop(start + 0.13);
    }
    window.setTimeout(() => void context.close(), 700);
  }

  const themes: { value: ReaderTheme; label: string }[] = [
    { value: "light", label: t(lang, "themeLight") },
    { value: "sepia", label: t(lang, "themeSepia") },
    { value: "dark", label: t(lang, "themeDark") },
    { value: "oled", label: t(lang, "themeOled") },
  ];

  const themeStyles: { value: ThemeStyle; label: string; swatch: string }[] = [
    { value: "aurora", label: t(lang, "styleAurora"), swatch: "linear-gradient(135deg, #061318 45%, #14b8a6 55%)" },
    { value: "vivid", label: t(lang, "styleVivid"), swatch: "linear-gradient(135deg, #0f766e 45%, #db2777 55%)" },
    { value: "editorial", label: t(lang, "styleEditorial"), swatch: "linear-gradient(135deg, #f8f3ea 45%, #ea580c 55%)" },
    { value: "retro", label: t(lang, "styleRetro"), swatch: "linear-gradient(135deg, #281912 45%, #f59e0b 55%)" },
    { value: "midnight", label: t(lang, "styleMidnight"), swatch: "linear-gradient(135deg, #070614 45%, #8b5cf6 55%)" },
    { value: "minimal", label: t(lang, "styleMinimal"), swatch: "linear-gradient(135deg, #0c0c0e 45%, #fafafa 55%)" },
  ];

  const fonts: { value: FontFamily; label: string }[] = [
    { value: "serif", label: t(lang, "fontSerif") },
    { value: "sans", label: t(lang, "fontSans") },
    { value: "mono", label: t(lang, "fontMono") },
  ];

  const readingModes: { value: ReadingMode; label: string }[] = [
    { value: "paginated", label: t(lang, "modePaginated") },
    { value: "scrolled", label: t(lang, "modeScrolled") },
  ];

  const views: { value: LibraryViewMode; label: string }[] = [
    { value: "grid", label: t(lang, "viewGrid") },
    { value: "list", label: t(lang, "viewList") },
  ];

  const comicLayouts: { value: ComicLayout; label: string }[] = [
    { value: "single", label: t(lang, "comicSingle") },
    { value: "double", label: t(lang, "comicDouble") },
    { value: "webtoon", label: t(lang, "comicWebtoon") },
  ];

  const comicDirections: { value: ComicDirection; label: string }[] = [
    { value: "ltr", label: t(lang, "comicLtr") },
    { value: "rtl", label: t(lang, "comicRtl") },
  ];

  const comicFits: { value: ComicFit; label: string }[] = [
    { value: "fit-height", label: t(lang, "comicFitHeight") },
    { value: "fit-width", label: t(lang, "comicFitWidth") },
    { value: "original", label: t(lang, "comicOriginal") },
  ];

  return (
    <div className="main-container" style={{ maxWidth: 720 }}>
      <div className="toolbar" style={{ justifyContent: "space-between" }}>
        <h1 style={{ margin: 0, fontSize: "1.45rem" }}>{t(lang, "settingsTitle")}</h1>
        <button className="btn" onClick={onBack}>
          {t(lang, "backToLibrary")}
        </button>
      </div>

      <div className="settings-card">
        <h2>{t(lang, "languageSection")}</h2>
        <div className="control-group" style={{ marginBottom: 0 }}>
          <label>{t(lang, "uiLanguageLabel")}</label>
          <div className="segmented">
            {LANGUAGES.map((opt) => (
              <button
                key={opt.value}
                type="button"
                className={`btn ${lang === opt.value ? "btn-active" : ""}`}
                onClick={() => onChange({ ...settings, ui_language: opt.value })}
              >
                {opt.label}
              </button>
            ))}
          </div>
          <p style={{ margin: "0.55rem 0 0", fontSize: "0.82rem", color: "var(--text-muted)" }}>
            {t(lang, "uiLanguageHint")}
          </p>
        </div>
      </div>

      <div className="settings-card">
        <h2>Conversion notifications</h2>
        <div className="control-group">
          <label htmlFor="completion-sound">Sound when a conversion finishes</label>
          <div style={{ display: "flex", gap: "0.5rem", alignItems: "center" }}>
            <select
              id="completion-sound"
              className="btn"
              value={settings.completion_sound ?? "chime"}
              onChange={(event) => {
                const sound = event.target.value as CompletionSound;
                onChange({ ...settings, completion_sound: sound });
                previewSound(sound);
              }}
            >
              {sounds.map((sound) => <option key={sound.value} value={sound.value}>{sound.label}</option>)}
            </select>
            <button type="button" className="btn" onClick={() => previewSound(settings.completion_sound ?? "chime")}>
              Test sound
            </button>
          </div>
        </div>
      </div>

      <div className="settings-card">
        <h2>{t(lang, "readerAppearance")}</h2>
        <div className="control-group">
          <label>{t(lang, "themeLabel")}</label>
          <div className="segmented">
            {themes.map((item) => (
              <button
                key={item.value}
                type="button"
                className={`btn ${settings.theme === item.value ? "btn-active" : ""}`}
                onClick={() => onChange({ ...settings, theme: item.value })}
              >
                {item.label}
              </button>
            ))}
          </div>
        </div>

        <div className="control-group">
          <label>{t(lang, "themeStyleLabel")}</label>
          <div className="theme-style-grid">
            {themeStyles.map((st) => (
              <button
                key={st.value}
                type="button"
                className={`btn theme-style-btn ${(settings.theme_style ?? "aurora") === st.value ? "btn-active" : ""}`}
                onClick={() => onChange({ ...settings, theme_style: st.value })}
              >
                <span className="theme-swatch" style={{ background: st.swatch }} aria-hidden="true" />
                <span>{st.label}</span>
              </button>
            ))}
          </div>
        </div>

        <div className="control-group">
          <label>{t(lang, "fontFamilyLabel")}</label>
          <div className="segmented">
            {fonts.map((f) => (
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
            <span>{t(lang, "fontSizeLabel")}</span>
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
            <span>{t(lang, "lineHeightLabel")}</span>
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
            <span>{t(lang, "readingWidthLabel")}</span>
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
          <label>{t(lang, "readingModeLabel")}</label>
          <div className="segmented">
            {readingModes.map((m) => (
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
          <label>{t(lang, "libraryViewLabel")}</label>
          <div className="segmented">
            {views.map((v) => (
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

      <div className="settings-card">
        <h2>{t(lang, "comicDefaults")}</h2>
        <div className="control-group">
          <label>{t(lang, "comicLayoutLabel")}</label>
          <div className="segmented">
            {comicLayouts.map((l) => (
              <button
                key={l.value}
                type="button"
                className={`btn ${settings.comic_layout === l.value ? "btn-active" : ""}`}
                onClick={() => onChange({ ...settings, comic_layout: l.value })}
              >
                {l.label}
              </button>
            ))}
          </div>
        </div>

        <div className="control-group">
          <label>{t(lang, "comicDirectionLabel")}</label>
          <div className="segmented">
            {comicDirections.map((d) => (
              <button
                key={d.value}
                type="button"
                className={`btn ${settings.comic_direction === d.value ? "btn-active" : ""}`}
                onClick={() => onChange({ ...settings, comic_direction: d.value })}
              >
                {d.label}
              </button>
            ))}
          </div>
        </div>

        <div className="control-group" style={{ marginBottom: 0 }}>
          <label>{t(lang, "comicScalingLabel")}</label>
          <div className="segmented">
            {comicFits.map((f) => (
              <button
                key={f.value}
                type="button"
                className={`btn ${settings.comic_fit === f.value ? "btn-active" : ""}`}
                onClick={() => onChange({ ...settings, comic_fit: f.value })}
              >
                {f.label}
              </button>
            ))}
          </div>
        </div>
      </div>

      {health && (
        <div className="settings-card">
          <h2>{t(lang, "serverStatus")}</h2>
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
              <strong>PDF Reader:</strong> Ready (PDF.js + PyMuPDF covers)
            </div>
            <div>
              <strong>Comics:</strong> CBZ & CB7 Ready · CBR{" "}
              {health.capabilities.cbr_available
                ? `Ready (${health.capabilities.cbr_tool})`
                : "Missing (install unrar, unar, or bsdtar)"}
            </div>
            <div>
              <strong>Markdown / Mermaid / TXT:</strong> Ready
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
