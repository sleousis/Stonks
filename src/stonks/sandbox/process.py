"""The subprocess sandbox: one locked-down Python worker per session.

The worker (``python -I -m stonks.sandbox.worker``) starts with a scrubbed
environment in its own temp directory, sends its process id, then loads the
user module behind the guard of :mod:`stonks.sandbox.guard`. Calls go over
its stdin and stdout; a reader thread lets every wait have a deadline, so a
runaway loop costs one call's timeout and the worker, never the server
(REQ-STRAT-CODE-6, P49). A whole run's limit (:mod:`stonks.sandbox.limits`)
shortens the calls inside it.
"""

from __future__ import annotations

import contextlib
import os
import pickle
import queue
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import weakref
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from stonks.logging import get_logger
from stonks.sandbox import kernel, wire
from stonks.sandbox.base import (
    CodeSandbox,
    LakeReader,
    SandboxCallError,
    SandboxCrashed,
    SandboxSession,
    SandboxTimeout,
)
from stonks.sandbox.limits import time_left
from stonks.sandbox.settings import SandboxSettings

__all__ = ["SubprocessSandbox", "SubprocessSession", "clean_environment"]

_log = get_logger("stonks.sandbox")

#: Environment variables the worker keeps: what Python and the C runtime
#: need to start. Nothing else of the server's environment goes in.
_KEPT_ENV = (
    "SYSTEMROOT",
    "SYSTEMDRIVE",
    "WINDIR",
    "PATH",
    "PATHEXT",
    "LANG",
    "LC_ALL",
    "TZ",
    "NUMBER_OF_PROCESSORS",
    "PROCESSOR_ARCHITECTURE",
)
_EOF = object()


def clean_environment(workdir: Path) -> dict[str, str]:
    """The worker's environment: a few start-up variables, the temp
    directory as ``TEMP`` and ``HOME``, and single-threaded math libraries."""
    env = {k: os.environ[k] for k in _KEPT_ENV if k in os.environ}
    home = str(workdir)
    env.update(
        TEMP=home,
        TMP=home,
        TMPDIR=home,
        HOME=home,
        USERPROFILE=home,
        PYTHONIOENCODING="utf-8",
        PYTHONDONTWRITEBYTECODE="1",
        OPENBLAS_NUM_THREADS="1",
        OMP_NUM_THREADS="1",
        MKL_NUM_THREADS="1",
        NUMEXPR_NUM_THREADS="1",
    )
    return env


class SubprocessSandbox(CodeSandbox):
    """Runs each user module in its own worker process.

    ``deny_roots`` are directories the worker may never read even when they
    sit under a readable root (the data directory, the user strategies
    directory)."""

    def __init__(self, settings: SandboxSettings, *, deny_roots: Sequence[Path] = ()) -> None:
        self._settings = settings
        self._deny = tuple(Path(p) for p in deny_roots)

    @property
    def settings(self) -> SandboxSettings:
        return self._settings

    def open(self, file: Path, module_name: str) -> SubprocessSession:
        return SubprocessSession(self._settings, Path(file), module_name, self._deny)


class SubprocessSession(SandboxSession):
    def __init__(
        self,
        settings: SandboxSettings,
        file: Path,
        module_name: str,
        deny_roots: Sequence[Path],
    ) -> None:
        self._settings = settings
        self._lock = threading.RLock()
        self._max_bytes = settings.max_message_mb * 1024 * 1024
        self._workdir = Path(tempfile.mkdtemp(prefix="stonks-sandbox-")).resolve()
        self._messages: queue.Queue[Any] = queue.Queue()
        self._worker_pid: int | None = None
        self._closed = False
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        self._proc = subprocess.Popen(
            [sys.executable, "-I", "-m", "stonks.sandbox.worker"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            cwd=self._workdir,
            env=clean_environment(self._workdir),
            creationflags=creationflags,
            start_new_session=os.name != "nt",
        )
        self._pids: list[int | None] = [None]
        self._finalizer = weakref.finalize(self, _cleanup, self._proc, self._workdir, self._pids)
        # A plain function, not a bound method: the thread must not keep
        # the session alive, or its finalizer would never stop the worker.
        self._reader = threading.Thread(
            target=_read_loop,
            args=(self._proc.stdout, self._messages, self._max_bytes),
            name="sandbox-reader",
            daemon=True,
        )
        self._reader.start()
        boot = {
            "file": str(Path(file).resolve()),
            "module": module_name,
            "workdir": str(self._workdir),
            "memory_mb": settings.memory_mb,
            "cpu_seconds": settings.cpu_seconds,
            "max_artifact_mb": settings.max_artifact_mb,
            "deny_roots": [str(Path(p).resolve()) for p in deny_roots],
        }
        deadline = time.monotonic() + settings.start_timeout_seconds
        try:
            hello = self._next(deadline)
            if not isinstance(hello, dict) or not isinstance(hello.get("pid"), int):
                raise SandboxCrashed("the sandbox worker did not start")
            self._worker_pid = int(hello["pid"])
            self._pids[0] = self._worker_pid
            self._send(boot)
            reply = self._next(deadline)
            self.describe = self._result(reply)
        except BaseException:
            self.close()
            raise
        _log.info(
            "sandbox.started",
            module=module_name,
            layers=self.describe.get("layers"),
        )
        missing = [n for n in kernel.LAYERS if n not in (self.describe.get("layers") or ())]
        if missing and sys.platform.startswith("linux"):
            _log.warning("sandbox.kernel_layer_missing", module=module_name, missing=missing)

    # ---- plumbing ----------------------------------------------------------

    def _send(self, message: dict[str, Any]) -> None:
        stdin = self._proc.stdin
        assert stdin is not None
        try:
            wire.write_frame(stdin, pickle.dumps(message, protocol=pickle.HIGHEST_PROTOCOL))
        except (BrokenPipeError, OSError, ValueError) as exc:
            self._stop()
            raise SandboxCrashed("the sandbox worker stopped") from exc

    def _next(self, deadline: float) -> Any:
        remaining = deadline - time.monotonic()
        try:
            item = self._messages.get(timeout=max(remaining, 0.0))
        except queue.Empty:
            self._stop()
            raise SandboxTimeout(
                "the strategy code ran past its time limit and was stopped"
            ) from None
        if item is _EOF:
            self._stop()
            raise SandboxCrashed(
                "the sandbox worker stopped (it may have passed its memory or CPU limit)"
            )
        if isinstance(item, Exception):
            self._stop()
            raise SandboxCrashed(f"the sandbox worker broke the protocol: {item}")
        return item

    @staticmethod
    def _result(reply: Any) -> Any:
        if not isinstance(reply, dict):
            raise SandboxCrashed("the sandbox worker sent a malformed reply")
        if reply.get("ok") is True:
            return reply.get("result")
        line = reply.get("line")
        raise SandboxCallError(
            str(reply.get("error_type") or "Error")[:80],
            str(reply.get("message") or "")[:2000],
            line=line if type(line) is int and line > 0 else None,
            rule=reply.get("rule") is True,
        )

    def _stop(self) -> None:
        self._closed = True
        _cleanup(self._proc, self._workdir, self._pids)

    # ---- SandboxSession -------------------------------------------------------

    @property
    def alive(self) -> bool:
        return not self._closed and self._proc.poll() is None

    @property
    def workdir(self) -> Path:
        return self._workdir

    def call(
        self,
        op: str,
        payload: dict[str, Any],
        *,
        lake: LakeReader | None = None,
        timeout: float | None = None,
    ) -> Any:
        with self._lock:
            if not self.alive:
                raise SandboxCrashed("the sandbox worker is not running")
            limit = self._settings.call_timeout_seconds if timeout is None else timeout
            left = time_left()
            if left is not None:  # the whole run's deadline (sandbox/limits.py)
                if left <= 0:
                    raise SandboxTimeout("the run passed its time limit")
                limit = min(limit, left)
            deadline = time.monotonic() + limit
            self._send({"op": op, **payload})
            while True:
                message = self._next(deadline)
                if isinstance(message, dict) and "lake" in message:
                    self._send(_serve_lake(lake, message))
                    continue
                return self._result(message)

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            stdin = self._proc.stdin
            with contextlib.suppress(OSError, ValueError):
                if stdin is not None:
                    stdin.close()
            with contextlib.suppress(subprocess.TimeoutExpired):
                self._proc.wait(timeout=5)
            self._finalizer()


def _read_loop(stream: Any, messages: queue.Queue[Any], max_bytes: int) -> None:
    try:
        while True:
            body = wire.read_frame(stream, max_bytes)
            if body is None:
                break
            messages.put(wire.decode(body))
    except Exception as exc:  # a broken or oversized message
        messages.put(exc)
    messages.put(_EOF)


def _serve_lake(lake: LakeReader | None, message: dict[str, Any]) -> dict[str, Any]:
    if lake is None:
        return {"ok": False, "message": "no data is available to this call"}
    method = message.get("lake")
    args = message.get("args") or []
    kwargs = message.get("kwargs") or {}
    if not isinstance(method, str) or not isinstance(args, list) or not isinstance(kwargs, dict):
        return {"ok": False, "message": "malformed data read"}
    try:
        return {"ok": True, "value": lake(method, args, kwargs)}
    except Exception as exc:
        return {"ok": False, "message": f"{type(exc).__name__}: {exc}"}


def _cleanup(proc: subprocess.Popen[bytes], workdir: Path, pids: list[int | None]) -> None:
    """Stop the worker (the launcher and, on Windows, the interpreter it
    started) and remove its temp directory."""
    if proc.poll() is None:
        worker = pids[0]
        if worker is not None and worker != proc.pid:
            with contextlib.suppress(OSError):
                os.kill(worker, signal.SIGTERM)
        with contextlib.suppress(OSError):
            proc.kill()
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.wait(timeout=10)
    for stream in (proc.stdin, proc.stdout):
        with contextlib.suppress(OSError, ValueError):
            if stream is not None:
                stream.close()
    shutil.rmtree(workdir, ignore_errors=True)
