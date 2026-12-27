# Ideas & Parking Lot — Pustaka Mane

Uncommitted ideas and future enhancements live here so [roadmap.md](roadmap.md) and [features.md](features.md) stay focused on committed work.

## Graduation Workflow

`Capture` (added here as `Not planned`) → `Commit` (promoted into `docs/roadmap.md` and `docs/features.md` with clear scope & exit checks) → `Ship` (implemented, tested, marked `Done`).

---

## Short-Term Follow-On Candidates

- **Dockerfile & Docker Compose packaging:** Official container image with `unrar`/`bsdtar` preinstalled for NAS/VPS deployment.
- **Full-text search across the entire library (SQLite FTS5):** Background text extraction for EPUB/MD/PDF so users can search quotes across all books, not just inside the open book.
- **OPDS 1.2 / 2.0 Catalog Feed:** Expose `/opds` so e-ink devices and native apps (KOReader, Moon+ Reader, Panels) can browse and download directly from Pustaka Mane.
- **Text-to-Speech (TTS) / Read Aloud:** Browser Web Speech API integration for reflowable books and Markdown with active sentence highlighting.
- **In-Reader Dictionary / Lookup Popup:** Instant offline/online word definitions and Wikipedia lookup on text selection.
- **Comic Colorization — 3-Page Quick Preview:** Colorize 3 representative B&W pages (early/mid/late) in ~15s before committing a full 200-page volume to Colab.
- **Comic Reader — Instant B&W ↔ Colorized Toggle:** Link each `[Colorized]` copy to its source comic so a hotkey/button flips between original B&W and colorized on the exact same page.
- **Colab PDF → EPUB / MOBI Conversion (`pdf_to_epub` / `pdf_to_mobi`):** Reuse the Colab job queue to run layout-aware AI conversion (`marker-pdf`, Docling, or MinerU) on scanned/multi-column/technical PDFs → clean reflowable `.epub` (via `ebooklib`/`pandoc`) and optional `.mobi` (via `calibre` `ebook-convert`), plus a fast local CPU path (`PyMuPDF` + `ebooklib`) for simple text-native PDFs.

## Long-Term Candidates

- **Comic Colorization — Panel-by-Panel & Speech-Bubble Masking:** Segment manga panels with OpenCV so each panel is colorized independently (preventing cross-gutter color bleed), with explicit white speech-bubble/SFX masking.
- **Comic Colorization — Reference-Guided Diffusion & Quality Presets:** Add a `Quality` preset using `ColorizeDiffusion` or `ControlNet Lineart + IP-Adapter` on Colab L4 (optionally feeding the comic's own official color pages as style/character references for consistent characters/vehicles), plus opt-in LAB palette matching from the comic's own color pages.

- **Multi-user / Family Accounts:** Separate reading progress, shelves, highlights, and per-user library permissions.
- **Calibre `metadata.db` Direct Import / Sync:** Optional importer for existing Calibre libraries beyond sidecar `metadata.opf`.
- **KOReader Progress Sync Server:** Implement the KOSync API endpoint so e-ink readers sync reading position with the Pustaka Mane PWA.
- **DjVu Format Support:** Server-side page rendering (`ddjvu` / `djvulibre`) streamed through the same page viewer used for comics.
- **Custom Fonts Upload:** Allow uploading `.woff2`/`.ttf` fonts into the server so custom reading typefaces sync across devices.
- **Metadata Enrichment:** Optional lookup from Open Library / Google Books / ComicVine to fill missing covers, descriptions, and ISBNs.

## Open Design Questions (For Future Phases)

- Should comic offline caching store original images or downscaled WebP variants for mobile bandwidth/storage savings?
- For PDF highlights, should we anchor by page + text quote + bounding rectangles so highlights survive zoom changes cleanly?
