# Architecture — Pustaka Mane

This is the living design and architecture blueprint for **Pustaka Mane**. It captures the current approved system topology, module boundaries, API contracts, data model, offline sync architecture, and Architecture Decision Records (`docs/adr/`).

---

## 1. System & Deployment Topology

Pustaka Mane runs as a single self-hosted **Python (FastAPI + SQLite)** server on Linux (native `venv`, `systemd --user` ready). In production, FastAPI serves both the REST API (`/api/*`) and the built **React + TypeScript + Vite** PWA static bundle (`frontend/dist`) from the same origin.

```mermaid
%%{init: {'theme': 'base', 'themeVariables': {'background': '#ffffff', 'lineColor': '#334155'}, 'flowchart': {'curve': 'stepAfter'}}}%%
flowchart LR
    classDef client fill:#c9971a,stroke:#9a7212,color:#ffffff
    classDef gateway fill:#2563eb,stroke:#1d4ed8,color:#ffffff
    classDef service fill:#f4d03f,stroke:#c9a215,color:#1f2937
    classDef auth fill:#dc2626,stroke:#b91c1c,color:#ffffff
    classDef store fill:#2c5282,stroke:#1a365d,color:#ffffff
    classDef external fill:#0f766e,stroke:#115e59,color:#ffffff

    subgraph ClientBoundary["Client Device (Desktop / Mobile Browser PWA)"]
        direction LR
        PWA["React + TS PWA\n(Library & Readers)"]:::client
        SW["Service Worker\n(Workbox App Shell)"]:::gateway
        OfflineStore[("OPFS / IndexedDB\n(Downloaded Books &\nSync Queue)")]:::store
        PWA --> SW
        PWA --> OfflineStore
    end

    subgraph ServerBoundary["Self-Hosted Server (Linux / FastAPI)"]
        direction LR
        API["FastAPI HTTP Server\n(/api/* + Static PWA)"]:::gateway
        AuthGuard["Optional Auth Middleware\n(Password + HttpOnly Cookie)"]:::auth

        subgraph DomainServices["Backend Domain Modules"]
            direction TB
            LibrarySvc["Library & Scanner Service\n(Watchdog + Metadata)"]:::service
            FormatSvc["Format & Comic Streamer\n(Covers + CBR/CBZ/CB7 Pages)"]:::service
            ColabSvc["Colab GPU Job Manager\n(Queue + colab CLI Runner)"]:::service
            ReaderSvc["Reading State & Stats\n(Progress, Highlights, Export)"]:::service
            SettingsSvc["Settings Service\n(/api/settings)"]:::service
        end

        subgraph Persistence["Persistence & Storage"]
            direction TB
            SQLite[("SQLite DB\n(Metadata, Progress,\nJobs, Settings)")]:::store
            ConfigYAML[("config.yaml\n(Server & Colab Config)")]:::store
            MediaDisk[("Local Disk\n(Library Folders,\nUpload Inbox, Covers)")]:::store
        end

        API --> AuthGuard
        AuthGuard --> LibrarySvc
        AuthGuard --> FormatSvc
        AuthGuard --> ColabSvc
        AuthGuard --> ReaderSvc
        AuthGuard --> SettingsSvc

        LibrarySvc --> SQLite
        LibrarySvc --> MediaDisk
        FormatSvc --> MediaDisk
        ColabSvc --> SQLite
        ColabSvc --> MediaDisk
        ReaderSvc --> SQLite
        SettingsSvc --> SQLite
        API --> ConfigYAML
    end

    ColabGPU["Google Colab L4 GPU\n(google-colab-cli +\nMangaColorizationV2)"]:::external

    PWA -->|"HTTPS / LAN / Tailscale\n(REST + File/Page Streams)"| API
    ColabSvc -->|"colab CLI\n(Host Keyring Auth)"| ColabGPU

    style ClientBoundary fill:#ffffff,stroke:#1d5fa7,stroke-width:2px,color:#0f4c81
    style ServerBoundary fill:#ffffff,stroke:#1d5fa7,stroke-width:2px,color:#0f4c81
    style DomainServices fill:#ffffff,stroke:#2b6cb0,stroke-width:1.5px,stroke-dasharray:5 4,color:#0f4c81
    style Persistence fill:#ffffff,stroke:#2b6cb0,stroke-width:1.5px,stroke-dasharray:5 4,color:#0f4c81
```

---

## 2. Backend Module Boundaries & Contracts (`backend/`)

The FastAPI backend is organized into clean domain modules with explicit boundaries:

| Module | Responsibility | Primary Dependencies |
| :--- | :--- | :--- |
| `config/` | Loads `config.yaml` (with `config.example.yaml` defaults + env var overrides) into typed Pydantic settings | `PyYAML`, `pydantic-settings` |
| `db/` | SQLite connection management, schema initialization, WAL mode, query helpers | `sqlite3` / `aiosqlite` |
| `auth/` | Optional single-user password verification, Argon2/PBKDF2 hash check, signed HttpOnly session cookie | `hashlib` / `argon2-cffi`, `itsdangerous` |
| `scanner/` | Recursive scan + `watchdog` filesystem watcher over configured `library_paths` and `upload_dir`; deduplication via content hash (`sha256`) & path tracking; never mutates source library folders | `watchdog` |
| `extractors/` | Per-format metadata & cover extraction: EPUB (OPF/cover), MOBI/AZW3 (PalmDOC/EXTH header & cover), PDF (`PyMuPDF`), Markdown/TXT (frontmatter/H1 title), Comics (`ComicInfo.xml` + first page thumbnail) | `PyMuPDF`, `Pillow`, `zipfile`, `rarfile`, `py7zr` |
| `comics/` | Archive page indexing (natural sort) and on-demand page streaming (`/api/books/{id}/pages/{n}`) with optional LRU disk thumbnail/page cache | `rarfile` (`unrar`/`bsdtar`), `zipfile`, `py7zr`, `Pillow` |
| `colab_runner` & `job_manager` | Single-worker background queue invoking host `google-colab-cli` (reusing host keyring auth, L4 GPU default) with `colab/colorize_comic.py` supporting 4 richness stages (`fast`, `balanced` high-resolution U-Net, `rich` draft diffusion, `style` full diffusion). Native color pages pass through unchanged, generated pages avoid palette grading, restore source ink/screentone detail, and preserve clean white outer margins. The worker overlaps uploads/downloads with serialized GPU work in one warm Colab session, with encoded-style tracking, zero-reupload re-encoding, duplicate-upload skip, and server directory batch conversion | `google-colab-cli` (`colab`), `sqlite3` |
| `tracker/` | Personal Book & Reading Tracker (`/api/tracker/books/*`) for physical, ebook, and audiobook shelves, page progress, ratings, lending tracker, quotes/notes (`book_notes`), and reading stats | `FastAPI`, `sqlite3` |
| `library/` | CRUD for books, shelves/collections, tags, series grouping, reading status, and file upload handling | `FastAPI` |
| `reading/` | Sync endpoints for reading progress (locator + percentage), bookmarks, highlights/notes, Markdown export, and reading session logs/stats | `FastAPI` |
| `settings/` | Persisted UI app settings (`GET/PUT /api/settings`) backed by SQLite `app_settings` | `FastAPI` |

### Core REST API Surface

- **System & Auth:**
  - `GET /api/health` — server health, version, and format capability flags (e.g., `cbr_available: true/false`)
  - `POST /api/auth/login`, `POST /api/auth/logout`, `GET /api/auth/status`
- **Library & Ingestion:**
  - `GET /api/books` — filter by `format`, `status`, `shelf_id`, `tag`, `series`, `q` (title/author search), `sort`
  - `GET /api/books/{id}`, `PATCH /api/books/{id}` (edit title/author/series/status), `DELETE /api/books/{id}` (removes uploaded file or hides/deletes index entry)
  - `POST /api/books/upload` — multipart upload into managed `upload_dir` organized by collection (`<Collection>/` for comics/series, `Books/` for standalone books) + immediate index
  - `POST /api/library/scan` — trigger manual rescan (also organizes legacy flat files inside `upload_dir` into `<Collection>/` and `<Collection>/Colorized/` without touching read-only `library_dirs`); `GET /api/library/scan/status`
  - `GET /api/books/{id}/cover` — cached WebP/JPEG cover thumbnail
  - `GET /api/books/{id}/file` — byte-range streaming (`Range` header supported) for `EPUB`, `MOBI`, `AZW3`, `FB2`, `PDF`, `MD`, `TXT`
  - `GET /api/books/{id}/pages` — comic page manifest (`page_count`, dimensions/filenames)
  - `GET /api/books/{id}/pages/{page_index}` — stream individual comic page image (supports `CBR`, `CBZ`, `CB7`)
- **Organization:**
  - `GET/POST/PATCH/DELETE /api/shelves`, `POST/DELETE /api/shelves/{id}/books/{book_id}`
  - `GET /api/series`, `GET /api/tags`
- **Reading Progress, Annotations & Stats:**
  - `GET/PUT /api/books/{id}/progress` — locator (`cfi`, `page`, `scroll_ratio`, `percent`, `updated_at`)
  - `GET/POST/PATCH/DELETE /api/books/{id}/bookmarks`
  - `GET/POST/PATCH/DELETE /api/books/{id}/highlights`
  - `GET /api/books/{id}/highlights/export.md` — download Markdown export of highlights & notes
  - `POST /api/stats/sessions`, `GET /api/stats/summary` — reading time, finished counts, streaks
- **Colab GPU Processing & Notifications:**
  - `POST /api/jobs/colab/upload` — upload comic archive (`.cbz`/`.cbr`/`.cb7`) into its collection folder and enqueue Colab L4/T4 colorization
  - `POST /api/jobs/colab/books/{book_id}` — enqueue an existing library comic without re-uploading
  - `POST /api/jobs/colab/directory` — batch-enqueue all comics in a server folder; all consecutive compatible pending jobs reuse **one** warm Colab GPU session and stop the VM automatically when the queue empties
  - `POST /api/jobs/colab/books/batch` — enqueue selected book IDs together, including volumes from different series, with one colorization style and GPU policy
  - `POST /api/jobs/cancel-all` — cancel all currently queued and active Colab jobs; the browser also clears files waiting in its local upload queue
  - The Colab worker gives each queued volume unique remote input and output paths. A bounded transfer pool stages the next upload during GPU work and downloads completed outputs directly while the next volume colorizes. Upload chunking is optional for large or unreliable transfers. GPU colorization remains serialized within one compatible session; the worker waits for transfers before closing or changing sessions. Completed files are indexed into their own series collection folders.
  - `GET /api/jobs`, `GET /api/jobs/{job_id}`, `POST /api/jobs/{job_id}/retry`, `POST /api/jobs/{job_id}/cancel`, `POST /api/jobs/mark-seen`
- **Personal Book Tracker (migrated from Smruthi):**
  - `GET /api/tracker/books/summary` — total, reading now, finished this year, pages read, lent out
  - `GET/POST /api/tracker/books`, `GET/PUT/DELETE /api/tracker/books/{id}` — physical/ebook/audiobook tracking, shelves, ratings, lending
  - `POST /api/tracker/books/{id}/notes`, `DELETE /api/tracker/books/{id}/notes/{note_id}` — quotes, notes, and chapter summaries
- **UI Settings:**
  - `GET/PUT /api/settings` — reader themes, typography, comic defaults, library view preferences

---

## 3. Data & Persistence Model (SQLite + Config Split)

### Two-Tier Configuration
1. **`config.yaml` (Server-side, gitignored; tracked template `config.example.yaml`):**
   - `server`: `host`, `port`, `cors_origins`
   - `paths`: `library_dirs` (list of read-only scan folders), `upload_dir` (managed inbox), `data_dir` (SQLite DB + cover cache)
   - `auth`: `enabled`, `password_hash`, `session_secret`, `session_ttl_days`
   - `scanner`: `scan_on_startup`, `watch_filesystem`, `cover_max_width`
2. **SQLite `app_settings` (UI-configurable via `/api/settings`):**
   - Single JSON document or key-value table storing user reader preferences (theme, font size/family, line height, margins, default comic layout/direction, library grid/list preference).

### Core SQLite Tables

- `books` — `id`, `file_path`, `source_type` (`scanned` | `uploaded`), `file_hash`, `file_size`, `format` (`epub`, `mobi`, `azw3`, `fb2`, `pdf`, `md`, `txt`, `cbr`, `cbz`, `cb7`), `title`, `author`, `series_name`, `series_index`, `description`, `language`, `page_count`, `cover_path`, `status` (`unread` | `reading` | `finished`), `added_at`, `updated_at`, `last_opened_at`
- `shelves` & `shelf_books` — custom collections
- `tags` & `book_tags` — freeform tagging
- `reading_progress` — `book_id` (PK), `locator_type` (`cfi` | `page` | `scroll`), `locator_value`, `progress_percent`, `updated_at`
- `bookmarks` — `id`, `book_id`, `locator_type`, `locator_value`, `label`, `created_at`
- `highlights` — `id`, `book_id`, `locator_type`, `locator_value`, `quote_text`, `note_text`, `color`, `created_at`, `updated_at`
- `reading_sessions` — `id`, `book_id`, `started_at`, `ended_at`, `duration_seconds`, `pages_or_percent_delta`
- `app_settings` — `key` (PK), `value_json`, `updated_at`

---

## 4. Client Architecture (React + TypeScript + Vite PWA)

The Comics & Manga screen groups the original comic and its colorized editions into one volume card in both the series and flat views. `comicEditions.ts` derives groups from the existing `BookSummary` source link, normalized title, series name, and volume index. The card opens an edition picker; each edition keeps its own book ID and reading progress. Comic filters select visible groups, while the picker receives all editions in each visible group.

### Reader Adapter Pattern

To keep the UI shell clean across diverse formats, all format-specific rendering sits behind a unified **`ReaderAdapter`** interface:

```mermaid
%%{init: {'theme': 'base', 'themeVariables': {'background': '#ffffff', 'lineColor': '#334155'}, 'flowchart': {'curve': 'stepAfter'}}}%%
flowchart LR
    classDef client fill:#c9971a,stroke:#9a7212,color:#ffffff
    classDef gateway fill:#2563eb,stroke:#1d4ed8,color:#ffffff
    classDef service fill:#f4d03f,stroke:#c9a215,color:#1f2937
    classDef store fill:#2c5282,stroke:#1a365d,color:#ffffff

    subgraph ReaderShell["Unified Reader Shell (React)"]
        direction LR
        Chrome["Reader Chrome\n(TOC, Search, Themes,\nBookmarks, Highlights)"]:::client
        Router["Format Router\n(Unified ReaderAdapter)"]:::gateway
        Chrome --> Router
    end

    subgraph Engines["Format Engines"]
        direction TB
        Foliate["FoliateAdapter\n(foliate-js:\nEPUB, MOBI, AZW3, FB2)"]:::service
        PDF["PdfAdapter\n(PDF.js:\nCanvas + Text Layer)"]:::service
        Markdown["MarkdownAdapter\n(markdown-it + Highlight:\nMD, TXT)"]:::service
        Comic["ComicAdapter\n(Page Streamer:\nCBR, CBZ, CB7)"]:::service
    end

    OfflineCache[("Local Book Storage\n(OPFS / IndexedDB)")]:::store

    Router --> Foliate
    Router --> PDF
    Router --> Markdown
    Router --> Comic

    Foliate --> OfflineCache
    PDF --> OfflineCache
    Markdown --> OfflineCache
    Comic --> OfflineCache

    style ReaderShell fill:#ffffff,stroke:#1d5fa7,stroke-width:2px,color:#0f4c81
    style Engines fill:#ffffff,stroke:#2b6cb0,stroke-width:1.5px,stroke-dasharray:5 4,color:#0f4c81
```

Each adapter implements common lifecycle & navigation hooks:
- `open(bookSource, initialLocator, settings)`
- `goTo(locator)`, `next()`, `prev()`
- `getToc()`, `search(query)`
- `applySettings(readerSettings)`
- Events: `onRelocate(locator, percent)`, `onSelectText(locator, text)`

### Offline Storage & Sync Architecture

1. **App Shell (`vite-plugin-pwa` / Workbox):** Precaches HTML/JS/CSS/icons so the PWA launches instantaneously offline.
2. **Downloaded Books (`OPFS` with `IndexedDB` fallback):**
   - **Auto-cache active book:** Opening a book caches its file (or current/upcoming comic pages) locally.
   - **Explicit "Download for Offline":** Users tap download on any book or comic; for comics, all pages are fetched and stored in local storage with a progress indicator and storage usage readout.
   - **Library metadata snapshot:** Latest library list, covers, shelves, and annotations are cached in `IndexedDB` so browsing works offline.
3. **Offline Sync Queue (`IndexedDB`):**
   - Progress updates, bookmarks, highlights, and reading sessions write locally first and enqueue a sync mutation.
   - On `online` event / app focus / background timer, the queue flushes to FastAPI using **last-write-wins (`updated_at`)** for reading progress and **ID-based upsert/delete** for bookmarks and highlights.

---

## 5. Security & Authentication Design

- **Optional Single-User Auth (`config.yaml`):**
  - When `auth.enabled: false` (default for localhost/LAN/Tailscale), all API routes are directly accessible.
  - When `auth.enabled: true` (for remote HTTPS / reverse-proxy access), users sign in once with a password; FastAPI issues a signed `HttpOnly`, `SameSite=Lax` (`Secure` over HTTPS) session cookie.
- **Content Sanitization:**
  - Markdown rendering runs through `DOMPurify` before DOM injection to prevent XSS from untrusted `.md` files.
  - `foliate-js` isolates book HTML/CSS inside sandboxed iframes.
- **Path Safety:**
  - All file access resolves strictly against indexed `book_id` records in SQLite; arbitrary filesystem paths are never accepted from client requests.

---

## 6. Architecture Decision Log (`docs/adr/`)

| ADR | Title | Status |
| :--- | :--- | :--- |
| [ADR-001](adr/001-hybrid-format-pipeline.md) | Native Hybrid Format Pipeline (`foliate-js` + `PDF.js` + `markdown-it` + Server-Streamed Comics) | Accepted |
| [ADR-002](adr/002-offline-storage-and-sync.md) | Explicit Offline Downloads (`OPFS`/`IndexedDB`) and Offline Mutation Sync Queue | Accepted |
| [ADR-003](adr/003-colab-transfer-pipeline.md) | Pipelined Colab Transfers in One GPU Session | Accepted |
