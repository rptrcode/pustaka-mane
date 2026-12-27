# Troubleshooting Guide — Pustaka Mane

This guide records non-trivial bugs, dependency conflicts, environment quirks, and operational issues encountered during development and self-hosting.

Format for each entry: **Symptoms → Root Cause → Fix → Prevention / Verification**.

---

## Known Environment Prerequisites

### CBR (RAR) extraction requires system `unrar` or `bsdtar`

- **Symptoms:** Scanning or opening `.cbr` comic archives fails with `rarfile.RarCannotExec` or `Cannot find working tool`.
- **Root Cause:** Python's `rarfile` library delegates RAR decompression to an external binary (`unrar`, `unar`, or `bsdtar`).
- **Fix:** Install `unrar` (or `unar` / `libarchive-tools` for `bsdtar`) on the host OS (e.g., `sudo apt install unrar` or `sudo apt install unar`).
- **Prevention / Verification:** Check tool availability at server startup (logged clearly on boot and surfaced in `/api/health` capabilities) and verify with a sample `.cbr` fixture test.

---

*(Add new resolved issues below, consolidating entries that share a root cause.)*
