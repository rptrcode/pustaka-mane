# AGENTS.md — Pustaka Mane

Project-specific rules and conventions for coding agents working in this repository.

## Development Stage & Compatibility Policy

- **Pre-Release Active Development:** Pustaka Mane is not yet published or serving external multi-user customers.
- **No Backward-Compatibility Shims:** Do not add in-place SQLite schema migration chains, legacy API versioning, or fallback code for old unreleased dev clients. Update SQLite schemas, FastAPI endpoints, and React TypeScript clients cleanly together, and recreate disposable dev databases when schemas change.

## Architecture & Tech Stack

- **Backend (`backend/`):** Python 3.12+, FastAPI, SQLite (standard `sqlite3` / `aiosqlite`), `PyYAML`, `PyMuPDF`, `Pillow`, `rarfile`, `py7zr`, `watchdog`.
- **Frontend (`frontend/`):** React, TypeScript, Vite, `vite-plugin-pwa` (Workbox), `foliate-js`, `pdfjs-dist`, `markdown-it`.
- **Deployment Target:** Native Linux (`venv` + `systemd --user` ready) with FastAPI serving the built `frontend/dist` static bundle on the same origin in production.

## Configuration Split (Two-Tier)

1. **Server YAML (`config.yaml`, tracked `config.example.yaml`):**
   - Host, port, CORS origins (dev), library scan directories, upload inbox path, data/cache/SQLite paths, optional password auth & session TTL, scanner/watcher toggles.
   - Support environment-variable overrides for tests and systemd services.
   - Never expose infrastructure YAML fields for editing in the web UI.
2. **UI App Settings (`app_settings` table via `/api/settings`):**
   - Reader theme (`light`, `sepia`, `dark`, `oled`), font family/size, line height, margins, default reading mode (paginated/scrolled), comic defaults (single/double/webtoon, LTR/RTL, fit mode), default library view/sort.
   - Editable from the PWA **Settings** screen and synced across devices without server restarts.

## Key Engineering Conventions

- **Keep original library files untouched:** Scanned local library folders are treated as read-only sources (only the configured upload inbox folder receives uploaded files).
- **Consistent API contracts:** Keep FastAPI Pydantic schemas and frontend TypeScript API types strictly aligned.
- **Test before restarting or committing:** Run backend `pytest` and frontend type-check/build (`npm run build`) before restarting any local service or creating a local Git commit.
- **Keep docs living:** Update `docs/architecture.md`, `docs/features.md`, `docs/roadmap.md`, and `TROUBLESHOOTING.md` whenever major design choices ship or non-trivial issues are resolved.

## Key Project Documents

- [README.md](README.md)
- [docs/architecture.md](docs/architecture.md)
- [docs/roadmap.md](docs/roadmap.md)
- [docs/features.md](docs/features.md)
- [docs/ideas.md](docs/ideas.md)
- [TROUBLESHOOTING.md](TROUBLESHOOTING.md)
