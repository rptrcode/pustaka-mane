# Feature Catalog — Pustaka Mane

## Status Definitions

- **Done:** Implemented, verified with automated/manual checks, and documented.
- **In progress:** Actively being built.
- **Planned:** Committed in [docs/roadmap.md](roadmap.md) for an upcoming phase.
- **Deferred:** Temporarily postponed (see [docs/ideas.md](ideas.md) for uncommitted ideas).

---

## Master Backlog

| Feature area | Difficulty | Priority | Status | Feature slice | Current scope, status notes, or dependency |
| :--- | :--- | :--- | :--- | :--- | :--- |
| Foundation | Low | P0 | Done | Server YAML config (`config.yaml` + `config.example.yaml`) & SQLite bootstrap | Phase 0 complete; `PUSTAKA_*` env overrides + `/api/health` capability check (`cbr_available`) |
| Foundation | Low | P0 | Done | Persisted UI App Settings (`/api/settings` + Settings screen) | Phase 0 complete; reader themes, typography & library view synced across clients |
| Foundation | Medium | P0 | Done | Optional single-user password auth & session cookie | Phase 0 complete; toggleable via `config.yaml` (`PBKDF2-HMAC-SHA256` + signed HttpOnly cookie) |
| Foundation | Medium | P0 | Done | Installable React + TS + Vite PWA shell (`vite-plugin-pwa`) | Phase 0 complete; Workbox precaching + FastAPI static serving |
| Ingestion | Medium | P0 | In progress | Dual-source library scanner (`watchdog` folder watch + PWA upload) | Multi-format recursive folder scan (`library_dirs`, read-only) + PWA drag-and-drop upload shipped; debounced `watchdog` live watch, `ignore_dirs`, and named read-only watch sources with virtual folder browsing in Phase 1 (see [docs/notes-and-watch-folders.md](notes-and-watch-folders.md)) |
| Ingestion | High | P0 | Done | Multi-format metadata & cover extraction | EPUB, MOBI/AZW3, FB2, PDF (`PyMuPDF`), CBR/CBZ/CB7 (`ComicInfo.xml`), and MD/Mermaid/TXT metadata + cached WebP covers shipped |
| Library | Medium | P0 | In progress | Library browsing, search, filters & Continue Reading | Cover cards, search, format/status filters, grid/list view & progress bars shipped; Continue Reading shelf next |
| Library | Medium | P1 | Planned | Shelves/Collections, Tags, Series grouping & Reading Status | Phase 1; Reading Status & series metadata shipped; Shelves, Tags & Series grouping UI next |
| Reader (Books) | High | P0 | Done | Reflowable reader (`foliate-js`: EPUB, MOBI, AZW3, FB2) | Phase 2 complete; paginated/scrolled modes, nested TOC, in-book search, shared themes/typography, CFI progress sync |
| Reader (Docs) | Low | P0 | Done | Markdown (`.md`), Mermaid (`.mmd`/`.mermaid`) & Plain Text (`.txt`) reader | Shipped with Phase 0; `markdown-it` + `DOMPurify` + `highlight.js` + lazy theme-aware `mermaid` + heading TOC + scroll progress sync |
| Reader (UX) | Medium | P0 | Done | Shared reader themes & typography controls | Shipped; Light/Sepia/Dark/OLED, Serif/Sans/Mono, font size, line height, width, reading mode & comic defaults via `/api/settings` |
| Reader (PDF) | High | P0 | Done | PDF reader (`PDF.js`) | Phase 3 complete; high-DPI canvas + selectable text layer, outline/TOC, fit-width/fit-page/zoom, page progress sync |
| Reader (Comics) | High | P0 | Done | Server-streamed comic reader (`CBR`, `CBZ`, `CB7`) | Phase 3 complete; on-demand page streaming (`/pages/{n}`), single/double/webtoon, LTR/RTL manga, fit modes, adjacent prefetch |
| Processing (GPU) | High | P1 | Done | Colab L4 comic colorization & live job notifications | Reuses host `google-colab-cli` keyring auth (5 retries, L4 only / L4→T4 / T4 direct); dedicated **Comics & Manga** tab, 4 richness stages (`Fast` → `Balanced` high-resolution U-Net → `Rich` draft diffusion → `Style-Matched` full diffusion), native color pages pass through unchanged, generated pages avoid palette grading, restore source ink/screentone detail, and preserve clean white outer margins; one card per comic volume with an original/colorized edition picker, GPU policy and style selection in card, reader, and series colorization forms; selected volumes from one or multiple series enqueue together and overlap uploads/downloads with serialized GPU work in one warm Colab session, queue-wide cancellation, selectable conversion-finished beeps in Settings, zero-reupload re-encoding, duplicate-upload pre-check/ignore, and directory batch conversion |
| Book Tracker | Medium | P1 | Done | Personal Book & Reading Tracker (migrated from Smruthi) | `/api/tracker/books/*` + **Book Tracker** tab: physical/ebook/audiobook shelves, status/ratings/dates, `+10p` progress, lending tracker, quotes/notes/summaries & reading stats |
| Offline & Sync | High | P0 | Planned | Explicit "Download for Offline" + auto-cache active book (`OPFS`/`IndexedDB`) | Phase 4; includes comic page caching & storage manager UI |
| Offline & Sync | Medium | P0 | Planned | Offline progress & annotation sync queue | Phase 4; `IndexedDB` mutation queue with reconnect flush |
| Annotations | Medium | P1 | Planned | Bookmarks, highlights & notes across formats | Phase 5; synced per book with color tags and notes editor |
| Annotations | Low | P1 | Planned | Highlights & notes export to Markdown | Phase 5; `/api/books/{id}/highlights/export.md` + UI download/copy |
| Stats | Medium | P1 | Planned | Reading statistics & session tracking | Phase 5; reading time, streaks, finished books dashboard |
| Deployment | Low | P1 | Planned | Native Linux `systemd --user` unit & deployment docs | Phase 5; single-service self-hosting setup |
