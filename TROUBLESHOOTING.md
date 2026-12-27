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

### Colab `upload` / `download` times out after 30s on large comic archives

- **Symptoms:** Uploading a multi-megabyte comic (e.g., 16 MB `.cbr`) via `colab upload` fails after ~30 seconds with `Upload failed: ('Connection aborted.', TimeoutError('The write operation timed out'))`.
- **Root Cause:** `google-colab-cli`'s `contents.py` uploads and downloads files as a single base64-encoded JSON HTTP payload via the Jupyter Contents API with a fixed ~30s socket write timeout and no `--timeout` CLI flag. A 16 MB archive expands to ~21 MB of JSON, exceeding the write timeout on typical upstream connections.
- **Fix:** [colab_runner.py](backend/app/colab_runner.py) automatically splits files larger than **3 MiB** (`DEFAULT_CHUNK_SIZE_BYTES`) into 3 MiB parts before `colab upload`, uploads each chunk with retries and in-place console progress, and reassembles them on Colab via `colab exec`. The same 3 MiB chunking is applied in reverse for downloading large colorized `.cbz` outputs.
- **Prevention / Verification:** Covered by `test_colab_chunked_upload_and_download` in [test_colab_jobs.py](backend/tests/test_colab_jobs.py); files `<= 3 MiB` continue using direct single-shot transfer.
