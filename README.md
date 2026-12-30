# Pustaka Mane

**Pustaka Mane** (*"Book House"*) is a self-hosted, offline-capable Progressive Web App (PWA) for reading and organizing personal digital libraries across **EPUB, MOBI/AZW3, FB2, PDF, Markdown, Plain Text, and CBR/CBZ/CB7 comics**.

## Highlights

- **Multi-format native hybrid reading:**
  - **Reflowable ebooks (`EPUB`, `MOBI`, `AZW3/KF8`, `FB2`)** rendered in-browser via `foliate-js`.
  - **PDF documents (`PDF`)** rendered via `PDF.js` with selectable text layer, outline, and zoom/fit controls.
  - **Markdown (`.md`) & Plain Text (`.txt`)** rendered with `markdown-it` and syntax highlighting, sharing the book reader's themes and typography.
  - **Comics & Manga (`CBR`, `CBZ`, `CB7`)** streamed page-by-page from the backend for instant opening on mobile, with single-page, double-page spread, vertical webtoon, and RTL manga modes.
- **Dual-source ingestion:** Watch and scan existing local book/comic folders on disk without duplicating files, plus drag-and-drop uploads via the PWA into a managed inbox folder.
- **Offline-first PWA:** Installable on desktop and mobile; explicitly download books/comics for offline reading (`OPFS` / `IndexedDB`) with automatic caching of the active book and offline progress/annotation sync.
- **Personal library organization:** Shelves/Collections, Tags, Series grouping (`ComicInfo.xml`, `metadata.opf`, or folder fallback), and Reading Status (`Unread` / `Reading` / `Finished`).
- **Two-tier configuration:** Server/infrastructure settings live in gitignored `config.yaml` (backed by `config.example.yaml`), while user-facing reader preferences persist in SQLite (`app_settings` via `/api/settings`) and sync across devices.

## Architecture Overview

Pustaka Mane runs as a single self-hosted **Python (FastAPI + SQLite)** service that:
1. Indexes configured local library folders and manages uploaded books.
2. Extracts metadata, covers, and on-demand comic pages (`PyMuPDF`, `rarfile`, `py7zr`, `zipfile`, `Pillow`).
3. Serves the built **React + TypeScript + Vite (`vite-plugin-pwa`)** web application and REST API on a single origin.

See [docs/architecture.md](docs/architecture.md) for full system diagrams, module boundaries, schema design, and offline sync contracts.

## Quick Start (Local Development & Self-Hosting)

```bash
# 1. Copy server config template (optional — sensible defaults work out of the box)
cp config.example.yaml config.yaml

# 2. Build the PWA frontend
npm --prefix frontend install
npm --prefix frontend run build

# 3. Run the FastAPI server (serves both /api/* and the built PWA on http://127.0.0.1:8765)
.venv/bin/uvicorn backend.app.main:app --host 127.0.0.1 --port 8765
```

For hot-reloading frontend dev alongside FastAPI:
```bash
npm --prefix frontend run dev
```

## Development Status

**Current Stage:** Pre-release active development — **Phase 0 (Foundation & PWA)**, **Phase 2 (EPUB/MOBI/AZW3/FB2 + Markdown/Mermaid/TXT)**, and **Phase 3 (PDF.js + CBR/CBZ/CB7 streaming comics)** are complete. Next up: Phase 1 Library Organization (`watchdog`, Shelves, Tags, Series, Continue Reading) & Phase 4 Offline PWA Downloads & Sync Queue.

## Documentation

| Document | Purpose |
| :--- | :--- |
| [AGENTS.md](AGENTS.md) | Project-specific engineering conventions, config split, and pre-release development policy |
| [docs/architecture.md](docs/architecture.md) | Living design & architecture blueprint (system topology, contracts, schema, offline sync, ADR index) |
| [docs/roadmap.md](docs/roadmap.md) | Phased delivery roadmap (`Phase 0` – `Phase 5`) with scope and measurable exit checks |
| [docs/features.md](docs/features.md) | Master committed feature catalog and delivery status tracker |
| [docs/notes-and-watch-folders.md](docs/notes-and-watch-folders.md) | Read-only watch folder design & portable Markdown / Obsidian note conventions |
| [docs/ideas.md](docs/ideas.md) | Uncommitted ideas parking lot (OPDS, TTS, dictionary, FTS5, Docker, multi-user) |
| [docs/adr/001-hybrid-format-pipeline.md](docs/adr/001-hybrid-format-pipeline.md) | ADR-001: Native hybrid format rendering & server-streamed comics |
| [docs/adr/002-offline-storage-and-sync.md](docs/adr/002-offline-storage-and-sync.md) | ADR-002: Explicit offline downloads (`OPFS`/`IndexedDB`) and progress sync queue |
| [docs/adr/003-colab-transfer-pipeline.md](docs/adr/003-colab-transfer-pipeline.md) | ADR-003: Pipelined Colab transfers in one shared GPU session |
| [TROUBLESHOOTING.md](TROUBLESHOOTING.md) | Known issues, root causes, fixes, and verification steps |
