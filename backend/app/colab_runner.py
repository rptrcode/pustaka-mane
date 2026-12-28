"""Colab GPU CLI runner reusing host `google-colab-cli` keyring credentials."""

from __future__ import annotations

import fcntl
import logging
import math
import os
import re
import subprocess
import tempfile
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterator

from .config import AppConfig, detect_colab_binary
from .schemas import normalize_colorize_mode

_LOG = logging.getLogger(__name__)

_STAGE_RE = re.compile(r"^PUSTAKA_STAGE\s+(.+)$")
_PROGRESS_RE = re.compile(r"^PUSTAKA_PROGRESS\s+(\d+)\s+(\d+)\s+(\d+)$")
_BALANCE_RE = re.compile(r"Current balance:\s*([0-9]+(?:\.[0-9]+)?)", re.IGNORECASE)
_RATE_RE = re.compile(r"Usage rate:\s*([0-9]+(?:\.[0-9]+)?)\s*/\s*hr", re.IGNORECASE)
_ACTIVE_RE = re.compile(r"Active assignments:\s*(\d+)", re.IGNORECASE)
_DL_CHUNKS_RE = re.compile(r"^PUSTAKA_DL_CHUNKS\s+(\d+)$")
_SESSION_LINE_RE = re.compile(r"^\[([^\]]+)\]\s+(\S+)")
_TOKEN_PARAM_RE = re.compile(r"(colab-runtime-proxy-token=)[^&\s'\"]+", re.IGNORECASE)
_HF_TOKEN_RE = re.compile(r"\bhf_[A-Za-z0-9]{10,}\b")
_HF_ENV_RE = re.compile(r"(HF_TOKEN=)[^\s'\"]+")

DEFAULT_CHUNK_SIZE_BYTES = 0  # 0 = disabled by default (set colab.transfer_chunk_kb > 0 to enable chunking)


def redact_colab_tokens(text: str) -> str:
    text = _TOKEN_PARAM_RE.sub(r"\1[REDACTED]", text)
    text = _HF_ENV_RE.sub(r"\1[REDACTED]", text)
    return _HF_TOKEN_RE.sub("hf_[REDACTED]", text)


def resolve_host_hf_token() -> str | None:
    """Resolve HF_TOKEN from host env or ~/.cache/huggingface/token (never stored in config.yaml)."""
    for env_name in ("HF_TOKEN", "HUGGING_FACE_HUB_TOKEN"):
        val = (os.environ.get(env_name) or "").strip()
        if val:
            return val
    cache_file = Path.home() / ".cache" / "huggingface" / "token"
    try:
        if cache_file.is_file():
            val = cache_file.read_text(encoding="utf-8").strip()
            if val:
                return val
    except OSError:
        pass
    return None


def _build_download_split_code(remote_path: str, chunk_size_bytes: int) -> str:
    """Build remote Python code that splits `remote_path` into chunks and emits `PUSTAKA_DL_CHUNKS <N>`."""
    return (
        "from pathlib import Path as _PustakaPath\n"
        f"_src = _PustakaPath({remote_path!r})\n"
        f"_chunk_size = {int(chunk_size_bytes)}\n"
        "_size = _src.stat().st_size\n"
        "if _size <= _chunk_size:\n"
        "    print('PUSTAKA_DL_CHUNKS 0', flush=True)\n"
        "else:\n"
        "    _idx = 0\n"
        "    with _src.open('rb') as _fh:\n"
        "        while True:\n"
        "            _buf = _fh.read(_chunk_size)\n"
        "            if not _buf:\n"
        "                break\n"
        "            _PustakaPath(f'/content/.pustaka_dl_{_idx:04d}.part').write_bytes(_buf)\n"
        "            _idx += 1\n"
        "    print(f'PUSTAKA_DL_CHUNKS {_idx}', flush=True)\n"
    )


def build_colorize_exec_code(
    remote_script: str,
    remote_input: str,
    remote_output: str,
    colorize_mode: str = "style",
    download_chunk_size_bytes: int = 0,
) -> str:
    """Build IPython-safe remote runner code that streams child stdout/stderr over IOPub.

    When `download_chunk_size_bytes > 0`, splits `remote_output` into download chunks
    in the same Jupyter exec session right after colorization finishes so Step 4 can
    download directly over HTTP without reopening a second WebSocket session.
    """
    mode = normalize_colorize_mode(colorize_mode)
    code = (
        "import glob, os, subprocess, sys\n"
        f"for _stale in [{remote_output!r}] + glob.glob('/content/.pustaka_dl_*.part'):\n"
        "    try:\n"
        "        os.unlink(_stale)\n"
        "    except OSError:\n"
        "        pass\n"
        "env = os.environ.copy()\n"
        "env['PYTHONUNBUFFERED'] = '1'\n"
        f"proc = subprocess.Popen([sys.executable, '-u', {remote_script!r}, "
        f"'--input', {remote_input!r}, '--output', {remote_output!r}, '--mode', {mode!r}], "
        "stdout=subprocess.PIPE, stderr=subprocess.STDOUT, "
        "text=True, errors='replace', bufsize=1, env=env)\n"
        "assert proc.stdout is not None\n"
        "for line in proc.stdout:\n"
        "    sys.stdout.write(line)\n"
        "    sys.stdout.flush()\n"
        "rc = proc.wait()\n"
        "if rc != 0:\n"
        "    raise SystemExit(rc)\n"
        f"try:\n    os.unlink({remote_input!r})\nexcept OSError:\n    pass\n"
    )
    if download_chunk_size_bytes > 0:
        code += _build_download_split_code(remote_output, download_chunk_size_bytes)
    return code


class _ColabDebugLogger:
    """Optional thread-safe, token-redacting per-job debug transcript writer."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._fh = self.path.open("a", encoding="utf-8", buffering=1)

    def write(self, message: str) -> None:
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        safe = redact_colab_tokens(message.rstrip("\r\n"))
        with self._lock:
            if not self._fh.closed:
                self._fh.write(f"[{ts}] {safe}\n")

    def close(self) -> None:
        with self._lock:
            if not self._fh.closed:
                self._fh.flush()
                self._fh.close()

CommandRunner = Callable[..., subprocess.CompletedProcess[str]]


@dataclass
class ColabUsageInfo:
    available: bool
    balance_cu: float | None = None
    usage_rate_per_hr: float | None = None
    active_assignments: int | None = None
    raw_output: str = ""
    fetched_at: str = ""
    error: str | None = None


def parse_colab_sessions(output: str) -> list[tuple[str, str]]:
    """Parse `colab sessions` output into `(tag, endpoint_or_name)` pairs.

    Example line:
        `[?] gpu-l4-s-ut-ass1a0-1u1nmvfjh168k | Hardware: L4 | Shape: Standard | Variant: GPU`
    Returns `[('?', 'gpu-l4-s-ut-ass1a0-1u1nmvfjh168k')]`.
    """
    sessions: list[tuple[str, str]] = []
    for raw in output.splitlines():
        m = _SESSION_LINE_RE.match(raw.strip())
        if not m:
            continue
        tag = m.group(1).strip()
        target = m.group(2).strip()
        if tag.lower() == "colab":
            continue
        sessions.append((tag, target))
    return sessions


def parse_colab_usage(output: str, *, fetched_at: str = "") -> ColabUsageInfo:
    bal_m = _BALANCE_RE.search(output)
    rate_m = _RATE_RE.search(output)
    act_m = _ACTIVE_RE.search(output)
    return ColabUsageInfo(
        available=bal_m is not None or rate_m is not None or act_m is not None,
        balance_cu=float(bal_m.group(1)) if bal_m else None,
        usage_rate_per_hr=float(rate_m.group(1)) if rate_m else None,
        active_assignments=int(act_m.group(1)) if act_m else None,
        raw_output=output.strip(),
        fetched_at=fetched_at or datetime.now(timezone.utc).isoformat(),
    )


def format_usage_log_line(prefix: str, info: ColabUsageInfo, *, start_balance: float | None = None) -> str:
    parts: list[str] = []
    if info.balance_cu is not None:
        delta = ""
        if start_balance is not None:
            used = max(0.0, start_balance - info.balance_cu)
            delta = f" (-{used:.2f} CU used)"
        parts.append(f"{info.balance_cu:.2f} CU{delta}")
    if info.usage_rate_per_hr is not None:
        parts.append(f"rate={info.usage_rate_per_hr:.2f}/hr")
    if info.active_assignments is not None:
        parts.append(f"active={info.active_assignments}")
    return f"[quota] {prefix}: {' | '.join(parts)}" if parts else f"[quota] {prefix}: unavailable"


class ColabCancelledError(RuntimeError):
    """Raised when a Colab job is cancelled by the user."""


class ColabRunnerError(RuntimeError):
    """Raised when a Colab CLI step fails."""


@dataclass
class ColabRunResult:
    gpu_used: str
    output_path: Path
    total_pages: int
    processed_pages: int
    skipped_color_pages: int


@dataclass
class ColabActiveSession:
    """Handle for a live Colab GPU session reused across consecutive queued jobs."""

    colab_exe: str
    session_name: str
    gpu_used: str
    start_balance_cu: float | None
    debug_logger: _ColabDebugLogger | None
    _lock_cm: Any
    closed: bool = False


def parse_gpu_candidates(gpu: str, *, allow_t4_fallback: bool) -> list[str]:
    primary = (gpu or "L4").strip().upper()
    candidates = [primary]
    if allow_t4_fallback and "T4" not in candidates:
        candidates.append("T4")
    return candidates


def _format_elapsed(seconds: float) -> str:
    total = max(0, int(round(seconds)))
    if total < 60:
        return f"{total}s"
    mins, secs = divmod(total, 60)
    if mins < 60:
        return f"{mins}m{secs:02d}s"
    hours, rem_mins = divmod(mins, 60)
    return f"{hours}h{rem_mins:02d}m"


class ColabComicRunner:
    """Runs comic colorization on Google Colab via `google-colab-cli` (`colab`).

    Enforces a strict exclusive lock (in-process + OS file lock) so two Colab GPU
    sessions can never overlap.
    """

    _PROCESS_SESSION_LOCK = threading.Lock()

    def __init__(
        self,
        config: AppConfig,
        *,
        cmd_runner: CommandRunner | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        chunk_size_bytes: int | None = None,
    ) -> None:
        self._config = config
        self._cmd_runner = cmd_runner
        self._sleep = sleep_fn
        raw_chunk_kb = int(config.colab.transfer_chunk_kb)
        cfg_chunk = 0 if raw_chunk_kb <= 0 else max(64, raw_chunk_kb) * 1024
        self._chunk_size_bytes = max(0, int(chunk_size_bytes)) if chunk_size_bytes is not None else cfg_chunk
        self._usage_lock = threading.Lock()
        self._usage_cache: tuple[float, ColabUsageInfo] | None = None
        self._active_session_lock = threading.Lock()
        self._active_session: tuple[str, str] | None = None

    def stop_active_session(self) -> None:
        """Best-effort teardown of any currently active Colab session (e.g. on server shutdown)."""
        with self._active_session_lock:
            active = self._active_session
        if active is None:
            return
        colab_exe, session_name = active
        try:
            proc = self._invoke(
                [colab_exe, "stop", "-s", session_name],
                label="stop runtime (shutdown)",
                timeout_sec=15.0,
            )
            if proc.returncode != 0:
                self._cleanup_orphaned_sessions(colab_exe)
        except Exception as exc:  # pragma: no cover - defensive cleanup
            _LOG.warning("Failed to stop Colab session %s on shutdown: %s", session_name, exc)

    def _cleanup_orphaned_sessions(
        self,
        colab_exe: str,
        *,
        on_log: Callable[[str], None] | None = None,
        debug_logger: _ColabDebugLogger | None = None,
    ) -> int:
        """Detect and terminate untracked `[?]` or stale `<session_prefix>-*` Colab runtimes.

        Must be called while holding `_exclusive_session_lock` so active Pustaka sessions are
        never disturbed.
        """
        prefix = f"{self._config.colab.session_prefix}-"
        try:
            proc = self._invoke(
                [colab_exe, "sessions"],
                label="list sessions",
                timeout_sec=15.0,
                debug_logger=debug_logger,
            )
        except Exception as exc:  # pragma: no cover - defensive guard
            _LOG.warning("Failed to list Colab sessions for orphan cleanup: %s", exc)
            return 0
        if proc.returncode != 0:
            return 0

        stopped = 0
        for tag, target in parse_colab_sessions(proc.stdout or ""):
            is_untracked = tag == "?"
            is_stale_pustaka = tag.startswith(prefix) or target.startswith(prefix)
            if not (is_untracked or is_stale_pustaka):
                continue
            stop_target = target if is_untracked else (tag if tag.startswith(prefix) else target)
            try:
                stop_proc = self._invoke(
                    [colab_exe, "stop", "-s", stop_target],
                    label=f"stop orphaned {stop_target}",
                    timeout_sec=20.0,
                    debug_logger=debug_logger,
                )
                if stop_proc.returncode == 0:
                    stopped += 1
                    msg = f"[colab] Terminated orphaned session '{stop_target}'"
                    if debug_logger is not None:
                        debug_logger.write(msg)
                    if on_log:
                        on_log(msg)
            except Exception as exc:  # pragma: no cover - defensive cleanup
                _LOG.warning("Failed to terminate orphaned Colab session %s: %s", stop_target, exc)
        return stopped

    @contextmanager
    def _exclusive_session_lock(self) -> Iterator[None]:
        lock_path = self._config.data_path / ".colab_session.lock"
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        with self._PROCESS_SESSION_LOCK:
            with lock_path.open("a+", encoding="utf-8") as lock_fh:
                fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX)
                try:
                    yield
                finally:
                    fcntl.flock(lock_fh.fileno(), fcntl.LOCK_UN)

    def get_usage(self, *, force_refresh: bool = False, cache_ttl_sec: float = 15.0) -> ColabUsageInfo:
        now_mono = time.monotonic()
        with self._usage_lock:
            if (
                not force_refresh
                and self._usage_cache is not None
                and (now_mono - self._usage_cache[0]) < cache_ttl_sec
            ):
                return self._usage_cache[1]

        fetched_at = datetime.now(timezone.utc).isoformat()
        cfg = self._config.colab
        if not cfg.enabled:
            return ColabUsageInfo(available=False, fetched_at=fetched_at, error="Colab disabled")

        colab_exe = detect_colab_binary(cfg.cli_binary) if self._cmd_runner is None else cfg.cli_binary
        if not colab_exe:
            return ColabUsageInfo(available=False, fetched_at=fetched_at, error="Colab CLI not found")

        try:
            proc = self._invoke([colab_exe, "usage"], label="usage", timeout_sec=15.0)
            out = (proc.stdout or proc.stderr or "").strip()
            if proc.returncode != 0:
                info = ColabUsageInfo(
                    available=False,
                    raw_output=out,
                    fetched_at=fetched_at,
                    error=out[-250:] or f"colab usage exited with {proc.returncode}",
                )
            else:
                info = parse_colab_usage(out, fetched_at=fetched_at)
        except Exception as exc:
            info = ColabUsageInfo(available=False, fetched_at=fetched_at, error=str(exc)[:250])

        with self._usage_lock:
            self._usage_cache = (time.monotonic(), info)
        return info

    def _invoke(
        self,
        cmd: list[str],
        *,
        label: str,
        input_text: str | None = None,
        on_line: Callable[[str], None] | None = None,
        cancel_event: threading.Event | None = None,
        heartbeat_interval_sec: float = 0.0,
        timeout_sec: float | None = None,
        debug_logger: _ColabDebugLogger | None = None,
    ) -> subprocess.CompletedProcess[str]:
        if cancel_event is not None and cancel_event.is_set():
            raise ColabCancelledError("Job cancelled before step started")

        start_ts = time.monotonic()
        if debug_logger is not None:
            debug_logger.write(f"CMD [{label}]: {' '.join(cmd)}")

        if self._cmd_runner is not None:
            try:
                proc = self._cmd_runner(cmd, input_text=input_text)
            except TypeError:
                proc = self._cmd_runner(cmd)
            if proc.stdout:
                for raw in proc.stdout.splitlines():
                    cleaned = redact_colab_tokens(raw.strip())
                    if cleaned:
                        if debug_logger is not None:
                            debug_logger.write(f"OUT [{label}]: {cleaned}")
                        if on_line:
                            on_line(cleaned)
            if proc.stderr and debug_logger is not None:
                for raw in proc.stderr.splitlines():
                    cleaned = redact_colab_tokens(raw.strip())
                    if cleaned:
                        debug_logger.write(f"ERR [{label}]: {cleaned}")
            if debug_logger is not None:
                debug_logger.write(
                    f"EXIT [{label}]: rc={proc.returncode} elapsed={time.monotonic() - start_ts:.2f}s"
                )
            return proc

        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE if input_text is not None else None,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )

        stdin_thread: threading.Thread | None = None
        if input_text is not None and proc.stdin is not None:
            def _write_stdin() -> None:
                assert proc.stdin is not None
                try:
                    proc.stdin.write(input_text)
                    proc.stdin.flush()
                except OSError:
                    pass
                finally:
                    try:
                        proc.stdin.close()
                    except OSError:
                        pass

            stdin_thread = threading.Thread(target=_write_stdin, daemon=True)
            stdin_thread.start()

        start_ts = time.monotonic()
        lock = threading.Lock()
        timing = {"last_out": start_ts, "last_hb": start_ts}
        stop_bg = threading.Event()
        timed_out = threading.Event()

        def _terminate_and_kill() -> None:
            try:
                proc.terminate()
            except OSError:
                return
            try:
                proc.wait(timeout=3.0)
            except subprocess.TimeoutExpired:
                try:
                    proc.kill()
                except OSError:
                    pass

        def _watcher_loop() -> None:
            while not stop_bg.wait(0.25):
                if cancel_event is not None and cancel_event.is_set():
                    _terminate_and_kill()
                    return
                now = time.monotonic()
                if timeout_sec is not None and (now - start_ts) >= timeout_sec:
                    timed_out.set()
                    _terminate_and_kill()
                    return
                if heartbeat_interval_sec > 0 and on_line is not None:
                    with lock:
                        silent = now - timing["last_out"]
                        since_hb = now - timing["last_hb"]
                        emit_hb = silent >= heartbeat_interval_sec and since_hb >= heartbeat_interval_sec
                        if emit_hb:
                            timing["last_hb"] = now
                    if emit_hb:
                        ts = datetime.now().strftime("%H:%M:%S")
                        on_line(
                            f"[{ts}] [colab hb] {label} | elapsed={_format_elapsed(now - start_ts)}"
                        )

        watcher = threading.Thread(target=_watcher_loop, daemon=True)
        watcher.start()

        tail: list[str] = []
        try:
            if proc.stdout is not None:
                for raw in proc.stdout:
                    with lock:
                        timing["last_out"] = time.monotonic()
                    line = redact_colab_tokens(raw.rstrip("\r\n"))
                    if line:
                        if debug_logger is not None:
                            debug_logger.write(f"OUT [{label}]: {line}")
                        if on_line:
                            on_line(line)
                        tail.append(line)
                        if len(tail) > 60:
                            tail.pop(0)
            rc = proc.wait()
        finally:
            stop_bg.set()
            watcher.join(timeout=1.5)
            if stdin_thread is not None:
                stdin_thread.join(timeout=1.0)
            if proc.stdout is not None:
                try:
                    proc.stdout.close()
                except OSError:
                    pass

        if cancel_event is not None and cancel_event.is_set():
            if debug_logger is not None:
                debug_logger.write(f"CANCELLED [{label}] after {time.monotonic() - start_ts:.2f}s")
            raise ColabCancelledError("Job cancelled during execution")
        if timed_out.is_set():
            if debug_logger is not None:
                debug_logger.write(f"TIMEOUT [{label}]: timed out after {timeout_sec}s")
            return subprocess.CompletedProcess(
                cmd, 124, "\n".join(tail), f"Command timed out after {timeout_sec}s"
            )

        if debug_logger is not None:
            debug_logger.write(
                f"EXIT [{label}]: rc={rc} elapsed={time.monotonic() - start_ts:.2f}s"
            )
        return subprocess.CompletedProcess(cmd, rc, "\n".join(tail), "")

    def _run_checked(
        self,
        cmd: list[str],
        *,
        label: str,
        input_text: str | None = None,
        on_line: Callable[[str], None] | None = None,
        cancel_event: threading.Event | None = None,
        retries: int = 0,
        retry_wait_sec: int = 0,
        heartbeat_interval_sec: float = 0.0,
        timeout_sec: float | None = None,
        on_timeout: Callable[[], None] | None = None,
        debug_logger: _ColabDebugLogger | None = None,
    ) -> subprocess.CompletedProcess[str]:
        last_err: ColabRunnerError | None = None
        for attempt in range(max(0, retries) + 1):
            proc = self._invoke(
                cmd,
                label=label,
                input_text=input_text,
                on_line=on_line,
                cancel_event=cancel_event,
                heartbeat_interval_sec=heartbeat_interval_sec,
                timeout_sec=timeout_sec,
                debug_logger=debug_logger,
            )
            if proc.returncode == 0:
                return proc
            if proc.returncode == 124 and on_timeout is not None:
                on_timeout()
            detail = redact_colab_tokens((proc.stderr or proc.stdout or "").strip())
            last_err = ColabRunnerError(
                f"Colab command failed ({label}, exit {proc.returncode}): {detail[-400:]}"
            )
            if attempt < retries:
                if on_line:
                    on_line(
                        f"[colab] {label} failed (exit {proc.returncode}); "
                        f"retrying {attempt + 1}/{retries} in {retry_wait_sec}s..."
                    )
                if retry_wait_sec > 0:
                    if cancel_event is not None:
                        if cancel_event.wait(retry_wait_sec):
                            raise ColabCancelledError("Job cancelled during retry backoff")
                    else:
                        self._sleep(retry_wait_sec)
        assert last_err is not None
        raise last_err

    def _upload_file(
        self,
        colab_exe: str,
        session_name: str,
        local_path: Path,
        remote_path: str,
        *,
        on_line: Callable[[str], None] | None,
        cancel_event: threading.Event | None,
        debug_logger: _ColabDebugLogger | None = None,
        override_chunk_bytes: int | None = None,
    ) -> None:
        cfg = self._config.colab
        file_size = local_path.stat().st_size
        eff_chunk = self._chunk_size_bytes if override_chunk_bytes is None else override_chunk_bytes
        if eff_chunk <= 0 or file_size <= eff_chunk:
            try:
                self._run_checked(
                    [colab_exe, "upload", "-s", session_name, str(local_path), remote_path],
                    label=f"upload {local_path.name}",
                    on_line=on_line,
                    cancel_event=cancel_event,
                    retries=cfg.upload_retries,
                    retry_wait_sec=cfg.upload_retry_wait_sec,
                    heartbeat_interval_sec=cfg.heartbeat_interval_sec,
                    debug_logger=debug_logger,
                )
                return
            except ColabRunnerError as exc:
                err_lower = str(exc).lower()
                fallback_chunk = 2048 * 1024  # 2 MiB automatic fallback
                if (
                    eff_chunk <= 0
                    and file_size > fallback_chunk
                    and ("timed out" in err_lower or "ssleoferror" in err_lower or "timeout" in err_lower)
                ):
                    if on_line:
                        on_line(
                            f"[upload] Direct upload timed out for {local_path.name}; "
                            "falling back to 2 MiB chunked upload..."
                        )
                    self._upload_file(
                        colab_exe,
                        session_name,
                        local_path,
                        remote_path,
                        on_line=on_line,
                        cancel_event=cancel_event,
                        debug_logger=debug_logger,
                        override_chunk_bytes=fallback_chunk,
                    )
                    return
                raise

        total_chunks = math.ceil(file_size / eff_chunk)
        if on_line:
            mb = file_size / (1024 * 1024)
            on_line(
                f"[upload] Splitting {local_path.name} ({mb:.1f} MB) into {total_chunks} chunks..."
            )
        with tempfile.TemporaryDirectory(prefix="pustaka_up_") as tmp_dir:
            tmp_root = Path(tmp_dir)
            with local_path.open("rb") as src_fh:
                for idx in range(total_chunks):
                    chunk_bytes = src_fh.read(eff_chunk)
                    part_local = tmp_root / f"part_{idx:04d}"
                    part_local.write_bytes(chunk_bytes)
                    part_remote = f"/content/.pustaka_up_{idx:04d}.part"
                    self._run_checked(
                        [colab_exe, "upload", "-s", session_name, str(part_local), part_remote],
                        label=f"upload chunk {idx + 1}/{total_chunks}",
                        on_line=on_line,
                        cancel_event=cancel_event,
                        retries=cfg.upload_retries,
                        retry_wait_sec=cfg.upload_retry_wait_sec,
                        heartbeat_interval_sec=cfg.heartbeat_interval_sec,
                        debug_logger=debug_logger,
                    )
                    part_local.unlink(missing_ok=True)
                    if on_line:
                        pct = round(((idx + 1) / total_chunks) * 100)
                        on_line(f"[upload] Chunk {idx + 1}/{total_chunks} ({pct}%)")

        reassemble_code = (
            "import os\n"
            "from pathlib import Path\n"
            f"out = Path({remote_path!r})\n"
            f"parts = [Path(f'/content/.pustaka_up_{{idx:04d}}.part') for idx in range({total_chunks})]\n"
            "if not all(p.exists() for p in parts):\n"
            "    if out.is_file() and out.stat().st_size > 0:\n"
            "        print(f'[upload] Reassembled {out.name} ({out.stat().st_size} bytes)', flush=True)\n"
            "    else:\n"
            "        raise FileNotFoundError('Missing upload chunks during reassembly')\n"
            "else:\n"
            "    tmp = out.with_name(out.name + '.tmp')\n"
            "    with tmp.open('wb') as dst:\n"
            "        for part in parts:\n"
            "            dst.write(part.read_bytes())\n"
            "    os.replace(tmp, out)\n"
            "    for part in parts:\n"
            "        part.unlink(missing_ok=True)\n"
            "    print(f'[upload] Reassembled {out.name} ({out.stat().st_size} bytes)', flush=True)\n"
        )
        self._run_checked(
            [colab_exe, "exec", "-s", session_name, "--timeout", "120"],
            label="reassemble upload",
            input_text=reassemble_code,
            on_line=on_line,
            cancel_event=cancel_event,
            retries=cfg.upload_retries,
            retry_wait_sec=cfg.upload_retry_wait_sec,
            heartbeat_interval_sec=cfg.heartbeat_interval_sec,
            debug_logger=debug_logger,
        )

    def _download_file(
        self,
        colab_exe: str,
        session_name: str,
        remote_path: str,
        output_path: Path,
        *,
        on_line: Callable[[str], None] | None,
        cancel_event: threading.Event | None,
        debug_logger: _ColabDebugLogger | None = None,
        pre_split_chunks: int | None = None,
    ) -> None:
        cfg = self._config.colab
        output_path.parent.mkdir(parents=True, exist_ok=True)

        if self._chunk_size_bytes <= 0:
            self._run_checked(
                [colab_exe, "download", "-s", session_name, remote_path, str(output_path)],
                label="download result",
                on_line=on_line,
                cancel_event=cancel_event,
                retries=cfg.upload_retries,
                retry_wait_sec=cfg.upload_retry_wait_sec,
                heartbeat_interval_sec=cfg.heartbeat_interval_sec,
                debug_logger=debug_logger,
            )
            return

        if pre_split_chunks is not None:
            dl_chunks = pre_split_chunks
        else:
            split_code = _build_download_split_code(remote_path, self._chunk_size_bytes)
            dl_chunks = 0

            def _capture_chunks(line: str) -> None:
                nonlocal dl_chunks
                if m := _DL_CHUNKS_RE.match(line.strip()):
                    dl_chunks = int(m.group(1))
                elif on_line:
                    on_line(line)

            try:
                self._run_checked(
                    [colab_exe, "exec", "-s", session_name, "--timeout", "120"],
                    label="prepare download",
                    input_text=split_code,
                    on_line=_capture_chunks,
                    cancel_event=cancel_event,
                    retries=cfg.upload_retries,
                    retry_wait_sec=cfg.upload_retry_wait_sec,
                    heartbeat_interval_sec=cfg.heartbeat_interval_sec,
                    debug_logger=debug_logger,
                )
            except ColabRunnerError as exc:
                # If the Jupyter WebSocket dropped after colorization, fall back to direct HTTP
                # download via Colab's Contents API so the finished comic is not discarded.
                dl_chunks = 0
                warn_msg = (
                    f"[download] Chunk preparation via exec failed ({exc}); "
                    "falling back to direct HTTP download..."
                )
                if debug_logger is not None:
                    debug_logger.write(warn_msg)
                if on_line:
                    on_line(warn_msg)

        if dl_chunks <= 0:
            self._run_checked(
                [colab_exe, "download", "-s", session_name, remote_path, str(output_path)],
                label="download result",
                on_line=on_line,
                cancel_event=cancel_event,
                retries=cfg.upload_retries,
                retry_wait_sec=cfg.upload_retry_wait_sec,
                heartbeat_interval_sec=cfg.heartbeat_interval_sec,
                debug_logger=debug_logger,
            )
            return

        if on_line:
            on_line(f"[download] Downloading colorized comic in {dl_chunks} chunks...")
        with tempfile.TemporaryDirectory(prefix="pustaka_dl_") as tmp_dir:
            tmp_root = Path(tmp_dir)
            with output_path.open("wb") as dst_fh:
                for idx in range(dl_chunks):
                    part_remote = f"/content/.pustaka_dl_{idx:04d}.part"
                    part_local = tmp_root / f"part_{idx:04d}"
                    self._run_checked(
                        [colab_exe, "download", "-s", session_name, part_remote, str(part_local)],
                        label=f"download chunk {idx + 1}/{dl_chunks}",
                        on_line=on_line,
                        cancel_event=cancel_event,
                        retries=cfg.upload_retries,
                        retry_wait_sec=cfg.upload_retry_wait_sec,
                        heartbeat_interval_sec=cfg.heartbeat_interval_sec,
                        debug_logger=debug_logger,
                    )
                    dst_fh.write(part_local.read_bytes())
                    part_local.unlink(missing_ok=True)
                    if on_line:
                        pct = round(((idx + 1) / dl_chunks) * 100)
                        on_line(f"[download] Chunk {idx + 1}/{dl_chunks} ({pct}%)")

    def _stop_session_remote(
        self,
        colab_exe: str,
        session_name: str,
        *,
        start_balance_cu: float | None = None,
        on_log: Callable[[str], None] | None = None,
        debug_logger: _ColabDebugLogger | None = None,
    ) -> None:
        """Unconditionally close a Colab session (never passes cancel_event so teardown always runs)."""
        closed = False
        for stop_attempt in range(2):
            try:
                stop_proc = self._invoke(
                    [colab_exe, "stop", "-s", session_name],
                    label="stop runtime" if stop_attempt == 0 else "stop runtime (retry)",
                    timeout_sec=20.0,
                    debug_logger=debug_logger,
                )
                if stop_proc.returncode == 0:
                    closed = True
                    break
            except Exception as exc:  # pragma: no cover - defensive cleanup
                _LOG.warning("Failed to stop Colab session %s: %s", session_name, exc)
        if not closed:
            orphans_stopped = self._cleanup_orphaned_sessions(
                colab_exe,
                on_log=on_log,
                debug_logger=debug_logger,
            )
            if orphans_stopped > 0:
                closed = True
        if on_log:
            on_log(
                f"[colab] Closed session '{session_name}'"
                if closed
                else f"[colab] Attempted to close session '{session_name}'"
            )
        with self._active_session_lock:
            if self._active_session and self._active_session[1] == session_name:
                self._active_session = None

        end_usage = self.get_usage(force_refresh=True)
        if end_usage.available:
            end_line = format_usage_log_line(
                "End",
                end_usage,
                start_balance=start_balance_cu,
            )
            if debug_logger is not None:
                debug_logger.write(end_line)
            if on_log:
                on_log(end_line)

    def open_session(
        self,
        *,
        gpu: str | None = None,
        allow_t4_fallback: bool | None = None,
        on_status: Callable[[str, str, float | None], None] | None = None,
        on_log: Callable[[str], None] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> ColabActiveSession:
        """Acquire exclusive lock, provision 1 Colab GPU VM, and upload `colorize_comic.py` once."""
        cfg = self._config.colab
        if not cfg.enabled:
            raise ColabRunnerError("Colab processing is disabled in config.yaml")

        colab_exe = detect_colab_binary(cfg.cli_binary) if self._cmd_runner is None else cfg.cli_binary
        if not colab_exe:
            raise ColabRunnerError(
                f"Colab CLI '{cfg.cli_binary}' not found on PATH or ~/.local/bin. "
                "Install google-colab-cli and sign in first."
            )

        worker_script = self._config.colab_worker_path
        if not worker_script.is_file():
            raise ColabRunnerError(f"Colab worker script not found: {worker_script}")

        eff_t4_fallback = cfg.allow_t4_fallback if allow_t4_fallback is None else bool(allow_t4_fallback)
        candidates = parse_gpu_candidates(
            gpu or cfg.default_gpu,
            allow_t4_fallback=eff_t4_fallback,
        )
        session_name = (
            f"{cfg.session_prefix}-"
            f"{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')}-"
            f"{uuid.uuid4().hex[:6]}"
        )
        remote_script = "/content/colorize_comic.py"

        debug_logger: _ColabDebugLogger | None = None
        if cfg.debug_logs:
            debug_logger = _ColabDebugLogger(self._config.colab_debug_log_path / f"{session_name}.log")
            debug_logger.write(f"SESSION START session={session_name} candidates={candidates}")
            if on_log:
                on_log(f"[debug] Full Colab log: {debug_logger.path}")

        lock_cm = self._exclusive_session_lock()
        lock_cm.__enter__()
        session_attempted = False
        start_balance_cu: float | None = None
        try:
            # 0. Log starting Colab quota
            start_usage = self.get_usage(force_refresh=True)
            if start_usage.available:
                start_balance_cu = start_usage.balance_cu
                start_line = format_usage_log_line("Start", start_usage)
                if debug_logger is not None:
                    debug_logger.write(start_line)
                if on_log:
                    on_log(start_line)

            # 0.5 Pre-flight cleanup of any untracked `[?]` or stale `pustaka-*` Colab runtimes
            self._cleanup_orphaned_sessions(
                colab_exe,
                on_log=on_log,
                debug_logger=debug_logger,
            )

            def _defensive_stop() -> None:
                try:
                    proc = self._invoke(
                        [colab_exe, "stop", "-s", session_name],
                        label="stop timed-out runtime",
                        timeout_sec=15.0,
                        debug_logger=debug_logger,
                    )
                    if proc.returncode != 0:
                        self._cleanup_orphaned_sessions(
                            colab_exe,
                            on_log=on_log,
                            debug_logger=debug_logger,
                        )
                except Exception:
                    pass

            # 1. Provision GPU runtime
            gpu_used: str | None = None
            last_err: Exception | None = None
            for idx, cand in enumerate(candidates):
                if on_status:
                    on_status("provisioning", f"Provisioning Colab {cand} GPU...", 2.0)
                session_attempted = True
                with self._active_session_lock:
                    self._active_session = (colab_exe, session_name)
                try:
                    self._run_checked(
                        [colab_exe, "new", "-s", session_name, "--gpu", cand],
                        label=f"provision {cand}",
                        on_line=on_log,
                        cancel_event=cancel_event,
                        retries=cfg.provision_retries,
                        retry_wait_sec=cfg.provision_retry_wait_sec,
                        heartbeat_interval_sec=cfg.heartbeat_interval_sec,
                        timeout_sec=float(cfg.provision_timeout_sec),
                        on_timeout=_defensive_stop,
                        debug_logger=debug_logger,
                    )
                    gpu_used = cand
                    break
                except ColabRunnerError as exc:
                    last_err = exc
                    if idx + 1 < len(candidates):
                        fallback_msg = f"[colab] Falling back from {cand} to {candidates[idx + 1]}..."
                        if debug_logger is not None:
                            debug_logger.write(fallback_msg)
                        if on_log:
                            on_log(fallback_msg)
            if gpu_used is None:
                assert last_err is not None
                raise last_err

            active_usage = self.get_usage(force_refresh=True)
            if active_usage.available:
                active_line = format_usage_log_line(f"Runtime active ({gpu_used})", active_usage)
                if debug_logger is not None:
                    debug_logger.write(active_line)
                if on_log:
                    on_log(active_line)

            # 2. Upload worker script once per session
            if on_status:
                on_status("uploading", f"Uploading worker script to Colab {gpu_used}...", 6.0)
            self._upload_file(
                colab_exe,
                session_name,
                worker_script,
                remote_script,
                on_line=on_log,
                cancel_event=cancel_event,
                debug_logger=debug_logger,
            )

            return ColabActiveSession(
                colab_exe=colab_exe,
                session_name=session_name,
                gpu_used=gpu_used,
                start_balance_cu=start_balance_cu,
                debug_logger=debug_logger,
                _lock_cm=lock_cm,
            )
        except BaseException as exc:
            if debug_logger is not None:
                debug_logger.write(f"SESSION OPEN FAILED: {type(exc).__name__}: {exc}")
            try:
                if session_attempted:
                    self._stop_session_remote(
                        colab_exe,
                        session_name,
                        start_balance_cu=start_balance_cu,
                        on_log=on_log,
                        debug_logger=debug_logger,
                    )
            finally:
                if debug_logger is not None:
                    debug_logger.close()
                lock_cm.__exit__(None, None, None)
            raise

    def run_in_session(
        self,
        session: ColabActiveSession,
        *,
        input_path: Path,
        output_path: Path,
        colorize_mode: str = "style",
        on_status: Callable[[str, str, float | None], None] | None = None,
        on_progress: Callable[[int, int, int], None] | None = None,
        on_log: Callable[[str], None] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> ColabRunResult:
        """Upload, colorize, and download one comic inside an already-open Colab session."""
        cfg = self._config.colab
        ext = input_path.suffix.lower() or ".cbz"
        remote_input = f"/content/input_comic{ext}"
        remote_output = "/content/output_comic.cbz"
        remote_script = "/content/colorize_comic.py"
        debug_logger = session.debug_logger

        if debug_logger is not None:
            debug_logger.write(
                f"JOB START session={session.session_name} input={input_path} mode={colorize_mode}"
            )

        stats = {"processed": 0, "total": 0, "skipped": 0}
        dl_state: dict[str, int | None] = {"chunks": None}

        def _handle_line(line: str) -> None:
            if m := _DL_CHUNKS_RE.match(line.strip()):
                dl_state["chunks"] = int(m.group(1))
                return
            if on_log:
                on_log(line)
            if m := _STAGE_RE.match(line):
                if on_status:
                    on_status("running", m.group(1), None)
            elif m := _PROGRESS_RE.match(line):
                processed, total, skipped = int(m.group(1)), int(m.group(2)), int(m.group(3))
                stats["processed"] = processed
                stats["total"] = total
                stats["skipped"] = skipped
                if on_progress:
                    on_progress(processed, total, skipped)

        try:
            if on_status:
                on_status("uploading", f"Uploading {input_path.name} to Colab {session.gpu_used}...", 8.0)
            self._upload_file(
                session.colab_exe,
                session.session_name,
                input_path,
                remote_input,
                on_line=_handle_line,
                cancel_event=cancel_event,
                debug_logger=debug_logger,
            )

            if on_status:
                on_status("running", f"Starting colorization on Colab {session.gpu_used}...", 12.0)
            exec_code = build_colorize_exec_code(
                remote_script,
                remote_input,
                remote_output,
                colorize_mode=colorize_mode,
                download_chunk_size_bytes=self._chunk_size_bytes,
            )
            exec_cmd = [
                session.colab_exe,
                "exec",
                "-s",
                session.session_name,
                "--timeout",
                "0",
                "--env",
                "PYTHONUNBUFFERED=1",
            ]
            hf_token = resolve_host_hf_token()
            if hf_token:
                exec_cmd.extend(["--env", f"HF_TOKEN={hf_token}"])
            self._run_checked(
                exec_cmd,
                label="colorize comic",
                input_text=exec_code,
                on_line=_handle_line,
                cancel_event=cancel_event,
                heartbeat_interval_sec=cfg.heartbeat_interval_sec,
                debug_logger=debug_logger,
            )

            if on_status:
                on_status("downloading", "Downloading colorized comic from Colab...", 94.0)
            self._download_file(
                session.colab_exe,
                session.session_name,
                remote_output,
                output_path,
                on_line=_handle_line,
                cancel_event=cancel_event,
                debug_logger=debug_logger,
                pre_split_chunks=dl_state["chunks"],
            )

            if debug_logger is not None:
                debug_logger.write(
                    f"JOB COMPLETE gpu={session.gpu_used} pages={stats['processed']}/{stats['total']} "
                    f"skipped={stats['skipped']}"
                )
            return ColabRunResult(
                gpu_used=session.gpu_used,
                output_path=output_path,
                total_pages=stats["total"],
                processed_pages=stats["processed"],
                skipped_color_pages=stats["skipped"],
            )
        except Exception as exc:
            if debug_logger is not None:
                debug_logger.write(f"JOB FAILED: {type(exc).__name__}: {exc}")
            raise

    def close_session(
        self,
        session: ColabActiveSession,
        *,
        on_log: Callable[[str], None] | None = None,
    ) -> None:
        """Close a Colab session, log end quota, and release the exclusive session lock."""
        if session.closed:
            return
        session.closed = True
        try:
            self._stop_session_remote(
                session.colab_exe,
                session.session_name,
                start_balance_cu=session.start_balance_cu,
                on_log=on_log,
                debug_logger=session.debug_logger,
            )
        finally:
            if session.debug_logger is not None:
                session.debug_logger.close()
            session._lock_cm.__exit__(None, None, None)

    def colorize_comic(
        self,
        *,
        input_path: Path,
        output_path: Path,
        gpu: str | None = None,
        allow_t4_fallback: bool | None = None,
        colorize_mode: str = "style",
        on_status: Callable[[str, str, float | None], None] | None = None,
        on_progress: Callable[[int, int, int], None] | None = None,
        on_log: Callable[[str], None] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> ColabRunResult:
        """Single-shot convenience wrapper: open session, colorize one comic, close session."""
        session = self.open_session(
            gpu=gpu,
            allow_t4_fallback=allow_t4_fallback,
            on_status=on_status,
            on_log=on_log,
            cancel_event=cancel_event,
        )
        try:
            return self.run_in_session(
                session,
                input_path=input_path,
                output_path=output_path,
                colorize_mode=colorize_mode,
                on_status=on_status,
                on_progress=on_progress,
                on_log=on_log,
                cancel_event=cancel_event,
            )
        finally:
            self.close_session(session, on_log=on_log)
