from __future__ import annotations

import io
import subprocess
import time
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image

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


def test_colab_chunked_upload_and_download(tmp_path: Path) -> None:
    cbz_bytes = _make_sample_cbz_bytes()
    chunk_size = 512
    assert len(cbz_bytes) > chunk_size * 2

    uploaded_parts: dict[str, bytes] = {}
    download_parts: list[bytes] = [
        cbz_bytes[i : i + chunk_size] for i in range(0, len(cbz_bytes), chunk_size)
    ]

    def fake_cmd(cmd: list[str], input_text: str | None = None) -> subprocess.CompletedProcess[str]:
        sub = cmd[1]
        if sub == "upload":
            local_p = Path(cmd[-2])
            remote_p = cmd[-1]
            uploaded_parts[remote_p] = local_p.read_bytes()
            return subprocess.CompletedProcess(cmd, 0, "ok", "")
        if sub == "exec":
            code = input_text or ""
            if "PUSTAKA_DL_CHUNKS" in code:
                return subprocess.CompletedProcess(
                    cmd, 0, f"PUSTAKA_DL_CHUNKS {len(download_parts)}\n", ""
                )
            if "Reassembled" in code:
                return subprocess.CompletedProcess(cmd, 0, "[upload] Reassembled\n", "")
            return subprocess.CompletedProcess(cmd, 0, "PUSTAKA_PROGRESS 2 2 1\n", "")
        if sub == "download":
            remote_p = cmd[-2]
            local_p = Path(cmd[-1])
            idx = int(remote_p.rsplit("_", 1)[1].split(".")[0])
            local_p.write_bytes(download_parts[idx])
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
    part_keys = sorted(k for k in uploaded_parts if k.startswith("/content/.pustaka_up_"))
    assert len(part_keys) == len(download_parts)
    assert b"".join(uploaded_parts[k] for k in part_keys) == cbz_bytes
    # Reassembled download equals original bytes
    assert out_file.read_bytes() == cbz_bytes
    assert any("[upload] Chunk" in line for line in logs)
    assert any("[download] Chunk" in line for line in logs)


def test_colab_token_redaction_and_default_chunk_kb() -> None:
    from backend.app.colab_runner import redact_colab_tokens

    assert ColabConfig().transfer_chunk_kb == 512
    raw = "url: /api/contents/foo?authuser=0&colab-runtime-proxy-token=eyJhbGci.secret.sig (Caused by SSLError)"
    redacted = redact_colab_tokens(raw)
    assert "eyJhbGci" not in redacted
    assert "colab-runtime-proxy-token=[REDACTED]" in redacted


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
            if "PUSTAKA_DL_CHUNKS" in (input_text or ""):
                return subprocess.CompletedProcess(cmd, 0, "PUSTAKA_DL_CHUNKS 0\n", "")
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
