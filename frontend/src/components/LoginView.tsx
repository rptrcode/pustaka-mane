import { useState, type FormEvent } from "react";
import { t } from "../i18n";
import type { UiLanguage } from "../types";

interface LoginViewProps {
  lang: UiLanguage;
  onLogin: (password: string) => Promise<void>;
}

export function LoginView({ lang, onLogin }: LoginViewProps) {
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setBusy(true);
    try {
      await onLogin(password);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Login failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="login-card">
      <div style={{ display: "flex", alignItems: "center", gap: "0.6rem", marginBottom: "1rem" }}>
        <img src="/icon.svg" alt="" width={32} height={32} />
        <h1 style={{ margin: 0, fontSize: "1.35rem" }}>{t(lang, "brandName")}</h1>
      </div>
      <p style={{ marginTop: 0, color: "var(--text-muted)", fontSize: "0.9rem" }}>
        {t(lang, "loginPrompt")}
      </p>
      {error && <div className="banner error">{error}</div>}
      <form onSubmit={handleSubmit}>
        <div className="control-group">
          <label htmlFor="password">{t(lang, "loginPassword")}</label>
          <input
            id="password"
            type="password"
            className="search-input"
            style={{ width: "100%" }}
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            autoFocus
            required
          />
        </div>
        <button className="btn btn-primary" style={{ width: "100%" }} disabled={busy}>
          {busy ? t(lang, "loginSigningIn") : t(lang, "loginSubmit")}
        </button>
      </form>
    </div>
  );
}
