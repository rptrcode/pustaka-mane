# Read-Only Watch Folders & Portable Markdown Notes — Pustaka Mane

This guide documents how Pustaka Mane indexes external folders without modifying source files, the planned design for live directory monitoring and virtual folder organization, and conventions for authoring portable Markdown / Obsidian-compatible notes.

---

## 1. Read-Only Directory Monitoring (`paths.library_dirs`)

### Current Behavior
- Configure one or more local directories under `paths.library_dirs` in `config.yaml` (see [config.example.yaml](../config.example.yaml)).
- Pustaka Mane scans those directories recursively on startup (`scanner.scan_on_startup: true`) and on manual rescan (`POST /api/library/scan`).
- **Supported formats:** `.md`, `.markdown`, `.mdown`, `.txt`, `.mmd`, `.mermaid`, `.epub`, `.mobi`, `.azw3`, `.kf8`, `.fb2`, `.pdf`, `.cbz`, `.cbr`, `.cb7`.
- **Strictly read-only:** Files indexed from `library_dirs` (`source_type = "scanned"`) are never moved, edited, renamed, or deleted on disk. Removing a scanned item in the UI only deletes its SQLite index entry.

### Planned Live Monitoring (`watchdog` — Phase 1)
- `scanner.watch_filesystem` is already present in `config.yaml` / `backend/app/config.py` and will be wired in FastAPI's `lifespan` using `watchdog`:
  - Automatically handles `created`, `modified`, `moved`, and `deleted` events in `library_dirs` and `upload_dir`.
  - Applies a short debounce (`~1–2s`) so editors and downloads finish writing before SHA-256 hashing and metadata extraction run.
  - Skips common noise directories via configurable `ignore_dirs` (e.g., `.git`, `node_modules`, `.venv`, `dist`, `__pycache__`) to prevent indexing build artifacts or exhausting Linux `inotify` watch limits.

---

## 2. Organizing Read-Only Imports for Viewing

Because read-only `library_dirs` are never reorganized on disk, Pustaka Mane uses **virtual, metadata-driven organization**:

### Recommended Approach: Named Watch Sources + Virtual Folder Browser
- Allow `paths.library_dirs` entries in `config.yaml` to be either plain paths or labeled watch sources (e.g., `path`, `label`, and optional `ignore_dirs`).
- Persist each indexed file's `source_label` and `relative_dir` (subfolder path relative to its watch root) in SQLite.
- Expose a **Source / Folder** breadcrumb and filter (collapsible folder tree on desktop, compact swipeable chips on mobile) with a clear **Read-Only** badge, while keeping the flat search/list view available.
- **Why:** Preserves your exact on-disk folder hierarchy (notes, project docs, PDFs, ebooks) without touching a single file on disk.

### Lightweight Alternative: Top-Level Auto-Collections
- Map each file's top-level subfolder name inside a watch root to a single virtual collection pill (similar to comic series grouping).
- Simpler UI, though nested subfolder hierarchies are flattened.

---

## 3. Portable Markdown / Obsidian Notes Guide

**Obsidian** vaults are simply folders of plain `.md` files with optional **YAML frontmatter** at the top — there is no proprietary database. Following standard conventions lets the exact same folder work seamlessly in **Pustaka Mane**, **Obsidian**, **VS Code**, **GitHub**, **MkDocs / Hugo**, and any future project.

Pustaka Mane's Markdown extractor (`backend/app/extractors.py`) already parses YAML frontmatter (`title`, `author`/`authors`, `description`/`summary`), falls back to the first `# Heading` or filename, and renders GitHub-Flavored Markdown, syntax-highlighted code blocks, and `mermaid` diagrams.

### Recommended Folder Layout

```text
~/notes/
├── projects/
│   ├── pustaka-mane/
│   │   ├── architecture-notes.md
│   │   └── colab-pipeline.md
│   └── home-lab/
│       └── caddy-reverse-proxy.md
├── books/
│   └── designing-data-intensive-applications.md
├── reference/
│   └── git-cheatsheet.md
└── assets/
    └── network-diagram.png
```

### Example 1: Technical / Project Note

````markdown
---
title: Caddy Reverse Proxy Setup
author: sptr
description: LAN + Tailscale HTTPS routing for self-hosted apps
tags: [homelab, networking, caddy]
created: 2026-12-30
updated: 2026-12-30
status: active
---

# Caddy Reverse Proxy Setup

## Request Flow

```mermaid
flowchart LR
  Client["Phone / Laptop"] --> Caddy["Caddy :443"]
  Caddy --> Pustaka["Pustaka Mane :8765"]
```

## Key Config

```caddyfile
pustaka.local {
  reverse_proxy 127.0.0.1:8765
}
```

## Related Notes
- [Git Cheatsheet](../reference/git-cheatsheet.md)
````

### Example 2: Book / Reading Note

```markdown
---
title: Designing Data-Intensive Applications — Notes
author: Martin Kleppmann
summary: Key takeaways on replication, partitioning, and stream processing
tags: [books, distributed-systems, architecture]
rating: 5
status: finished
---

# Designing Data-Intensive Applications

## Core Takeaways
- **Reliability, Scalability, Maintainability** are the three pillars of data systems.
- Prefer **idempotent consumers** and **explicit schemas** over ad-hoc JSON.

> "Data outlives code."
```

### Cross-Project Compatibility Checklist

1. **Use standard YAML frontmatter keys:** `title`, `author` (or `authors`), `description` (or `summary`), `tags`, `created`, `updated`, `status`.
2. **Use standard relative Markdown links** (`[Other Note](../reference/git-cheatsheet.md)`) rather than Obsidian-only `[[wikilinks]]` so links work in GitHub, VS Code, Obsidian, and web readers.
3. **Stick to GitHub-Flavored Markdown (GFM):** tables, task lists (`- [ ]`), fenced code blocks, and `mermaid` blocks; avoid tool-specific query blocks (e.g., Obsidian `dataview`) for shared/archival notes.
4. **Keep images in a sibling `assets/` folder** referenced by relative paths (`![diagram](../assets/network-diagram.png)`).
5. **Use lowercase `kebab-case.md` filenames** without spaces or special characters for clean URLs, Git history, and cross-platform sync.
