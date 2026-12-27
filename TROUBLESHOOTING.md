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

### Colab `upload` / `download` times out after 30s or hits `SSLEOFError` on multi-MB archives

- **Symptoms:** Uploading a multi-megabyte comic (or even a 3 MiB chunk) via `colab upload` fails after 30s with `TimeoutError('The write operation timed out')` or `SSLEOFError(8, '[SSL: UNEXPECTED_EOF_WHILE_READING]')`, while small files (e.g., 8 KB scripts) upload immediately.
- **Root Cause:** `google-colab-cli`'s `contents.py` sends the entire file as a single base64-encoded JSON `PUT` via `requests.request(..., timeout=(30, 300))`. The 30s connect timeout also bounds socket writes during TLS upload, and Colab's proxy can reset large single `PUT` bodies over residential connections.
- **Fix:** [colab_runner.py](backend/app/colab_runner.py) automatically splits transfers larger than `colab.transfer_chunk_kb` (default **512 KiB**, ~680 KiB base64 per request, configurable in `config.yaml`) into small parts for both `colab upload` and `colab download`, retries per chunk, reassembles on Colab/locally, and redacts `colab-runtime-proxy-token` from any error logs.
- **Prevention / Verification:** Covered by `test_colab_chunked_upload_and_download` and `test_colab_token_redaction` in [test_colab_jobs.py](backend/tests/test_colab_jobs.py).


### Colab job stuck on `Cancelling Colab runtime...`

- **Symptoms:** Clicking **Cancel** during a failing upload or retry backoff leaves the job stuck showing `Cancelling Colab runtime...` for several minutes.
- **Root Cause:** Three compounding issues in cancellation teardown: (1) `_watcher_loop` sent `SIGTERM` without escalating to `SIGKILL` when a subprocess blocked in a C-level TLS call, (2) `_run_checked` used uninterruptible `time.sleep(retry_wait_sec)`, (3) `colab stop` and `colab usage` in `finally:` had no timeout, and orphaned active rows without a live worker event were not transitioned to `cancelled`.
- **Fix:** [colab_runner.py](backend/app/colab_runner.py) now escalates `SIGTERM` → 3s → `SIGKILL`, waits on `cancel_event.wait(retry_wait_sec)` for instant wake-up during retry backoff, and bounds `colab stop` (`20s`) and `colab usage` (`15s`). [job_manager.py](backend/app/job_manager.py) immediately marks orphaned active jobs `cancelled` if no live worker owns them.
- **Prevention / Verification:** Covered by `test_colab_instant_cancel_during_retry_and_orphan_cancel` in [test_colab_jobs.py](backend/tests/test_colab_jobs.py).


### Colab `provision L4` hangs indefinitely with heartbeat lines

- **Symptoms:** Job console stays on `[colab hb] provision L4 | elapsed=4m+` with no output and never advances to retries or T4 fallback.
- **Root Cause:** `colab new` calls `assign_runtime(...)` synchronously with no CLI timeout flag; if Colab stalls assigning an L4 runtime, the subprocess hangs forever.
- **Fix:** Added `colab.provision_timeout_sec` (default `120`s) in [config.py](backend/app/config.py) and passed `timeout_sec` to `colab new` in [colab_runner.py](backend/app/colab_runner.py), running a defensive `colab stop` (`15s` timeout) on timeout before retrying or falling back to T4.
- **Prevention / Verification:** Covered by `test_colab_provision_timeout_triggers_stop_and_t4_fallback` in [test_colab_jobs.py](backend/tests/test_colab_jobs.py).
