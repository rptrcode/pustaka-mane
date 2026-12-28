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
- **Fix:** [colab_runner.py](backend/app/colab_runner.py) supports optional chunked upload/download via `colab.transfer_chunk_kb` (default **`0` / disabled** for direct single transfers; set to e.g. `512`–`8192` KiB in `config.yaml` or `PUSTAKA_COLAB_TRANSFER_CHUNK_KB` on slower connections that hit the 30s write timeout), retries per transfer/chunk, reassembles on Colab/locally when enabled, and redacts `colab-runtime-proxy-token` from any error logs.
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


### Colab `colorize comic` exits with code 1 and no output or error message

- **Symptoms:** Upload and reassembly succeed, then the job fails immediately with `Colab command failed (colorize comic, exit 1): ` and zero `PUSTAKA_STAGE` or error lines printed.
- **Root Cause:** `colab exec` runs Python inside a Jupyter IPython kernel. Launching `colorize_comic.py` via `subprocess.call(...)` inherits raw OS file descriptors (`fd 1`/`fd 2`) instead of IPython's redirected `sys.stdout`/`sys.stderr` (Jupyter IOPub `stream`), so all child output and tracebacks are lost on the Colab VM. `google-colab-cli` then suppresses integer `SystemExit(1)` banners, leaving an empty error detail.
- **Fix:** [colab_runner.py](backend/app/colab_runner.py) (`build_colorize_exec_code`) now runs `colorize_comic.py` via `subprocess.Popen(..., stdout=subprocess.PIPE, stderr=subprocess.STDOUT)` and streams every line to `sys.stdout.write` + `sys.stdout.flush()`. Added optional `colab.debug_logs: true` (or `PUSTAKA_COLAB_DEBUG_LOGS=true`) to write full, token-redacted per-job transcripts under `<data_dir>/logs/colab/`.
- **Prevention / Verification:** Covered by `test_colab_exec_code_streams_child_stdout_and_stderr_through_sys_stdout` and `test_colab_optional_debug_logs_written_and_redacted` in [test_colab_jobs.py](backend/tests/test_colab_jobs.py).


### MangaColorizationV2 fails with `FileNotFoundError: 'denoising/models/net_rgb.pth'`

- **Symptoms:** Colab worker downloads `generator.zip` and fails during `MangaColorizator(...)` initialization with `FileNotFoundError: [Errno 2] No such file or directory: 'denoising/models/net_rgb.pth'`.
- **Root Cause:** Upstream `qweasdd/manga-colorization-v2` unconditionally instantiates `FFDNetDenoiser(device)` in `MangaColorizator.__init__` even when `apply_denoise=False`, and `net_rgb.pth` is hosted on Hugging Face alongside `generator.zip` rather than committed to the Git repo.
- **Fix:** [colorize_comic.py](colab/colorize_comic.py) (`ensure_model_repo`) now downloads `net_rgb.pth` into `/content/manga-colorization-v2/denoising/models/net_rgb.pth` and skips the unused `extractor.pth`.
- **Prevention / Verification:** Verified syntax with `python -m py_compile colab/colorize_comic.py` and backend suite via `pytest`.


### Colorized comic pages have purple/magenta cast and red-tinted speech-bubble text

- **Symptoms:** Colorized B&W manga pages exhibit blotchy purple/pink color casts, flesh-tinted robots/metal, blurred line art, and black speech-bubble text tinted red/purple.
- **Root Cause:** Three compounding issues in [colorize_comic.py](colab/colorize_comic.py): (1) passing `size=1280` (2.2× wider than `MangaColorizationV2`'s trained `576` width) shrunk the U-Net's effective receptive field, (2) setting `apply_denoise=False` left halftone screentone dots that the generator misread as purple/magenta textures, and (3) overwriting full RGB blurred original line art and tinted pure black text.
- **Fix:** Updated [colorize_comic.py](colab/colorize_comic.py) to run at native `--max-size 576` with FFDNet denoising enabled (`apply_denoise=True, denoise_sigma=25`), apply a gentle `--saturation 0.90` roll-off, and composite only the upscaled chroma (`Cb`/`Cr`) onto the sharp original grayscale luminance (`Y`) with smooth neutral protection on dark ink (`Y < 55`) and bright white paper/bubbles (`Y > 225`).
- **Prevention / Verification:** Covered by `test_colorize_chroma_composite_preserves_black_ink_white_paper_and_midtone_color` in [test_colab_jobs.py](backend/tests/test_colab_jobs.py).


### Style-Matched Colab job fails with `final_sigmas_type zero is not supported for algorithm_type deis`

- **Symptoms:** `--mode style` loads ControlNet and DreamShaper-8 successfully, then crashes in `DPMSolverMultistepScheduler.from_config(...)` with `ValueError: final_sigmas_type zero is not supported for algorithm_type deis`.
- **Root Cause:** `Lykon/dreamshaper-8` ships with `algorithm_type: "deis"` in its default scheduler config, which `DPMSolverMultistepScheduler.from_config(pipe.scheduler.config)` inherits and rejects under newer `diffusers` when `final_sigmas_type` defaults to `"zero"`.
- **Fix:** Explicitly pass `algorithm_type="dpmsolver++"` and `final_sigmas_type="sigma_min"` to `DPMSolverMultistepScheduler.from_config(...)` in [colab/colorize_comic.py](colab/colorize_comic.py).
- **Prevention / Verification:** Verified with `python -m py_compile colab/colorize_comic.py` and backend `pytest`.


### Style-Matched Colab job fails with `AttributeError: 'tuple' object has no attribute 'shape'` in `attention_processor.py`

- **Symptoms:** After loading DreamShaper-8, ControlNet, and IP-Adapter Plus, the first denoising step crashes in `diffusers/models/attention_processor.py` with `AttributeError: 'tuple' object has no attribute 'shape'`.
- **Root Cause:** Calling `pipe.enable_attention_slicing()` after `pipe.load_ip_adapter(...)` replaces `IPAdapterAttnProcessor2_0` with `SlicedAttnProcessor`, which cannot accept IP-Adapter's `(text_embeds, image_embeds)` tuple.
- **Fix:** Removed `pipe.enable_attention_slicing()` in [colab/colorize_comic.py](colab/colorize_comic.py) and used `pipe.enable_vae_slicing()` instead (safe with IP-Adapter; SD1.5 uses < 6 GB VRAM on T4/L4).
- **Prevention / Verification:** Verified with live 2-page Colab sample (`Page 4` color ref + `Page 24` B&W) and `pytest`.


### Orphaned `[?]` Colab session keeps burning CU and `colab stop --all` reports `No active sessions.`

- **Symptoms:** `colab usage` shows `Active assignments: 1` (e.g. `2.73/hr`), new L4 jobs fail with `Allocation refused (precondition failed)`, `colab stop --all` prints `[colab] No active sessions.`, and `colab sessions` lists `[?] gpu-l4-s-...`.
- **Root Cause:** When `colab new -s <name>` times out or is interrupted **after** Google assigns the GPU VM but **before** `google-colab-cli` saves `<name>` in its local session registry, the remote VM becomes an untracked `[?]` assignment. `colab stop --all` only stops locally tracked sessions, whereas `colab stop -s <endpoint_id>` terminates the remote endpoint directly.
- **Fix:** [colab_runner.py](backend/app/colab_runner.py) now parses `colab sessions` (`parse_colab_sessions`) and automatically terminates untracked `[?]` endpoints and stale `pustaka-*` sessions via `colab stop -s <target>` in pre-flight before `colab new`, on provision timeout, and in `finally:` teardown if named `colab stop` fails.
- **Prevention / Verification:** Covered by `test_colab_orphan_untracked_session_detection_and_cleanup` in [test_colab_jobs.py](backend/tests/test_colab_jobs.py).


### Colab job fails with `RuntimeError: Connection was lost.` right after `PUSTAKA_DONE /content/output_comic.cbz`

- **Symptoms:** Colorization finishes all pages and logs `PUSTAKA_DONE /content/output_comic.cbz`, then immediately fails with a `google-colab-cli` traceback in `execution.py:293` / `runtime.py:305` (`RuntimeError: Connection was lost.`), discarding the finished comic.
- **Root Cause:** With `colab.transfer_chunk_kb > 0`, `_download_file` launched a second `colab exec` (`prepare download`) immediately after `colorize comic` closed its Jupyter WebSocket. Both `prepare download` and `reassemble upload` ran with `retries=0`, so a transient Jupyter WebSocket drop on reconnect aborted the job.
- **Fix:** [colab_runner.py](backend/app/colab_runner.py) now pre-splits `/content/output_comic.cbz` into download chunks inside the same `colorize comic` `colab exec` session (`build_colorize_exec_code(..., download_chunk_size_bytes=...)`) so Step 4 downloads directly via HTTP `colab download` without reopening a WebSocket. Both `reassemble upload` (now atomic/idempotent) and fallback `prepare download` also retry with `cfg.upload_retries`, and `prepare download` falls back to direct HTTP `colab download` if WebSocket exec remains unavailable.
- **Prevention / Verification:** Covered by `test_colab_chunked_upload_and_download` and `test_colab_chunk_exec_retries_and_http_download_fallback` in [test_colab_jobs.py](backend/tests/test_colab_jobs.py).
