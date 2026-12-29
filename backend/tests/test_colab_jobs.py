from __future__ import annotations

import io
import subprocess
import time
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from backend.app.colab_runner import ColabComicRunner
from backend.app.config import AppConfig, ColabConfig, PathsConfig, ScannerConfig
from backend.app.job_manager import append_console_line
from backend.app.main import create_app


def _make_sample_cbz_bytes() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        # Page 1: color red square
        color_img = Image.new("RGB", (64, 64), color=(220, 40, 40))
        b1 = io.BytesIO()
        color_img.save(b1, format="JPEG")
        zf.writestr("001.jpg", b1.getvalue())

        # Page 2: grayscale square
        bw_img = Image.new("L", (64, 64), color=128)
        b2 = io.BytesIO()
        bw_img.save(b2, format="JPEG")
        zf.writestr("002.jpg", b2.getvalue())
    return buf.getvalue()


def _wait_for_terminal_job(client: TestClient, job_id: str, timeout: float = 5.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        res = client.get(f"/api/jobs/{job_id}")
        assert res.status_code == 200
        body = res.json()
        if body["status"] in ("completed", "failed", "cancelled"):
            return body
        time.sleep(0.05)
    raise AssertionError(f"Job {job_id} did not finish within {timeout}s")


def _make_colab_client(
    tmp_path: Path,
    cmd_runner,
    *,
    allow_t4_fallback: bool = False,
) -> tuple[TestClient, Path]:
    lib_dir = tmp_path / "library"
    upload_dir = tmp_path / "uploads"
    data_dir = tmp_path / "data"
    worker_script = tmp_path / "colorize_comic.py"
    lib_dir.mkdir(parents=True, exist_ok=True)
    upload_dir.mkdir(parents=True, exist_ok=True)
    data_dir.mkdir(parents=True, exist_ok=True)
    worker_script.write_text("# mock worker\n", encoding="utf-8")

    cfg = AppConfig(
        paths=PathsConfig(
            library_dirs=[str(lib_dir)],
            upload_dir=str(upload_dir),
            data_dir=str(data_dir),
        ),
        scanner=ScannerConfig(scan_on_startup=True),
        colab=ColabConfig(
            enabled=True,
            cli_binary="colab",
            default_gpu="L4",
            allow_t4_fallback=allow_t4_fallback,
            provision_retries=0,
            provision_retry_wait_sec=0,
            upload_retries=0,
            upload_retry_wait_sec=0,
            heartbeat_interval_sec=0,
            worker_script=str(worker_script),
        ),
        base_dir=tmp_path,
    )
    runner = ColabComicRunner(cfg, cmd_runner=cmd_runner, sleep_fn=lambda _: None)
    app = create_app(cfg, colab_runner=runner)
    return TestClient(app), lib_dir


def test_colab_upload_colorize_and_notifications(tmp_path: Path) -> None:
    calls: list[list[str]] = []
    cbz_bytes = _make_sample_cbz_bytes()

    def fake_cmd(cmd: list[str], input_text: str | None = None) -> subprocess.CompletedProcess[str]:
        calls.append(cmd)
        sub = cmd[1]
        if sub == "exec":
            stdout = "\n".join(
                [
                    "PUSTAKA_STAGE Processing 2 pages on CUDA...",
                    "PUSTAKA_PROGRESS 1 2 1",
                    "PUSTAKA_PROGRESS 2 2 1",
                    "PUSTAKA_DONE /content/output_comic.cbz",
                ]
            )
            return subprocess.CompletedProcess(cmd, 0, stdout, "")
        if sub == "download":
            out_path = Path(cmd[-1])
            out_path.write_bytes(cbz_bytes)
            return subprocess.CompletedProcess(cmd, 0, "downloaded", "")
        return subprocess.CompletedProcess(cmd, 0, "ok", "")

    client, _ = _make_colab_client(tmp_path, fake_cmd)
    with client:
        res = client.post(
            "/api/jobs/colab/upload",
            files={"file": ("gits_01.cbz", cbz_bytes, "application/vnd.comicbook+zip")},
        )
        assert res.status_code == 201
        job = res.json()
        assert job["gpu_requested"] == "L4"

        done = _wait_for_terminal_job(client, job["id"])
        assert done["status"] == "completed"
        assert done["gpu_used"] == "L4"
        assert done["total_pages"] == 2
        assert done["processed_pages"] == 2
        assert done["skipped_color_pages"] == 1
        assert done["output_book_id"] is not None
        assert done["seen_at"] is None

        # Verify L4 provisioning and guaranteed stop cleanup
        assert any(c[1] == "new" and "--gpu" in c and "L4" in c for c in calls)
        assert any(c[1] == "stop" for c in calls)

        # Unread notification count should be 1 until marked seen
        list_res = client.get("/api/jobs")
        assert list_res.status_code == 200
        assert list_res.json()["unread_count"] == 1

        seen_res = client.post("/api/jobs/mark-seen")
        assert seen_res.status_code == 200
        assert seen_res.json()["marked_seen"] == 1
        assert client.get("/api/jobs").json()["unread_count"] == 0

        # Output colorized comic should be indexed in the library
        out_book = client.get(f"/api/books/{done['output_book_id']}")
        assert out_book.status_code == 200
        assert "Colorized" in out_book.json()["title"]


def test_colab_existing_library_book_and_l4_only_failure(tmp_path: Path) -> None:
    calls: list[list[str]] = []

    def fail_l4(cmd: list[str], input_text: str | None = None) -> subprocess.CompletedProcess[str]:
        calls.append(cmd)
        if cmd[1] == "new":
            return subprocess.CompletedProcess(cmd, 1, "", "L4 quota unavailable")
        return subprocess.CompletedProcess(cmd, 0, "ok", "")

    client, lib_dir = _make_colab_client(tmp_path, fail_l4, allow_t4_fallback=False)
    sample_cbz = lib_dir / "Ghost in the Shell 01.cbz"
    sample_cbz.write_bytes(_make_sample_cbz_bytes())
    sample_md = lib_dir / "notes.md"
    sample_md.write_text("# Notes\n", encoding="utf-8")

    with client:
        client.post("/api/library/scan")
        books = client.get("/api/books").json()
        comic = next(b for b in books if b["format"] == "cbz")
        md = next(b for b in books if b["format"] == "md")

        # Markdown cannot be queued for comic colorization
        bad_res = client.post(f"/api/jobs/colab/books/{md['id']}", json={})
        assert bad_res.status_code == 400

        # Existing comic can be queued; L4-only must NOT fall back to T4
        ok_res = client.post(f"/api/jobs/colab/books/{comic['id']}", json={})
        assert ok_res.status_code == 201
        failed = _wait_for_terminal_job(client, ok_res.json()["id"])
        assert failed["status"] == "failed"
        assert "L4 quota unavailable" in (failed["error_message"] or "")
        assert all("T4" not in c for c in calls)
        assert client.get("/api/jobs").json()["unread_count"] == 1
        assert sample_cbz.is_file()


def test_default_five_retries_and_inplace_console_collapse() -> None:
    assert ColabConfig().provision_retries == 5

    lines: list[str] = []
    append_console_line(lines, "PUSTAKA_STAGE Processing 10 pages...")
    append_console_line(lines, "PUSTAKA_PROGRESS 1 10 1")
    append_console_line(lines, "PUSTAKA_PROGRESS 2 10 1")
    append_console_line(lines, "PUSTAKA_PROGRESS 3 10 2")
    append_console_line(lines, "[12:00:00] [colab hb] colorize | elapsed=30s")
    append_console_line(lines, "[12:00:30] [colab hb] colorize | elapsed=1m00s")

    assert lines == [
        "[stage] Processing 10 pages...",
        "[progress] Page 3/10 (2 color kept)",
        "[12:00:30] [colab hb] colorize | elapsed=1m00s",
    ]


def test_retry_failed_l4_job_on_t4_and_l4_to_t4_fallback(tmp_path: Path) -> None:
    calls: list[list[str]] = []
    cbz_bytes = _make_sample_cbz_bytes()

    def l4_fails_t4_succeeds(
        cmd: list[str], input_text: str | None = None
    ) -> subprocess.CompletedProcess[str]:
        calls.append(cmd)
        sub = cmd[1]
        if sub == "new":
            if "L4" in cmd:
                return subprocess.CompletedProcess(cmd, 1, "", "L4 unavailable")
            return subprocess.CompletedProcess(cmd, 0, "T4 ready", "")
        if sub == "exec":
            return subprocess.CompletedProcess(
                cmd,
                0,
                "PUSTAKA_PROGRESS 1 2 0\nPUSTAKA_PROGRESS 2 2 1\n",
                "",
            )
        if sub == "download":
            Path(cmd[-1]).write_bytes(cbz_bytes)
            return subprocess.CompletedProcess(cmd, 0, "downloaded", "")
        return subprocess.CompletedProcess(cmd, 0, "ok", "")

    client, lib_dir = _make_colab_client(tmp_path, l4_fails_t4_succeeds, allow_t4_fallback=False)
    sample_cbz = lib_dir / "Akira 01.cbz"
    sample_cbz.write_bytes(cbz_bytes)

    with client:
        client.post("/api/library/scan")
        comic = client.get("/api/books").json()[0]

        # 1. Start L4-only -> fails
        j1 = client.post(
            f"/api/jobs/colab/books/{comic['id']}",
            json={"gpu": "L4", "allow_t4_fallback": False},
        ).json()
        failed = _wait_for_terminal_job(client, j1["id"])
        assert failed["status"] == "failed"

        # 2. Retry directly on T4 -> succeeds
        retry_res = client.post(
            f"/api/jobs/{j1['id']}/retry",
            json={"gpu": "T4", "allow_t4_fallback": False},
        )
        assert retry_res.status_code == 200
        done = _wait_for_terminal_job(client, j1["id"])
        assert done["status"] == "completed"
        assert done["gpu_used"] == "T4"
        assert "[progress] Page 2/2 (1 color kept)" in done["log_tail"]
        assert "[progress] Page 1/2" not in done["log_tail"]

        # 3. New job with L4 -> T4 fallback succeeds automatically on T4
        j2 = client.post(
            f"/api/jobs/colab/books/{comic['id']}",
            json={"gpu": "L4", "allow_t4_fallback": True},
        ).json()
        done2 = _wait_for_terminal_job(client, j2["id"])
        assert done2["status"] == "completed"
        assert done2["gpu_used"] == "T4"


def test_colab_usage_endpoint_and_console_quota_logging(tmp_path: Path) -> None:
    cbz_bytes = _make_sample_cbz_bytes()
    usage_calls = {"count": 0}

    def fake_cmd(cmd: list[str], input_text: str | None = None) -> subprocess.CompletedProcess[str]:
        sub = cmd[1]
        if sub == "usage":
            usage_calls["count"] += 1
            if usage_calls["count"] <= 2:
                return subprocess.CompletedProcess(
                    cmd,
                    0,
                    "Current balance: 99.59 compute units\nUsage rate: 0.00/hr\nActive assignments: 0\n",
                    "",
                )
            if usage_calls["count"] == 3:
                return subprocess.CompletedProcess(
                    cmd,
                    0,
                    "Current balance: 99.59 compute units\nUsage rate: 4.82/hr\nActive assignments: 1\n",
                    "",
                )
            return subprocess.CompletedProcess(
                cmd,
                0,
                "Current balance: 99.21 compute units\nUsage rate: 0.00/hr\nActive assignments: 0\n",
                "",
            )
        if sub == "exec":
            return subprocess.CompletedProcess(cmd, 0, "PUSTAKA_PROGRESS 2 2 1\n", "")
        if sub == "download":
            Path(cmd[-1]).write_bytes(cbz_bytes)
            return subprocess.CompletedProcess(cmd, 0, "ok", "")
        return subprocess.CompletedProcess(cmd, 0, "ok", "")

    client, _ = _make_colab_client(tmp_path, fake_cmd)
    with client:
        u = client.get("/api/jobs/colab/usage?refresh=true")
        assert u.status_code == 200
        body = u.json()
        assert body["available"] is True
        assert body["balance_cu"] == 99.59
        assert body["usage_rate_per_hr"] == 0.0
        assert body["active_assignments"] == 0

        res = client.post(
            "/api/jobs/colab/upload",
            files={"file": ("quota_test.cbz", cbz_bytes, "application/vnd.comicbook+zip")},
        )
        assert res.status_code == 201
        done = _wait_for_terminal_job(client, res.json()["id"])
        assert done["status"] == "completed"
        assert "[quota] Start: 99.59 CU" in done["log_tail"]
        assert "[quota] Runtime active (L4): 99.59 CU | rate=4.82/hr | active=1" in done["log_tail"]
        assert "[quota] End: 99.21 CU (-0.38 CU used)" in done["log_tail"]


def test_colab_chunked_upload_and_direct_download(tmp_path: Path) -> None:
    cbz_bytes = _make_sample_cbz_bytes()
    chunk_size = 512
    assert len(cbz_bytes) > chunk_size * 2

    uploaded_parts: dict[str, bytes] = {}
    exec_calls: list[str] = []

    def fake_cmd(cmd: list[str], input_text: str | None = None) -> subprocess.CompletedProcess[str]:
        sub = cmd[1]
        if sub == "upload":
            local_p = Path(cmd[-2])
            remote_p = cmd[-1]
            uploaded_parts[remote_p] = local_p.read_bytes()
            return subprocess.CompletedProcess(cmd, 0, "ok", "")
        if sub == "exec":
            code = input_text or ""
            exec_calls.append(code)
            if "Reassembled" in code:
                return subprocess.CompletedProcess(cmd, 0, "[upload] Reassembled\n", "")
            return subprocess.CompletedProcess(cmd, 0, "PUSTAKA_PROGRESS 2 2 1\n", "")
        if sub == "download":
            local_p = Path(cmd[-1])
            local_p.write_bytes(cbz_bytes)
            return subprocess.CompletedProcess(cmd, 0, "ok", "")
        return subprocess.CompletedProcess(cmd, 0, "ok", "")

    lib_dir = tmp_path / "library"
    upload_dir = tmp_path / "uploads"
    data_dir = tmp_path / "data"
    worker_script = tmp_path / "colorize_comic.py"
    lib_dir.mkdir(parents=True, exist_ok=True)
    upload_dir.mkdir(parents=True, exist_ok=True)
    data_dir.mkdir(parents=True, exist_ok=True)
    worker_script.write_text("# mock worker\n", encoding="utf-8")

    cfg = AppConfig(
        paths=PathsConfig(
            library_dirs=[str(lib_dir)],
            upload_dir=str(upload_dir),
            data_dir=str(data_dir),
        ),
        scanner=ScannerConfig(scan_on_startup=False),
        colab=ColabConfig(
            enabled=True,
            cli_binary="colab",
            default_gpu="L4",
            allow_t4_fallback=False,
            provision_retries=0,
            provision_retry_wait_sec=0,
            upload_retries=0,
            upload_retry_wait_sec=0,
            heartbeat_interval_sec=0,
            worker_script=str(worker_script),
        ),
        base_dir=tmp_path,
    )
    runner = ColabComicRunner(
        cfg, cmd_runner=fake_cmd, sleep_fn=lambda _: None, chunk_size_bytes=chunk_size
    )
    in_file = tmp_path / "big.cbz"
    out_file = tmp_path / "out.cbz"
    in_file.write_bytes(cbz_bytes)

    logs: list[str] = []
    result = runner.colorize_comic(
        input_path=in_file,
        output_path=out_file,
        on_log=logs.append,
    )
    assert result.gpu_used == "L4"
    # Reassembled upload parts equal original bytes
    part_keys = sorted(k for k in uploaded_parts if ".upload_part" in k)
    assert len(part_keys) == (len(cbz_bytes) + chunk_size - 1) // chunk_size
    assert b"".join(uploaded_parts[k] for k in part_keys) == cbz_bytes
    # Download uses one direct HTTP transfer regardless of the upload chunk size.
    assert out_file.read_bytes() == cbz_bytes
    assert any("[upload] Chunk" in line for line in logs)
    assert not any("[download] Chunk" in line for line in logs)
    # Only 2 exec calls are needed for upload reassembly and colorization.
    assert len(exec_calls) == 2


def test_colab_token_redaction_and_default_chunk_kb(tmp_path: Path) -> None:
    from backend.app.colab_runner import redact_colab_tokens

    assert ColabConfig().transfer_chunk_kb == 0
    raw = "url: /api/contents/foo?authuser=0&colab-runtime-proxy-token=eyJhbGci.secret.sig HF_TOKEN=hf_abc1234567890xyz"
    redacted = redact_colab_tokens(raw)
    assert "eyJhbGci" not in redacted
    assert "hf_abc1234567890xyz" not in redacted
    assert "colab-runtime-proxy-token=[REDACTED]" in redacted
    assert "HF_TOKEN=[REDACTED]" in redacted

    # Default (transfer_chunk_kb=0) uses direct upload/download with no prepare/reassemble exec calls
    exec_inputs: list[str] = []
    cbz_bytes = _make_sample_cbz_bytes()

    def direct_cmd(cmd: list[str], input_text: str | None = None) -> subprocess.CompletedProcess[str]:
        if cmd[1] == "exec":
            exec_inputs.append(input_text or "")
            return subprocess.CompletedProcess(cmd, 0, "PUSTAKA_PROGRESS 2 2 1\n", "")
        if cmd[1] == "download":
            Path(cmd[-1]).write_bytes(cbz_bytes)
            return subprocess.CompletedProcess(cmd, 0, "ok", "")
        return subprocess.CompletedProcess(cmd, 0, "ok", "")

    worker_script = tmp_path / "colorize_comic.py"
    worker_script.write_text("# mock\n", encoding="utf-8")
    in_file = tmp_path / "direct.cbz"
    out_file = tmp_path / "direct_out.cbz"
    in_file.write_bytes(cbz_bytes)

    cfg = AppConfig(
        colab=ColabConfig(enabled=True, cli_binary="colab", worker_script=str(worker_script)),
        base_dir=tmp_path,
    )
    ColabComicRunner(cfg, cmd_runner=direct_cmd, sleep_fn=lambda _: None).colorize_comic(
        input_path=in_file,
        output_path=out_file,
    )
    assert len(exec_inputs) == 1
    assert "Reassembled" not in exec_inputs[0]
    assert out_file.read_bytes() == cbz_bytes


def test_colab_instant_cancel_during_retry_and_orphan_cancel(tmp_path: Path) -> None:
    import threading
    from backend.app.colab_runner import ColabCancelledError

    cancel_ev = threading.Event()
    calls = {"n": 0}

    def fail_then_cancel(cmd: list[str], input_text: str | None = None) -> subprocess.CompletedProcess[str]:
        calls["n"] += 1
        # Trigger cancellation while inside retry backoff
        threading.Timer(0.05, cancel_ev.set).start()
        return subprocess.CompletedProcess(cmd, 1, "", "transient error")

    cfg = AppConfig(base_dir=tmp_path)
    runner = ColabComicRunner(cfg, cmd_runner=fail_then_cancel)
    t0 = time.monotonic()
    try:
        runner._run_checked(
            ["colab", "new"],
            label="provision L4",
            cancel_event=cancel_ev,
            retries=3,
            retry_wait_sec=60,
        )
        raise AssertionError("Expected ColabCancelledError")
    except ColabCancelledError:
        pass
    assert (time.monotonic() - t0) < 2.0
    assert calls["n"] == 1

    # Orphan active row (no live cancel event) should cancel immediately
    client, _ = _make_colab_client(tmp_path, lambda cmd, input_text=None: subprocess.CompletedProcess(cmd, 0, "ok", ""))
    with client:
        db = client.app.state.db
        with db.connect() as conn:
            conn.execute(
                """
                INSERT INTO processing_jobs (
                    id, source_title, source_filename, source_path,
                    job_type, status, gpu_requested, stage_message, created_at
                ) VALUES ('orphan-1', 'Test', 'test.cbz', '/tmp/test.cbz',
                          'comic_colorize', 'uploading', 'T4', 'Uploading...', '2026-12-27T00:00:00Z')
                """
            )
        res = client.post("/api/jobs/orphan-1/cancel")
        assert res.status_code == 200
        assert res.json()["status"] == "cancelled"


def test_colab_provision_timeout_triggers_stop_and_t4_fallback(tmp_path: Path) -> None:
    assert ColabConfig().provision_timeout_sec == 120
    calls: list[list[str]] = []
    cbz_bytes = _make_sample_cbz_bytes()

    def timeout_l4_succeed_t4(
        cmd: list[str], input_text: str | None = None
    ) -> subprocess.CompletedProcess[str]:
        calls.append(cmd)
        sub = cmd[1]
        if sub == "new":
            if "L4" in cmd:
                return subprocess.CompletedProcess(cmd, 124, "", "Command timed out after 120s")
            return subprocess.CompletedProcess(cmd, 0, "T4 ready", "")
        if sub == "exec":
            return subprocess.CompletedProcess(cmd, 0, "PUSTAKA_PROGRESS 2 2 1\n", "")
        if sub == "download":
            Path(cmd[-1]).write_bytes(cbz_bytes)
            return subprocess.CompletedProcess(cmd, 0, "ok", "")
        return subprocess.CompletedProcess(cmd, 0, "ok", "")

    client, lib_dir = _make_colab_client(tmp_path, timeout_l4_succeed_t4, allow_t4_fallback=True)
    (lib_dir / "TimeoutTest.cbz").write_bytes(cbz_bytes)
    with client:
        client.post("/api/library/scan")
        comic = client.get("/api/books").json()[0]
        job = client.post(
            f"/api/jobs/colab/books/{comic['id']}",
            json={"gpu": "L4", "allow_t4_fallback": True},
        ).json()
        done = _wait_for_terminal_job(client, job["id"])
        assert done["status"] == "completed"
        assert done["gpu_used"] == "T4"
        # Defensive stop called after L4 timeout AND final stop after T4 run
        stop_calls = [c for c in calls if c[1] == "stop"]
        assert len(stop_calls) >= 2


def test_colab_exec_code_streams_child_stdout_and_stderr_through_sys_stdout(tmp_path: Path) -> None:
    import contextlib
    import sys
    from backend.app.colab_runner import build_colorize_exec_code

    failing_worker = tmp_path / "failing_worker.py"
    failing_worker.write_text(
        "import sys\n"
        "print('PUSTAKA_STAGE Booting worker...', flush=True)\n"
        "print('Traceback: boom from stderr', file=sys.stderr, flush=True)\n"
        "raise SystemExit(1)\n",
        encoding="utf-8",
    )

    code = build_colorize_exec_code(
        str(failing_worker),
        str(tmp_path / "in.cbr"),
        str(tmp_path / "out.cbz"),
    )
    assert "subprocess.Popen" in code
    assert "stdout=subprocess.PIPE" in code
    assert "stderr=subprocess.STDOUT" in code

    # Execute in-process with redirected sys.stdout (simulating IPython IOPub stream)
    buf = io.StringIO()
    exit_code: int | None = None
    with contextlib.redirect_stdout(buf):
        try:
            exec(compile(code, "<colab_exec>", "exec"), {"__name__": "__main__"})
        except SystemExit as exc:
            exit_code = int(exc.code) if isinstance(exc.code, int) else 1

    captured = buf.getvalue()
    assert exit_code == 1
    assert "PUSTAKA_STAGE Booting worker..." in captured
    assert "Traceback: boom from stderr" in captured


def test_colab_optional_debug_logs_written_and_redacted(tmp_path: Path) -> None:
    cbz_bytes = _make_sample_cbz_bytes()

    def fake_cmd(cmd: list[str], input_text: str | None = None) -> subprocess.CompletedProcess[str]:
        sub = cmd[1]
        if sub == "exec":
            return subprocess.CompletedProcess(
                cmd,
                0,
                "PUSTAKA_STAGE Processing...\n"
                "url?colab-runtime-proxy-token=supersecret123\n"
                "PUSTAKA_PROGRESS 2 2 1\n",
                "",
            )
        if sub == "download":
            Path(cmd[-1]).write_bytes(cbz_bytes)
            return subprocess.CompletedProcess(cmd, 0, "ok", "")
        return subprocess.CompletedProcess(cmd, 0, "ok", "")

    worker_script = tmp_path / "colorize_comic.py"
    worker_script.write_text("# mock\n", encoding="utf-8")
    in_file = tmp_path / "in.cbz"
    in_file.write_bytes(cbz_bytes)

    # 1. Default (debug_logs=False) writes no log files
    cfg_off = AppConfig(
        paths=PathsConfig(data_dir=str(tmp_path / "data_off"), upload_dir=str(tmp_path / "up_off")),
        colab=ColabConfig(enabled=True, cli_binary="colab", worker_script=str(worker_script), debug_logs=False),
        base_dir=tmp_path,
    )
    ColabComicRunner(cfg_off, cmd_runner=fake_cmd, sleep_fn=lambda _: None).colorize_comic(
        input_path=in_file,
        output_path=tmp_path / "out_off.cbz",
    )
    assert not (tmp_path / "data_off" / "logs" / "colab").exists()

    # 2. Enabled (debug_logs=True) writes full redacted transcript
    cfg_on = AppConfig(
        paths=PathsConfig(data_dir=str(tmp_path / "data_on"), upload_dir=str(tmp_path / "up_on")),
        colab=ColabConfig(enabled=True, cli_binary="colab", worker_script=str(worker_script), debug_logs=True),
        base_dir=tmp_path,
    )
    logs: list[str] = []
    ColabComicRunner(cfg_on, cmd_runner=fake_cmd, sleep_fn=lambda _: None).colorize_comic(
        input_path=in_file,
        output_path=tmp_path / "out_on.cbz",
        on_log=logs.append,
    )
    log_dir = tmp_path / "data_on" / "logs" / "colab"
    log_files = list(log_dir.glob("*.log"))
    assert len(log_files) == 1
    assert any("[debug] Full Colab log:" in line for line in logs)
    content = log_files[0].read_text(encoding="utf-8")
    assert "JOB START" in content
    assert "CMD [colorize comic]:" in content
    assert "PUSTAKA_STAGE Processing..." in content
    assert "supersecret123" not in content
    assert "colab-runtime-proxy-token=[REDACTED]" in content
    assert "JOB COMPLETE" in content


def test_colorize_painted_composite_preserves_ink_margins_and_paints_panel_interiors() -> None:
    import sys

    from backend.app.colab_runner import build_colorize_exec_code

    colab_dir = str(Path(__file__).resolve().parents[2] / "colab")
    if colab_dir not in sys.path:
        sys.path.insert(0, colab_dir)
    import colorize_comic  # type: ignore[import-not-found]

    assert colorize_comic.round_to_multiple(1263, 32, 256, 576) == 576
    assert colorize_comic.round_to_multiple(1233, 8, 512, 768) == 768

    # Build a 80x80 grayscale page:
    # - Outer 8px white margin (border-connected)
    # - Black panel border at x/y in [8..11] and [68..71]
    # - Pure white interior inside the panel [12..67]
    orig = Image.new("L", (80, 80), color=254)
    for y in range(8, 72):
        for x in range(8, 72):
            if x < 12 or x >= 68 or y < 12 or y >= 68:
                orig.putpixel((x, y), 5)  # black panel ink

    # Painted watercolor output (warm ochre/blue) at lower res
    fake_painted = Image.new("RGB", (40, 40), color=(210, 120, 75))
    out = colorize_comic.composite_painted_with_ink(orig, fake_painted, keep_margins=True)

    assert out.size == (80, 80)
    # Outer white margin stays clean white
    mr, mg, mb = out.getpixel((2, 2))
    assert mr >= 245 and mg >= 245 and mb >= 245

    # Black panel ink stays dark neutral
    ir, ig, ib = out.getpixel((10, 40))
    assert ir <= 12 and ig <= 12 and ib <= 12

    # White interior inside panel receives full painted watercolor color & luminance
    pr, pg, pb = out.getpixel((40, 40))
    assert pr > 180 and pg < 150 and pb < 110

    # Fine source ink detail remains visible after the lower-resolution color pass.
    detail_source = Image.new("L", (96, 96), color=240)
    ImageDraw.Draw(detail_source).line((48, 15, 48, 80), fill=80, width=1)
    detail_output = colorize_comic.composite_painted_with_ink(
        detail_source,
        Image.new("RGB", (96, 96), color=(40, 170, 220)),
        keep_margins=False,
        keep_bubbles=False,
    )
    detail_luma = detail_output.convert("L")
    assert detail_luma.getpixel((48, 40)) + 30 < detail_luma.getpixel((45, 40))

    # Exec code propagates all 4 richness modes: fast, balanced, rich, style
    for mode in ("fast", "balanced", "rich", "style"):
        code = build_colorize_exec_code("/s.py", "/in.cbr", "/out.cbz", colorize_mode=mode)
        assert f"'--mode', '{mode}'" in code

    # Richness presets progress cleanly from U-Net fast -> balanced -> diffusion rich -> style
    assert colorize_comic.get_richness_preset("fast")["engine"] == "unet"
    assert colorize_comic.get_richness_preset("balanced")["engine"] == "unet"
    assert colorize_comic.get_richness_preset("balanced")["palette_transfer"] is False
    assert colorize_comic.get_richness_preset("rich")["palette_transfer"] is False
    assert colorize_comic.get_richness_preset("style")["palette_transfer"] is False
    assert colorize_comic.get_richness_preset("rich")["engine"] == "diffusion"
    assert colorize_comic.get_richness_preset("style")["engine"] == "diffusion"
    assert colorize_comic.get_richness_preset("rich")["steps"] < colorize_comic.get_richness_preset("style")["steps"]

    # LAB palette transfer shifts cool source toward warm reference without crashing
    cool_src = Image.new("RGB", (32, 32), color=(90, 120, 190))
    warm_ref = Image.new("RGB", (32, 32), color=(215, 130, 70))
    shifted = colorize_comic.transfer_color_palette(cool_src, warm_ref, strength=0.75)
    sr, _, sb = shifted.getpixel((16, 16))
    assert sr > 130 and sb < 160
    # With no native color reference, avoid applying a global hue cast.
    ungraded = colorize_comic.transfer_color_palette(cool_src, None, strength=0.65)
    assert ungraded.tobytes() == cool_src.tobytes()


def test_speech_bubble_mask_fills_hollow_letter_counters() -> None:
    import sys

    colab_dir = str(Path(__file__).resolve().parents[2] / "colab")
    if colab_dir not in sys.path:
        sys.path.insert(0, colab_dir)
    import colorize_comic  # type: ignore[import-not-found]

    # 300x300 page with a dark panel background and a 100x50 white speech bubble containing 6 hollow 'O' glyphs
    orig = Image.new("L", (300, 300), color=30)
    for y in range(40, 90):
        for x in range(40, 140):
            orig.putpixel((x, y), 252)
    # Draw 6 hollow 9x9 'O' rings inside the bubble
    for gx in (50, 64, 78, 92, 106, 120):
        for dy in range(9):
            for dx in range(9):
                if dx in (0, 1, 7, 8) or dy in (0, 1, 7, 8):
                    orig.putpixel((gx + dx, 60 + dy), 5)

    mask = colorize_comic.build_speech_bubble_mask(orig)
    # Center of a hollow 'O' glyph must be solidly protected (1.0), not a hole
    assert mask[64, 54] >= 0.99
    assert mask[64, 82] >= 0.99
    # Dark panel outside the bubble stays unmasked (0.0)
    assert mask[10, 10] == 0.0

    # 2. Enclosed white "face" with scattered facial features (eyes, eyebrows, nose, wide mouth, wrinkles)
    # must NOT be mistaken for a speech bubble
    face_page = Image.new("L", (300, 300), color=30)
    for y in range(60, 210):
        for x in range(80, 210):
            face_page.putpixel((x, y), 250)
    # Scattered non-row features: 2 wide eyebrows, 2 eyes, 1 tall nose, 1 wide mouth, 2 cheek marks
    for x in range(100, 128):
        for y in range(95, 98):
            face_page.putpixel((x, y), 10)
    for x in range(160, 188):
        for y in range(95, 98):
            face_page.putpixel((x, y), 10)
    for x in range(106, 120):
        for y in range(108, 118):
            face_page.putpixel((x, y), 10)
    for x in range(166, 180):
        for y in range(108, 118):
            face_page.putpixel((x, y), 10)
    for x in range(142, 146):
        for y in range(122, 152):
            face_page.putpixel((x, y), 10)
    for x in range(120, 170):
        for y in range(170, 175):
            face_page.putpixel((x, y), 10)
    face_mask = colorize_comic.build_speech_bubble_mask(face_page)
    assert float(face_mask.max()) == 0.0

    # 3. Open/borderless bubble merging into a large white background must protect the text
    # without leaking across the panel background
    open_page = Image.new("L", (400, 400), color=250)
    for gx in (40, 54, 68, 82, 96, 110):
        for dy in range(9):
            for dx in range(7):
                if dx in (0, 1, 5, 6) or dy in (0, 1, 7, 8):
                    open_page.putpixel((gx + dx, 40 + dy), 5)
    open_mask = colorize_comic.build_speech_bubble_mask(open_page)
    assert open_mask[44, 43] >= 0.99
    assert open_mask[300, 300] == 0.0


def test_encoded_styles_reencode_without_reupload_and_books_vs_comics_filter(tmp_path: Path) -> None:
    cbz_bytes = _make_sample_cbz_bytes()
    exec_modes: list[str] = []

    def fake_cmd(cmd: list[str], input_text: str | None = None) -> subprocess.CompletedProcess[str]:
        sub = cmd[1]
        if sub == "exec":
            text = input_text or ""
            for m in ("fast", "balanced", "rich", "style"):
                if f"'--mode', '{m}'" in text:
                    exec_modes.append(m)
            return subprocess.CompletedProcess(cmd, 0, "PUSTAKA_PROGRESS 2 2 1\n", "")
        if sub == "download":
            Path(cmd[-1]).write_bytes(cbz_bytes)
            return subprocess.CompletedProcess(cmd, 0, "ok", "")
        return subprocess.CompletedProcess(cmd, 0, "ok", "")

    client, lib_dir = _make_colab_client(tmp_path, fake_cmd)
    (lib_dir / "Nausicaa 01.cbz").write_bytes(cbz_bytes)
    (lib_dir / "Notes.md").write_text("# Reading Notes\n", encoding="utf-8")

    with client:
        client.post("/api/library/scan")

        # Separate Books vs Comics filters
        books_only = client.get("/api/books?format=books").json()
        comics_only = client.get("/api/books?format=comic").json()
        assert [b["format"] for b in books_only] == ["md"]
        assert [c["format"] for c in comics_only] == ["cbz"]

        comic = comics_only[0]
        assert comic["encoded_styles"] == []

        # 1. Encode as 'fast'
        j_fast = client.post(
            f"/api/jobs/colab/books/{comic['id']}",
            json={"colorize_mode": "fast"},
        ).json()
        done_fast = _wait_for_terminal_job(client, j_fast["id"])
        assert done_fast["status"] == "completed"
        assert done_fast["colorize_mode"] == "fast"
        fast_book_id = done_fast["output_book_id"]
        assert fast_book_id is not None

        # 2. Re-encode from the colorized 'fast' edition as 'balanced' -> must target original source comic
        j_bal = client.post(
            f"/api/jobs/colab/books/{fast_book_id}",
            json={"colorize_mode": "balanced"},
        ).json()
        assert j_bal["book_id"] == comic["id"]
        done_bal = _wait_for_terminal_job(client, j_bal["id"])
        assert done_bal["status"] == "completed"
        assert done_bal["colorize_mode"] == "balanced"

        # 3. Re-encode directly from a past job via /reencode as 'rich' (no re-upload)
        reenc_res = client.post(
            f"/api/jobs/{j_fast['id']}/reencode",
            json={"colorize_mode": "rich"},
        )
        assert reenc_res.status_code == 201
        done_rich = _wait_for_terminal_job(client, reenc_res.json()["id"])
        assert done_rich["status"] == "completed"
        assert done_rich["colorize_mode"] == "rich"
        assert exec_modes == ["fast", "balanced", "rich"]

        # Verify encoded_styles metadata on original comic and colorized editions
        refreshed_orig = client.get(f"/api/books/{comic['id']}").json()
        assert [v["mode"] for v in refreshed_orig["encoded_styles"]] == ["fast", "balanced", "rich"]
        assert refreshed_orig["conversion_completed_at"] is None
        refreshed_fast = client.get(f"/api/books/{fast_book_id}").json()
        assert refreshed_fast["colorize_mode"] == "fast"
        assert refreshed_fast["conversion_completed_at"]
        assert refreshed_fast["source_book_id"] == comic["id"]
        assert [v["mode"] for v in refreshed_fast["encoded_styles"]] == ["fast", "balanced", "rich"]


def test_duplicate_upload_check_and_ignore_and_directory_batch_convert(tmp_path: Path) -> None:
    import hashlib

    cbz_bytes = _make_sample_cbz_bytes()
    cbz_bytes_2 = cbz_bytes + b"\x00"  # distinct content hash
    cbz_bytes_upload = cbz_bytes + b"\x00\x00"  # distinct upload hash not in scanned lib_dir

    def fake_cmd(cmd: list[str], input_text: str | None = None) -> subprocess.CompletedProcess[str]:
        sub = cmd[1]
        if sub == "exec":
            return subprocess.CompletedProcess(cmd, 0, "PUSTAKA_PROGRESS 2 2 1\n", "")
        if sub == "download":
            Path(cmd[-1]).write_bytes(cbz_bytes)
            return subprocess.CompletedProcess(cmd, 0, "ok", "")
        return subprocess.CompletedProcess(cmd, 0, "ok", "")

    client, lib_dir = _make_colab_client(tmp_path, fake_cmd)
    series_dir = lib_dir / "Akira"
    series_dir.mkdir(parents=True, exist_ok=True)
    (series_dir / "Akira 01.cbz").write_bytes(cbz_bytes)
    (series_dir / "Akira 02.cbz").write_bytes(cbz_bytes_2)
    (series_dir / "Akira 01 [Colorized - Fast].cbz").write_bytes(cbz_bytes)

    with client:
        # 1. Library upload + check-uploaded + ignore_duplicates
        up1 = client.post(
            "/api/books/upload",
            files={"file": ("single.cbz", cbz_bytes_upload, "application/vnd.comicbook+zip")},
        )
        assert up1.status_code == 201
        first_id = up1.json()["id"]

        sha = hashlib.sha256(cbz_bytes_upload).hexdigest()
        chk = client.post(
            "/api/books/check-uploaded",
            json={
                "files": [
                    {"filename": "renamed_copy.cbz", "file_size": len(cbz_bytes_upload), "sha256": sha},
                    {"filename": "brand_new.cbz", "file_size": 1234, "sha256": "0" * 64},
                ]
            },
        )
        assert chk.status_code == 200
        results = chk.json()["results"]
        assert results[0]["exists"] is True
        assert results[0]["book_id"] == first_id
        assert results[1]["exists"] is False

        # Duplicate library upload with ignore_duplicates=true returns 200 + X-Pustaka-Duplicate header
        up_dup = client.post(
            "/api/books/upload",
            files={"file": ("single_dup.cbz", cbz_bytes_upload, "application/vnd.comicbook+zip")},
            data={"ignore_duplicates": "true"},
        )
        assert up_dup.status_code == 200
        assert up_dup.headers.get("X-Pustaka-Duplicate") == "true"
        assert up_dup.json()["id"] == first_id

        # Duplicate Colab upload with ignore_duplicates=true is ignored (409)
        colab_dup = client.post(
            "/api/jobs/colab/upload",
            files={"file": ("single_dup.cbz", cbz_bytes_upload, "application/vnd.comicbook+zip")},
            data={"colorize_mode": "balanced", "ignore_duplicates": "true"},
        )
        assert colab_dup.status_code == 409

        # 2. Directory discovery and batch conversion
        dirs_res = client.get("/api/jobs/colab/directories")
        assert dirs_res.status_code == 200
        dir_paths = [d["path"] for d in dirs_res.json()]
        assert str(series_dir.resolve()) in dir_paths

        batch_res = client.post(
            "/api/jobs/colab/directory",
            json={
                "directory": str(series_dir),
                "recursive": True,
                "colorize_mode": "balanced",
                "skip_already_encoded": True,
            },
        )
        assert batch_res.status_code == 201
        batch = batch_res.json()
        # Should queue Akira 01 & Akira 02, and skip Akira 01 [Colorized - Fast].cbz
        assert batch["queued_count"] == 2
        assert batch["skipped_count"] == 1
        for j in batch["jobs"]:
            done = _wait_for_terminal_job(client, j["id"])
            assert done["status"] == "completed"
            assert done["colorize_mode"] == "balanced"

        # Re-running the same directory with skip_already_encoded=True skips all already-encoded comics
        batch_again = client.post(
            "/api/jobs/colab/directory",
            json={
                "directory": str(series_dir),
                "recursive": True,
                "colorize_mode": "balanced",
                "skip_already_encoded": True,
            },
        )
        assert batch_again.status_code == 201
        assert batch_again.json()["queued_count"] == 0
        assert batch_again.json()["skipped_count"] == 3


def test_sequential_non_overlapping_colab_sessions_and_uploaded_files_filter(tmp_path: Path) -> None:
    import threading

    cbz_a = _make_sample_cbz_bytes()
    cbz_b = cbz_a + b"\x01"
    cbz_c = cbz_a + b"\x02"

    lock = threading.Lock()
    state = {"active": 0, "max_active": 0, "sessions": []}

    def slow_cmd(cmd: list[str], input_text: str | None = None) -> subprocess.CompletedProcess[str]:
        sub = cmd[1]
        if sub == "new":
            sess = cmd[cmd.index("-s") + 1]
            with lock:
                state["active"] += 1
                state["max_active"] = max(state["max_active"], state["active"])
                state["sessions"].append(sess)
            return subprocess.CompletedProcess(cmd, 0, "ready", "")
        if sub == "exec":
            time.sleep(0.08)
            return subprocess.CompletedProcess(cmd, 0, "PUSTAKA_PROGRESS 2 2 1\n", "")
        if sub == "download":
            Path(cmd[-1]).write_bytes(cbz_a)
            return subprocess.CompletedProcess(cmd, 0, "ok", "")
        if sub == "stop":
            with lock:
                state["active"] = max(0, state["active"] - 1)
            return subprocess.CompletedProcess(cmd, 0, "stopped", "")
        return subprocess.CompletedProcess(cmd, 0, "ok", "")

    client, lib_dir = _make_colab_client(tmp_path, slow_cmd)
    (lib_dir / "ScannedOnly.cbz").write_bytes(cbz_a + b"\x99")

    with client:
        r1 = client.post(
            "/api/jobs/colab/upload",
            files={"file": ("vol1.cbz", cbz_a, "application/vnd.comicbook+zip")},
            data={"colorize_mode": "fast"},
        )
        r2 = client.post(
            "/api/jobs/colab/upload",
            files={"file": ("vol2.cbz", cbz_b, "application/vnd.comicbook+zip")},
            data={"colorize_mode": "balanced"},
        )
        r3 = client.post(
            "/api/jobs/colab/upload",
            files={"file": ("vol3.cbz", cbz_c, "application/vnd.comicbook+zip")},
            data={"colorize_mode": "rich"},
        )
        assert r1.status_code == 201 and r2.status_code == 201 and r3.status_code == 201

        # Re-queuing the exact same active book+mode returns the existing active job (no duplicate)
        dup_active = client.post(
            f"/api/jobs/colab/books/{r3.json()['book_id']}",
            json={"colorize_mode": "rich"},
        )
        assert dup_active.status_code == 201
        assert dup_active.json()["id"] == r3.json()["id"]

        for r in (r1, r2, r3):
            done = _wait_for_terminal_job(client, r.json()["id"], timeout=8.0)
            assert done["status"] == "completed"

        # Strictly 1 Colab session at a time, reused across all 3 queued jobs, and closed at end
        assert state["max_active"] == 1
        assert state["active"] == 0
        assert len(state["sessions"]) == 1

        # source_type=uploaded filter returns only uploaded files (and exposes filename)
        uploaded = client.get("/api/books?source_type=uploaded").json()
        assert len(uploaded) >= 3
        assert all(b["source_type"] == "uploaded" for b in uploaded)
        assert all(b["filename"].endswith(".cbz") for b in uploaded)
        assert all("ScannedOnly" not in b["filename"] for b in uploaded)


def test_colab_always_stops_session_on_cancel_upload_error_and_exec_error(tmp_path: Path) -> None:
    import threading
    from backend.app.colab_runner import ColabCancelledError, ColabRunnerError

    cbz_bytes = _make_sample_cbz_bytes()
    worker_script = tmp_path / "colorize_comic.py"
    worker_script.write_text("# mock\n", encoding="utf-8")
    in_file = tmp_path / "comic.cbz"
    in_file.write_bytes(cbz_bytes)

    cfg = AppConfig(
        paths=PathsConfig(data_dir=str(tmp_path / "data")),
        colab=ColabConfig(
            enabled=True,
            cli_binary="colab",
            worker_script=str(worker_script),
            provision_retries=0,
            upload_retries=0,
            heartbeat_interval_sec=0,
        ),
        base_dir=tmp_path,
    )

    # 1. Cancel triggered during `colab new` -> MUST still call `colab stop`
    cancel_ev = threading.Event()
    calls_cancel: list[list[str]] = []

    def cmd_cancel_in_new(cmd: list[str], input_text: str | None = None) -> subprocess.CompletedProcess[str]:
        calls_cancel.append(cmd)
        if cmd[1] == "new":
            cancel_ev.set()
            return subprocess.CompletedProcess(cmd, 0, "ready", "")
        return subprocess.CompletedProcess(cmd, 0, "ok", "")

    runner1 = ColabComicRunner(cfg, cmd_runner=cmd_cancel_in_new, sleep_fn=lambda _: None)
    try:
        runner1.colorize_comic(
            input_path=in_file,
            output_path=tmp_path / "out1.cbz",
            cancel_event=cancel_ev,
        )
        raise AssertionError("Expected ColabCancelledError")
    except ColabCancelledError:
        pass
    assert any(c[1] == "stop" for c in calls_cancel)

    # 2. Upload error -> MUST still call `colab stop`
    calls_upload_err: list[list[str]] = []

    def cmd_upload_err(cmd: list[str], input_text: str | None = None) -> subprocess.CompletedProcess[str]:
        calls_upload_err.append(cmd)
        if cmd[1] == "upload":
            return subprocess.CompletedProcess(cmd, 1, "", "Upload failed: Connection reset")
        return subprocess.CompletedProcess(cmd, 0, "ok", "")

    runner2 = ColabComicRunner(cfg, cmd_runner=cmd_upload_err, sleep_fn=lambda _: None)
    try:
        runner2.colorize_comic(input_path=in_file, output_path=tmp_path / "out2.cbz")
        raise AssertionError("Expected ColabRunnerError")
    except ColabRunnerError:
        pass
    assert any(c[1] == "stop" for c in calls_upload_err)

    # 3. Exec error -> MUST still call `colab stop`
    calls_exec_err: list[list[str]] = []

    def cmd_exec_err(cmd: list[str], input_text: str | None = None) -> subprocess.CompletedProcess[str]:
        calls_exec_err.append(cmd)
        if cmd[1] == "exec":
            return subprocess.CompletedProcess(cmd, 1, "", "CUDA OOM")
        return subprocess.CompletedProcess(cmd, 0, "ok", "")

    runner3 = ColabComicRunner(cfg, cmd_runner=cmd_exec_err, sleep_fn=lambda _: None)
    try:
        runner3.colorize_comic(input_path=in_file, output_path=tmp_path / "out3.cbz")
        raise AssertionError("Expected ColabRunnerError")
    except ColabRunnerError:
        pass
    assert any(c[1] == "stop" for c in calls_exec_err)


def test_colab_orphan_untracked_session_detection_and_cleanup(tmp_path: Path) -> None:
    from backend.app.colab_runner import ColabRunnerError, parse_colab_sessions

    sample = (
        "[?] gpu-l4-s-ut-ass1a0-1u1nmvfjh168k | Hardware: L4 | Shape: Standard | Variant: GPU\n"
        "[pustaka-20261227-220000-abc123] gpu-l4-s-old | Hardware: L4\n"
        "[other-user-session] gpu-t4-s-keep | Hardware: T4\n"
    )
    parsed = parse_colab_sessions(sample)
    assert parsed == [
        ("?", "gpu-l4-s-ut-ass1a0-1u1nmvfjh168k"),
        ("pustaka-20261227-220000-abc123", "gpu-l4-s-old"),
        ("other-user-session", "gpu-t4-s-keep"),
    ]

    cbz_bytes = _make_sample_cbz_bytes()
    worker_script = tmp_path / "colorize_comic.py"
    worker_script.write_text("# mock\n", encoding="utf-8")
    in_file = tmp_path / "comic.cbz"
    in_file.write_bytes(cbz_bytes)

    stopped_targets: list[str] = []

    def fake_cmd(cmd: list[str], input_text: str | None = None) -> subprocess.CompletedProcess[str]:
        sub = cmd[1]
        if sub == "sessions":
            return subprocess.CompletedProcess(cmd, 0, sample, "")
        if sub == "stop":
            target = cmd[cmd.index("-s") + 1]
            stopped_targets.append(target)
            # Simulate named session not in local registry, but raw endpoint ID succeeds
            if target.startswith("pustaka-2026") and target != "pustaka-20261227-220000-abc123":
                return subprocess.CompletedProcess(cmd, 1, "", "Session not found")
            return subprocess.CompletedProcess(cmd, 0, "Session terminated.", "")
        if sub == "new":
            return subprocess.CompletedProcess(cmd, 1, "", "Provision failed")
        return subprocess.CompletedProcess(cmd, 0, "ok", "")

    cfg = AppConfig(
        paths=PathsConfig(data_dir=str(tmp_path / "data")),
        colab=ColabConfig(
            enabled=True,
            cli_binary="colab",
            worker_script=str(worker_script),
            provision_retries=0,
            heartbeat_interval_sec=0,
        ),
        base_dir=tmp_path,
    )
    runner = ColabComicRunner(cfg, cmd_runner=fake_cmd, sleep_fn=lambda _: None)
    try:
        runner.colorize_comic(input_path=in_file, output_path=tmp_path / "out.cbz")
        raise AssertionError("Expected ColabRunnerError")
    except ColabRunnerError:
        pass

    # Untracked [?] endpoint and stale pustaka-* session must be stopped; unrelated session untouched
    assert "gpu-l4-s-ut-ass1a0-1u1nmvfjh168k" in stopped_targets
    assert "pustaka-20261227-220000-abc123" in stopped_targets
    assert "other-user-session" not in stopped_targets
    assert "gpu-t4-s-keep" not in stopped_targets


def test_comic_series_inference_and_metadata_patch(tmp_path: Path) -> None:
    from backend.app.extractors import infer_comic_series

    assert infer_comic_series(Path("/data/uploads/Ghost in the Shell v1 02.cbr")) == (
        "Ghost in the Shell",
        1.02,
    )
    assert infer_comic_series(
        Path("/data/uploads/Ghost in the Shell v1 02 [Colorized - Style]-a3a701.cbz")
    ) == ("Ghost in the Shell", 1.02)
    assert infer_comic_series(Path("/data/uploads/Akira Vol. 03.cbz")) == ("Akira", 3.0)
    assert infer_comic_series(Path("/data/uploads/Berserk #12.cbr")) == ("Berserk", 12.0)
    assert infer_comic_series(Path("/library/Nausicaa/Chapter 04.cbz")) == ("Nausicaa", 4.0)

    cbz_bytes = _make_sample_cbz_bytes()
    client, lib_dir = _make_colab_client(
        tmp_path,
        lambda cmd, input_text=None: subprocess.CompletedProcess(cmd, 0, "ok", ""),
    )
    (lib_dir / "Ghost in the Shell v1 01.cbz").write_bytes(cbz_bytes)
    (lib_dir / "Ghost in the Shell v1 02.cbz").write_bytes(cbz_bytes + b"\x01")

    with client:
        client.post("/api/library/scan")
        comics = client.get("/api/books?format=comic").json()
        assert len(comics) == 2
        assert all(c["series_name"] == "Ghost in the Shell" for c in comics)
        assert sorted(c["series_index"] for c in comics) == [1.01, 1.02]

        # Manual override via PATCH /api/books/{id}
        first_id = comics[0]["id"]
        patched = client.patch(
            f"/api/books/{first_id}",
            json={"series_name": "GitS Collection", "series_index": 1.0},
        )
        assert patched.status_code == 200
        assert patched.json()["series_name"] == "GitS Collection"
        assert patched.json()["series_index"] == 1.0


def test_colab_chunked_upload_retries_and_direct_download(tmp_path: Path) -> None:
    cbz_bytes = _make_sample_cbz_bytes()
    chunk_size = 512
    assert len(cbz_bytes) > chunk_size * 2

    attempts = {"reassemble": 0, "direct_download": 0}

    def fake_cmd(cmd: list[str], input_text: str | None = None) -> subprocess.CompletedProcess[str]:
        sub = cmd[1]
        if sub == "exec":
            code = input_text or ""
            if "Reassembled" in code:
                attempts["reassemble"] += 1
                if attempts["reassemble"] == 1:
                    return subprocess.CompletedProcess(
                        cmd, 1, "", "RuntimeError: Connection was lost."
                    )
                return subprocess.CompletedProcess(cmd, 0, "[upload] Reassembled\n", "")
            if "subprocess.Popen" in code:
                return subprocess.CompletedProcess(
                    cmd, 0, "PUSTAKA_PROGRESS 2 2 0\nPUSTAKA_DONE /content/output_comic.cbz\n", ""
                )
        if sub == "download":
            if cmd[-2] == "/content/output_comic.cbz":
                attempts["direct_download"] += 1
                Path(cmd[-1]).write_bytes(cbz_bytes)
                return subprocess.CompletedProcess(cmd, 0, "ok", "")
        return subprocess.CompletedProcess(cmd, 0, "ok", "")

    worker_script = tmp_path / "colorize_comic.py"
    worker_script.write_text("# mock worker\n", encoding="utf-8")
    in_file = tmp_path / "comic.cbz"
    out_file = tmp_path / "out.cbz"
    in_file.write_bytes(cbz_bytes)

    cfg = AppConfig(
        paths=PathsConfig(
            library_dirs=[str(tmp_path / "lib")],
            upload_dir=str(tmp_path / "uploads"),
            data_dir=str(tmp_path / "data"),
        ),
        scanner=ScannerConfig(scan_on_startup=False),
        colab=ColabConfig(
            enabled=True,
            cli_binary="colab",
            default_gpu="L4",
            allow_t4_fallback=False,
            provision_retries=0,
            upload_retries=2,
            upload_retry_wait_sec=0,
            heartbeat_interval_sec=0,
            worker_script=str(worker_script),
        ),
        base_dir=tmp_path,
    )
    runner = ColabComicRunner(
        cfg, cmd_runner=fake_cmd, sleep_fn=lambda _: None, chunk_size_bytes=chunk_size
    )
    logs: list[str] = []
    result = runner.colorize_comic(input_path=in_file, output_path=out_file, on_log=logs.append)

    assert result.gpu_used == "L4"
    assert attempts["reassemble"] == 2  # failed once, succeeded on retry
    assert attempts["direct_download"] == 1
    assert out_file.read_bytes() == cbz_bytes
    assert not any("prepare download" in line for line in logs)


def test_upload_and_generated_files_organized_by_collection(tmp_path: Path) -> None:
    cbz_bytes = _make_sample_cbz_bytes()

    def fake_cmd(cmd: list[str], input_text: str | None = None) -> subprocess.CompletedProcess[str]:
        if cmd[1] == "exec":
            return subprocess.CompletedProcess(cmd, 0, "PUSTAKA_PROGRESS 2 2 0\n", "")
        if cmd[1] == "download":
            Path(cmd[-1]).write_bytes(cbz_bytes + b"\x02")
            return subprocess.CompletedProcess(cmd, 0, "ok", "")
        return subprocess.CompletedProcess(cmd, 0, "ok", "")

    client, _ = _make_colab_client(tmp_path, fake_cmd)
    upload_root = (tmp_path / "uploads").resolve()

    with client:
        # 1. Uploading a comic for Colab places it under <upload_dir>/<Series>/ and generated output under <Series>/Colorized/
        res = client.post(
            "/api/jobs/colab/upload",
            data={"gpu": "L4", "colorize_mode": "balanced"},
            files={
                "file": (
                    "Ghost in the Shell 1.5 - Human-Error Processor 01.cbz",
                    cbz_bytes,
                    "application/vnd.comicbook+zip",
                )
            },
        )
        assert res.status_code == 201
        done = _wait_for_terminal_job(client, res.json()["id"])
        assert done["status"] == "completed"

        series_dir = upload_root / "Ghost in the Shell 1.5 - Human-Error Processor"
        assert (series_dir / "Ghost in the Shell 1.5 - Human-Error Processor 01.cbz").is_file()
        colorized_dir = series_dir / "Colorized"
        assert colorized_dir.is_dir()
        colorized_files = list(colorized_dir.glob("*Colorized - Balanced*.cbz"))
        assert len(colorized_files) == 1

        # 2. Uploading a markdown book places it under <upload_dir>/Books/
        md_res = client.post(
            "/api/books/upload",
            files={"file": ("my_notes.md", b"# My Notes\n\nHello", "text/markdown")},
        )
        assert md_res.status_code == 201
        assert (upload_root / "Books" / "my_notes.md").is_file()

        # 3. Legacy flat files in upload_root are organized on library scan without losing index
        flat_orig = upload_root / "Akira 01.cbz"
        flat_color = upload_root / "Akira 01 [Colorized - Balanced].cbz"
        flat_orig.write_bytes(cbz_bytes + b"\x03")
        flat_color.write_bytes(cbz_bytes + b"\x04")

        scan_res = client.post("/api/library/scan")
        assert scan_res.status_code == 200
        assert not flat_orig.exists()
        assert not flat_color.exists()
        assert (upload_root / "Akira" / "Akira 01.cbz").is_file()
        assert (upload_root / "Akira" / "Colorized" / "Akira 01 [Colorized - Balanced].cbz").is_file()

        # 4. Discovered Colab directories include collection folders but exclude Colorized/ output folders
        dirs = client.get("/api/jobs/colab/directories").json()
        dir_paths = [d["path"] for d in dirs]
        assert any(p.endswith("/Akira") for p in dir_paths)
        assert not any(p.endswith("/Colorized") for p in dir_paths)


def test_colab_batch_pending_jobs_reuse_single_session(tmp_path: Path) -> None:
    cbz_base = _make_sample_cbz_bytes()
    counts = {"new": 0, "stop": 0, "worker_uploads": 0, "exec": 0}
    sessions_used: list[str] = []

    def batch_cmd(cmd: list[str], input_text: str | None = None) -> subprocess.CompletedProcess[str]:
        sub = cmd[1]
        if sub == "new":
            counts["new"] += 1
            sessions_used.append(cmd[cmd.index("-s") + 1])
            return subprocess.CompletedProcess(cmd, 0, "ready", "")
        if sub == "upload":
            if cmd[-1] == "/content/colorize_comic.py":
                counts["worker_uploads"] += 1
            return subprocess.CompletedProcess(cmd, 0, "ok", "")
        if sub == "exec":
            counts["exec"] += 1
            return subprocess.CompletedProcess(cmd, 0, "PUSTAKA_PROGRESS 2 2 1\n", "")
        if sub == "download":
            Path(cmd[-1]).write_bytes(cbz_base + bytes([counts["exec"]]))
            return subprocess.CompletedProcess(cmd, 0, "ok", "")
        if sub == "stop":
            counts["stop"] += 1
            return subprocess.CompletedProcess(cmd, 0, "stopped", "")
        return subprocess.CompletedProcess(cmd, 0, "ok", "")

    client, lib_dir = _make_colab_client(tmp_path, batch_cmd)
    series_dir = lib_dir / "Nausicaa"
    series_dir.mkdir(parents=True, exist_ok=True)
    for idx in (1, 2, 3):
        (series_dir / f"Nausicaa 0{idx}.cbz").write_bytes(cbz_base + bytes([idx + 10]))

    with client:
        res = client.post(
            "/api/jobs/colab/directory",
            json={
                "directory": str(series_dir),
                "recursive": True,
                "gpu": "L4",
                "allow_t4_fallback": False,
                "colorize_mode": "balanced",
                "skip_already_encoded": True,
            },
        )
        assert res.status_code == 201
        body = res.json()
        assert body["queued_count"] == 3

        done_jobs = [_wait_for_terminal_job(client, j["id"], timeout=8.0) for j in body["jobs"]]
        assert all(j["status"] == "completed" for j in done_jobs)

        # All 3 pending comics were clubbed into ONE Colab session
        assert counts["new"] == 1
        assert counts["worker_uploads"] == 1
        assert counts["exec"] == 3
        assert counts["stop"] == 1
        assert len(sessions_used) == 1
        assert any("Reusing warm Colab L4 session" in (done_jobs[1]["log_tail"] or "") for _ in [1])
        assert any("Closed session" in (done_jobs[2]["log_tail"] or "") for _ in [1])


def test_colab_batch_overlaps_transfers_with_gpu_work(tmp_path: Path) -> None:
    import threading

    cbz_bytes = _make_sample_cbz_bytes()
    first_gpu = threading.Event()
    second_upload = threading.Event()
    second_gpu = threading.Event()
    first_download = threading.Event()
    gpu_runs = 0
    downloads = 0
    uploads = 0
    uploaded_paths: list[str] = []
    gpu_codes: list[str] = []

    def batch_cmd(cmd: list[str], input_text: str | None = None) -> subprocess.CompletedProcess[str]:
        nonlocal gpu_runs, downloads, uploads
        sub = cmd[1]
        if sub == "upload":
            if cmd[-1].endswith("_input.cbz"):
                uploads += 1
                uploaded_paths.append(cmd[-1])
                if uploads == 2:
                    assert first_gpu.wait(2), "Next upload did not overlap GPU work"
                    second_upload.set()
            return subprocess.CompletedProcess(cmd, 0, "ok", "")
        if sub == "exec":
            gpu_runs += 1
            gpu_codes.append(input_text or "")
            if gpu_runs == 1:
                first_gpu.set()
                assert second_upload.wait(2), "Next volume was not uploaded during GPU work"
            elif gpu_runs == 2:
                second_gpu.set()
                assert first_download.wait(2), "Previous download did not overlap GPU work"
            return subprocess.CompletedProcess(cmd, 0, "PUSTAKA_PROGRESS 2 2 1\n", "")
        if sub == "download":
            downloads += 1
            if downloads == 1:
                assert second_gpu.wait(2), "Next GPU run did not start during download"
                first_download.set()
            Path(cmd[-1]).write_bytes(cbz_bytes)
            return subprocess.CompletedProcess(cmd, 0, "ok", "")
        return subprocess.CompletedProcess(cmd, 0, "ok", "")

    client, lib_dir = _make_colab_client(tmp_path, batch_cmd)
    series_dir = lib_dir / "Overlap"
    series_dir.mkdir()
    for index in (1, 2):
        (series_dir / f"Overlap 0{index}.cbz").write_bytes(cbz_bytes)

    with client:
        response = client.post(
            "/api/jobs/colab/directory",
            json={"directory": str(series_dir), "gpu": "L4", "colorize_mode": "fast"},
        )
        assert response.status_code == 201
        jobs = response.json()["jobs"]
        assert len(jobs) == 2
        assert all(_wait_for_terminal_job(client, job["id"], timeout=8)["status"] == "completed"
                   for job in jobs)
    assert second_upload.is_set()
    assert first_download.is_set()
    assert len(uploaded_paths) == len(gpu_codes) == 2
    assert all(repr(path) in code for path, code in zip(uploaded_paths, gpu_codes))


def test_colab_book_batch_reuses_session_across_series(tmp_path: Path) -> None:
    cbz_bytes = _make_sample_cbz_bytes()
    sessions = 0

    def batch_cmd(cmd: list[str], input_text: str | None = None) -> subprocess.CompletedProcess[str]:
        nonlocal sessions
        if cmd[1] == "new":
            sessions += 1
        if cmd[1] == "exec":
            return subprocess.CompletedProcess(cmd, 0, "PUSTAKA_PROGRESS 2 2 1\n", "")
        if cmd[1] == "download":
            Path(cmd[-1]).write_bytes(cbz_bytes)
        return subprocess.CompletedProcess(cmd, 0, "ok", "")

    client, lib_dir = _make_colab_client(tmp_path, batch_cmd)
    for name in ("Akira", "Nausicaa"):
        series_dir = lib_dir / name
        series_dir.mkdir()
        (series_dir / f"{name} 01.cbz").write_bytes(cbz_bytes)

    with client:
        books = client.get("/api/books?format=comic").json()
        assert len(books) == 2
        response = client.post(
            "/api/jobs/colab/books/batch",
            json={"book_ids": [book["id"] for book in books], "gpu": "L4",
                  "colorize_mode": "balanced"},
        )
        assert response.status_code == 201
        jobs = response.json()
        assert len(jobs) == 2
        assert all(_wait_for_terminal_job(client, job["id"], timeout=8)["status"] == "completed"
                   for job in jobs)
    assert sessions == 1
    for name in ("Akira", "Nausicaa"):
        assert list((tmp_path / "uploads" / name / "Colorized").glob("*.cbz"))


def test_cancel_all_colab_jobs_cancels_active_and_queued(tmp_path: Path) -> None:
    import threading

    cbz_bytes = _make_sample_cbz_bytes()
    provisioning = threading.Event()
    release = threading.Event()

    def blocking_cmd(cmd: list[str], input_text: str | None = None) -> subprocess.CompletedProcess[str]:
        if cmd[1] == "new":
            provisioning.set()
            assert release.wait(3)
        return subprocess.CompletedProcess(cmd, 0, "ok", "")

    client, lib_dir = _make_colab_client(tmp_path, blocking_cmd)
    for index in (1, 2):
        (lib_dir / f"Cancel 0{index}.cbz").write_bytes(cbz_bytes)
    with client:
        books = client.get("/api/books?format=comic").json()
        response = client.post(
            "/api/jobs/colab/books/batch",
            json={"book_ids": [book["id"] for book in books], "colorize_mode": "fast"},
        )
        assert response.status_code == 201
        assert provisioning.wait(2)
        cancelled = client.post("/api/jobs/cancel-all")
        assert cancelled.status_code == 200
        assert cancelled.json() == {"cancelled_count": 2}
        release.set()
        assert all(_wait_for_terminal_job(client, job["id"], timeout=5)["status"] == "cancelled"
                   for job in response.json())


def test_color_richness_score_handles_rgb_bw_scans_and_picks_painted_reference() -> None:
    import sys

    colab_dir = str(Path(__file__).resolve().parents[2] / "colab")
    if colab_dir not in sys.path:
        sys.path.insert(0, colab_dir)
    import colorize_comic  # type: ignore[import-not-found]

    # 1. Pure grayscale L-mode page
    pure_gray = Image.new("L", (64, 64), color=180)
    is_gray, score = colorize_comic.color_richness_score(pure_gray)
    assert is_gray is True
    assert score == 0.0

    # 2. RGB-scanned B&W manga page with tiny dark-ink JPEG chroma noise
    # (HSV saturation blows up on RGB(12, 10, 9), whereas CIE LAB chroma stays near zero)
    noisy_bw = Image.new("RGB", (64, 64), color=(244, 242, 240))
    for y in range(64):
        for x in range(24):
            noisy_bw.putpixel((x, y), (12, 10, 9))
    is_gray, _ = colorize_comic.color_richness_score(noisy_bw)
    assert is_gray is True
    assert colorize_comic.is_grayscale_image(noisy_bw) is True

    # 3. Dark title page with a small vivid logo (~6% red pixels on near-black background)
    dark_title = Image.new("RGB", (64, 64), color=(4, 2, 2))
    for y in range(24, 40):
        for x in range(24, 40):
            dark_title.putpixel((x, y), (200, 40, 40))
    is_gray_title, title_score = colorize_comic.color_richness_score(dark_title)
    assert is_gray_title is False

    # 4. Full painted interior color page
    painted = Image.new("RGB", (64, 64), color=(210, 145, 95))
    for y in range(32, 64):
        for x in range(64):
            painted.putpixel((x, y), (70, 120, 185))
    is_gray_painted, painted_score = colorize_comic.color_richness_score(painted)
    assert is_gray_painted is False
    assert painted_score > title_score

    # pick_best_color_reference should pick the painted interior page over the dark title page
    def _to_png(im: Image.Image) -> bytes:
        buf = io.BytesIO()
        im.save(buf, format="PNG")
        return buf.getvalue()

    picked = colorize_comic.pick_best_color_reference(
        [
            ("00_cover.png", _to_png(painted)),
            ("01_dark_title.png", _to_png(dark_title)),
            ("02_painted.png", _to_png(painted)),
            ("03_bw.png", _to_png(noisy_bw)),
        ]
    )
    assert picked is not None
    assert picked[0] == "02_painted.png"
