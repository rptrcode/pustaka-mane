# ADR-001: Native Hybrid Format Pipeline

- **Status:** Accepted
- **Date:** 2026-12-27

## Context

Pustaka Mane must support a wide set of reading formats in a browser PWA: **EPUB, MOBI/AZW3, FB2, PDF, Markdown/TXT, and CBR/CBZ/CB7 comics**. Handling all formats purely client-side via WebAssembly fails poorly on large `.cbr` (RAR) comic archives on mobile devices (high RAM usage, slow full-archive download before viewing page 1), while converting every ebook format server-side via Calibre adds a heavy external dependency and duplicates files.

## Decision

Adopt a **native hybrid rendering pipeline**:
1. **Reflowable ebooks (`EPUB`, `MOBI`, `AZW3/KF8`, `FB2`):** Render directly in the browser using **`foliate-js`** (no Calibre required).
2. **PDF (`PDF`):** Render in the browser using **`PDF.js`** with canvas + selectable text layer and HTTP byte-range streaming.
3. **Markdown (`.md`) & Plain Text (`.txt`):** Render in the browser with **`markdown-it` + `DOMPurify`** + syntax highlighting, sharing the book reader's typography and themes.
4. **Comics (`CBR`, `CBZ`, `CB7`):** Extract and stream individual pages on demand from the Python backend (`/api/books/{id}/pages/{n}`) using `rarfile`, `zipfile`, and `py7zr`, with frontend prefetching of adjacent pages.

## Consequences

- **Positive:** Zero Calibre dependency; instant page-1 loading even for 300 MB+ `.cbr` comics on mobile; consistent reader chrome via a shared `ReaderAdapter` interface.
- **Trade-offs:** Host machine needs `unrar` (or `unar`/`bsdtar`) installed for `.cbr` files; offline comic reading requires downloading individual pages into browser storage (`OPFS`/`IndexedDB`) rather than relying on a single client-side RAR WASM parser.
