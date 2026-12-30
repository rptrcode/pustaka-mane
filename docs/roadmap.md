# Roadmap — Pustaka Mane

## Target Architecture Components

| Component | Technology | Responsibility |
| :--- | :--- | :--- |
| **Backend API & Scanner** | Python 3.12+, FastAPI, SQLite, `watchdog` | Library indexing, uploads, metadata/cover extraction, comic page streaming, sync API, static PWA hosting |
| **Format Extractors** | `PyMuPDF`, `Pillow`, `rarfile`, `py7zr`, `zipfile` | Cover thumbnails, EPUB/MOBI/PDF/MD metadata, `ComicInfo.xml` parsing, on-demand comic page streaming |
| **Frontend PWA** | React, TypeScript, Vite, `vite-plugin-pwa` | Responsive library UI, unified reader shell, Settings screen, installable offline PWA |
| **Reader Engines** | `foliate-js`, `PDF.js`, `markdown-it` + `DOMPurify` | Native rendering for EPUB/MOBI/AZW3/FB2, PDF, Markdown/TXT, and streamed comic pages |
| **Colab GPU Worker** | `google-colab-cli` (`colab`), `colab/colorize_comic.py` | Remote L4 GPU comic B&W page colorization (auto-skipping existing color pages), background job queue & PWA notifications |
| **Offline Layer** | Workbox, `OPFS` / `IndexedDB` | App shell precaching, explicit book/comic downloads, offline progress & annotation sync queue |

---

## Delivery Phases

### Phase 0: Foundation, Config, PWA Shell & Markdown Reader (`Done`)
- **Scope:**
  - Initialize Git repo, `.gitignore`, `config.example.yaml`, and backend/frontend project structures.
  - FastAPI app with YAML config loader (env overrides), SQLite initialization (`app_settings`, `books`, `reading_progress`), `/api/health` (including `cbr_available` check), `/api/settings`, optional single-user auth middleware, and production static mount for `frontend/dist`.
  - React + TypeScript + Vite + `vite-plugin-pwa` installable shell connected to `/api/health` and `/api/settings` (Settings screen).
  - End-to-end **Markdown (`.md`) & Plain Text (`.txt`)** support: folder scan + drag-and-drop upload, `markdown-it` + `DOMPurify` + `highlight.js` rendering, heading TOC, themes/typography controls, and scroll progress sync.
- **Exit checks:**
  - [x] Backend `pytest` passes for config loading, health, auth toggle, settings persistence, `.md` scan/upload/streaming, and reading progress.
  - [x] `npm run build` produces a valid PWA bundle (`manifest.webmanifest` + Service Worker) served cleanly by FastAPI.
  - [x] App is installable as a PWA in desktop/mobile browser.

### Phase 1: Library Ingestion, Metadata & Organization
- **Scope:**
  - Recursive scanner + debounced `watchdog` live watcher (with configurable `ignore_dirs`) for read-only `library_dirs` and managed `upload_dir` (dual-source ingestion), plus named watch sources with virtual folder browsing (see [docs/notes-and-watch-folders.md](notes-and-watch-folders.md)).
  - Metadata & cover extractors for `EPUB`, `MOBI`/`AZW3`, `FB2`, `PDF`, `MD`/`TXT`, and `CBR`/`CBZ`/`CB7` (including `ComicInfo.xml` and sidecar `metadata.opf` fallback).
  - Library UI: responsive grid/list views, cover cards, search, filters (format, reading status, shelf, tag, series), book detail drawer, and drag-and-drop upload.
  - Shelves/Collections, Tags, Series grouping, and Reading Status (`Unread` / `Reading` / `Finished`).
  - Comics & Manga groups original and colorized editions by volume in series and flat views; opening a grouped volume lets the reader choose an edition.
  - Selected comic volumes can queue as one Colab batch across series; network transfers overlap GPU work in the reused session.
- **Exit checks:**
  - Scanning a mixed test library (EPUB, MOBI, PDF, MD, CBZ, CBR) populates titles, authors/series, covers, and formats without modifying source files.
  - Uploading a book via PWA indexes it immediately and displays it in the library.
  - Creating/editing shelves, tags, and status persists across refreshes.

### Phase 2: Reflowable (`foliate-js`) & Markdown/TXT Reader (`Done`)
- **Scope:**
  - Unified reader routing between `FoliateReader` and `MarkdownReader`.
  - `FoliateReader` for `EPUB`, `MOBI`, `AZW3/KF8`, and `FB2` (paginated & scrolled modes, nested TOC, in-book search, CFI progress tracking, cached WebP cover thumbnails).
  - `MarkdownReader` for `.md`, `.mmd`/`.mermaid`, and `.txt` (`markdown-it` + `DOMPurify` + `highlight.js` + lazy theme-aware `mermaid` + heading TOC + scroll progress).
  - Shared Reader Controls: themes (`Light`, `Sepia`, `Dark`, `OLED`), font family/size, margins/width, line height, and reading mode — synced via `/api/settings`.
  - Reading progress sync (`GET/PUT /api/books/{id}/progress`).
- **Exit checks:**
  - [x] Opening EPUB, MOBI/AZW3, FB2, and Markdown/Mermaid files renders cleanly with metadata & cover thumbnails.
  - [x] Changing theme/font/reading mode updates the reader immediately and persists across devices via `/api/settings`.
  - [x] Closing and reopening a book restores the saved CFI/scroll location.

### Phase 3: PDF (`PDF.js`) & Comic Streaming (`CBR`/`CBZ`/`CB7`) Reader (`Done`)
- **Scope:**
  - `PdfReader` using `pdfjs-dist` with Vite-bundled worker, high-DPI canvas + selectable text layer, outline/TOC, fit-width/fit-page/zoom controls, and page progress sync.
  - Backend comic page manifest & streaming endpoints (`/api/books/{id}/pages`, `/api/books/{id}/pages/{n}`) for `.cbz`, `.cbr` (`unrar`), and `.cb7` (`py7zr`) with natural page sorting, `ComicInfo.xml` parsing, and adjacent-page prefetching.
  - `ComicReader` supporting Single-page, Double-page spread, Vertical webtoon strip, LTR/RTL (manga) reading direction, fit-height/fit-width/original scaling, and tap/keyboard navigation.
- **Exit checks:**
  - [x] PDFs render with working outline, zoom/fit modes, selectable text layer, cached cover thumbnail, and page restoration.
  - [x] `.cbz`, `.cbr`, and `.cb7` comics stream pages on demand with natural sorting and switch cleanly between single, double, RTL, and webtoon modes.

### Phase 4: Offline PWA Downloads & Sync Queue
- **Scope:**
  - Browser storage manager (`OPFS` with `IndexedDB` fallback) for explicit "Download for Offline" per book/comic + auto-caching of the currently open book.
  - Offline library metadata & cover cache so the library remains browsable without network.
  - Offline mutation queue in `IndexedDB` for reading progress, bookmarks, and highlights with automatic sync on reconnect (`updated_at` last-write-wins for progress).
  - Storage management panel in Settings (view downloaded books, total size, clear individual/all offline downloads).
- **Exit checks:**
  - With network disabled (airplane mode / DevTools Offline), the installed PWA launches, opens a downloaded EPUB, PDF, and comic, records new reading progress, and syncs it to the backend once back online.

### Phase 5: Annotations, Markdown Export & Reading Statistics
- **Scope:**
  - Bookmarks across all formats (reflowable CFI, PDF page, comic page, Markdown heading/offset).
  - Highlights & Notes (color tags + note editor) with per-book and global annotations view.
  - **Highlights & Notes Markdown Export** (`/api/books/{id}/highlights/export.md` + one-click copy/download in UI).
  - **Reading Statistics:** session tracking (`reading_sessions`), dashboard showing total reading time, daily/weekly trends, streaks, and books finished.
  - `systemd --user` service unit template & deployment guide for native Linux self-hosting.
- **Exit checks:**
  - Creating, editing, and deleting bookmarks/highlights syncs across devices and exports cleanly formatted Markdown.
  - Reading sessions accumulate accurately and render in the Reading Stats view.
  - Service runs cleanly under `systemd --user` serving the built PWA.

---

## References

- [docs/architecture.md](architecture.md)
- [docs/features.md](features.md)
- [docs/ideas.md](ideas.md)
- [TROUBLESHOOTING.md](../TROUBLESHOOTING.md)
