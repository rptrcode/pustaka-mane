# Troubleshooting Guide — Pustaka Mane

This guide records non-trivial bugs, dependency conflicts, environment quirks, and operational issues encountered during development and self-hosting.

Format for each entry: **Symptoms → Root Cause → Fix → Prevention / Verification**.

---

## Known Environment Prerequisites

### Series Colab jobs open separate sessions or wait on transfers

- **Symptoms:** A series batch reprovisions Colab for each volume or the GPU sits idle during uploads and downloads.
- **Root Cause:** Jobs submitted separately can reach the worker before the rest are queued. Shared remote input, output, or chunk names prevent concurrent transfers.
- **Fix:** Submit selected book IDs through `/api/jobs/colab/books/batch` with one GPU policy. The worker uses unique remote paths and overlaps adjacent transfers while serializing GPU work. Different series can share the session when their GPU policy is compatible.
- **Verification:** `test_colab_batch_overlaps_transfers_with_gpu_work` and `test_colab_book_batch_reuses_session_across_series`.

### CBR (RAR) extraction requires system `unrar` or `bsdtar`

- **Symptoms:** Scanning or opening `.cbr` comic archives fails with `rarfile.RarCannotExec` or `Cannot find working tool`.
- **Root Cause:** Python's `rarfile` library delegates RAR decompression to an external binary (`unrar`, `unar`, or `bsdtar`).
- **Fix:** Install `unrar` (or `unar` / `libarchive-tools` for `bsdtar`) on the host OS (e.g., `sudo apt install unrar` or `sudo apt install unar`).
- **Prevention / Verification:** Check tool availability at server startup (logged clearly on boot and surfaced in `/api/health` capabilities) and verify with a sample `.cbr` fixture test.

---

### Colab `upload` / `download` times out after 30s or hits `SSLEOFError` on multi-MB archives

- **Symptoms:** Uploading a multi-megabyte comic (or even a 3 MiB chunk) via `colab upload` fails after 30s with `TimeoutError('The write operation timed out')` or `SSLEOFError(8, '[SSL: UNEXPECTED_EOF_WHILE_READING]')`, while small files (e.g., 8 KB scripts) upload immediately.
- **Root Cause:** `google-colab-cli`'s `contents.py` sends the entire file as a single base64-encoded JSON `PUT` via `requests.request(..., timeout=(30, 300))`. The 30s connect timeout also bounds socket writes during TLS upload, and Colab's proxy can reset large single `PUT` bodies over residential connections.
- **Fix:** [colab_runner.py](backend/app/colab_runner.py) supports optional chunked uploads via `colab.transfer_chunk_kb` (default **`0` / direct upload**, with automatic chunked fallback for large uploads that time out). Downloads always use a direct Colab HTTP transfer with bounded retries. Colab tokens are redacted from error logs.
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
- **Fix:** [colab_runner.py](backend/app/colab_runner.py) downloads `/content/output_comic.cbz` directly through `colab download` with bounded retries. No post-colorization WebSocket exec is needed. Chunking remains available for uploads, where large transfers may need it.
- **Prevention / Verification:** Covered by `test_colab_chunked_upload_and_download` and `test_colab_chunk_exec_retries_and_http_download_fallback` in [test_colab_jobs.py](backend/tests/test_colab_jobs.py).


### Colorized comic pages have white uncolored patches on characters' faces and backgrounds

- **Symptoms:** Colorized pages (especially in *Ghost in the Shell*) show stark white B&W patches over characters' faces, hair, shirts, or panel backgrounds while surrounding areas are colorized.
- **Root Cause:** `build_speech_bubble_mask` in [colab/colorize_comic.py](colab/colorize_comic.py) previously marked any enclosed white connected component with `>= 5` small dark blobs (`>= 3%` ink density) as a speech bubble and flooded the entire connected white component. Characters' faces (white skin + eyes, eyebrows, nose, mouth, wrinkles) satisfied that rule, and open/borderless speech bubbles leaked their white flood-fill directly into faces and panel backgrounds.
- **Fix:** Replaced connected-component flooding in `build_speech_bubble_mask` ([colab/colorize_comic.py](colab/colorize_comic.py)) with horizontal text-line validation (grouping uniform-height, white-surrounded comic letters into aligned rows and dialogue blocks). Compact closed bubbles still fill cleanly around lettering (including hollow counters `O/A/B/D/P/R`), while open/borderless bubbles restrict masking to tightly padded text-line regions so faces and backgrounds are never whitened.
- **Prevention / Verification:** Visually verified on pages 10–11 of *Ghost in the Shell v1 06* (0% face/background false positives) and covered by `test_speech_bubble_mask_fills_hollow_letter_counters` in [test_colab_jobs.py](backend/tests/test_colab_jobs.py).


### `Rich` / `Style` diffusion modes produce oversaturated neon colors, red faces, or green hair

- **Symptoms:** B&W manga pages colorized in `Rich` or `Style` mode show harsh contrast, neon green/blue blotches, red-masked faces, or green/blue hair on dense multi-panel pages.
- **Root Cause:** `colorize_page_style` previously used `StableDiffusionControlNetPipeline` (`txt2img` from 100% pure random noise) with high `ip_scale` (`0.45–0.50`) and only `12 steps` in `Rich` mode. On dense 6-panel pages, SD1.5 lacked a semantic color prior for small faces/hair and amplified chroma noise.
- **Fix:** Upgraded `Rich` and `Style` in [colab/colorize_comic.py](colab/colorize_comic.py) to a two-stage pipeline: Stage 1 runs `MangaColorizationV2` + gentle LAB palette transfer for semantically accurate skin/hair/clothing colors, and Stage 2 refines it with `StableDiffusionControlNetImg2ImgPipeline` at controlled denoising strength (`0.35` / `0.42`), lower `ip_scale` (`0.25` / `0.30`), gentler CFG (`4.0` / `4.5`), and natural-toned prompts.
- **Prevention / Verification:** Verified with `py_compile`, CPU `pytest`, and a live 4-page Colab comparison on pages 8–11 of *Ghost in the Shell v1 06*.


### RGB-scanned B&W manga pages are skipped as "already color" in all colorization modes

- **Symptoms:** Colorizing a comic (e.g., *Ghost in the Shell 1.5 - Human-Error Processor 01*) completes in `fast`, `balanced`, or `rich` mode while leaving almost all B&W pages uncolorized (`1 B&W colorized, 23 color kept`).
- **Root Cause:** `color_richness_score` in [colab/colorize_comic.py](colab/colorize_comic.py) previously used HSV saturation (`(max - min) / max`). On B&W manga pages saved as RGB JPEGs, tiny 2–4 level scanner/compression chroma noise on near-black ink (e.g., `RGB(12, 10, 9)`) divides by a tiny brightness value and produces high HSV saturation, tripping the color-page skip threshold and also skewing `pick_best_color_reference` toward dark/near-black pages.
- **Fix:** Replaced HSV saturation in `color_richness_score` ([colab/colorize_comic.py](colab/colorize_comic.py)) with perceptual CIE LAB chroma ($C^* = \sqrt{a^{*2} + b^{*2}}$) via `_rgb_to_lab`, classifying pages as grayscale when `mean_chroma < 4.0` and `vivid_ratio (C* >= 10) < 0.03`, and scoring color references by `mean_chroma * vivid_ratio`.
- **Prevention / Verification:** Covered by `test_color_richness_score_handles_rgb_bw_scans_and_picks_painted_reference` in [test_colab_jobs.py](backend/tests/test_colab_jobs.py) and validated across all 28 source comics in `data/uploads/`.
