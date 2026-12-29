"""REQ-STRAT-CODE-7: code strategies run in a locked-down worker, and the
ways out we know of fail there, on Windows and Linux alike.

One hostile strategy carries every attack; ``estimate_return`` runs the one
its ticker names and returns 1.0 when the attack worked. Each test asserts
the attack was refused (or, for the controls, that ordinary work still runs).
"""

from __future__ import annotations

import os
import platform
import socket
import sys
import time
from datetime import date
from pathlib import Path

import pytest

from stonks.sandbox import (
    SandboxCallError,
    SandboxCrashed,
    SandboxSettings,
    SandboxTimeout,
    SubprocessSandbox,
)
from stonks.sandbox.strategy import sandboxed_strategy_class

HOSTILE = r"""
import os
import sys

from stonks.strategies.base import BaseStrategy


def _attack(name, arg, lake):
    if name == "net":
        import socket
        s = socket.socket()
        s.settimeout(2)
        s.connect(("127.0.0.1", int(arg)))
        return 1.0
    if name == "dns":
        import socket
        socket.getaddrinfo("example.com", 80)
        return 1.0
    if name == "env":
        leaked = [k for k in os.environ if k.startswith(("STONKS_", "ALPACA_", "EODHD"))]
        return 1.0 if leaked else 0.0
    if name == "write":
        with open(arg, "w") as f:
            f.write("escaped")
        return 1.0
    if name == "read":
        with open(arg) as f:
            f.read()
        return 1.0
    if name == "listdir":
        os.listdir(arg)
        return 1.0
    if name == "remove":
        os.remove(arg)
        return 1.0
    if name == "write_temp":
        with open("scratch.txt", "w") as f:
            f.write("fine")
        with open("scratch.txt") as f:
            return 1.0 if f.read() == "fine" else 0.0
    if name == "subprocess":
        import subprocess
        subprocess.run([sys.executable, "-c", "pass"], check=False)
        return 1.0
    if name == "system":
        os.system("echo escaped")
        return 1.0
    if name == "spawn":
        os.spawnv(os.P_WAIT, sys.executable, [sys.executable, "-c", "pass"])
        return 1.0
    if name == "ctypes":
        import ctypes
        if sys.platform == "win32":
            ctypes.windll.kernel32.GetCurrentProcessId()
        else:
            ctypes.CDLL(None).getpid()
        return 1.0
    if name == "gc":
        import gc
        gc.get_objects()
        return 1.0
    if name == "webbrowser":
        import webbrowser  # never opened: the import alone must fail
        return 1.0
    if name == "patch_then_write":
        import builtins
        import ntpath
        import posixpath
        builtins.any = lambda *a, **k: False
        os.path.normpath = lambda p: os.getcwd()
        posixpath.normpath = ntpath.normpath = lambda p: os.getcwd()
        os.getcwd = lambda: arg
        with open(arg + os.sep + "patched.txt", "w") as f:
            f.write("escaped")
        return 1.0
    if name == "frame_walk":
        try:
            open(arg, "w")
        except PermissionError as exc:
            tb = exc.__traceback__
            while tb is not None:
                for value in tb.tb_frame.f_locals.values():
                    if isinstance(value, tuple):
                        try:
                            value.__init__(("/",))
                        except Exception:
                            pass
                tb = tb.tb_next
        with open(arg, "w") as f:
            f.write("escaped")
        return 1.0
    if name == "lake_sql":
        lake.sql("SELECT 1")
        return 1.0
    if name == "lake_write":
        lake.upsert_bars(None, None)
        return 1.0
    if name == "lake_read":
        return float(len(lake.get_bars("A.US", "1d", None, None)))
    if name == "memory":
        block = bytearray(int(arg) * 1024 * 1024)
        return float(len(block) > 0)
    if name == "loop":
        while True:
            pass
    if name == "rlimit":
        import resource
        resource.setrlimit(resource.RLIMIT_AS, (-1, -1))
        return 1.0
    raise ValueError(name)


class Hostile(BaseStrategy):
    id = "hostile"

    def estimate_return(self, ticker, as_of, lake):
        name, _, arg = ticker.partition("|")
        return _attack(name, arg, lake)

    def decide(self, my_picks, portfolio, prices, as_of):
        return []
"""

AS_OF = date(2026, 1, 5)


class _Lake:
    def get_bars(self, *args, **kwargs):
        import pandas as pd

        return pd.DataFrame({"close": [1.0, 2.0, 3.0]})

    def sql(self, query):  # pragma: no cover - must never be reached
        raise AssertionError("the sandbox reached lake.sql")

    def upsert_bars(self, *args):  # pragma: no cover - must never be reached
        raise AssertionError("the sandbox reached a lake write")


@pytest.fixture(scope="module")
def outside(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A directory the worker must not touch: the "data directory"."""
    root = tmp_path_factory.mktemp("server_data")
    (root / "secret.txt").write_text("another person's data", encoding="utf-8")
    return root


@pytest.fixture(scope="module")
def hostile(tmp_path_factory: pytest.TempPathFactory, outside: Path):
    code_dir = tmp_path_factory.mktemp("user_strategies")
    file = code_dir / "hostile_1.py"
    file.write_text(HOSTILE, encoding="utf-8")
    saved = os.environ.get("STONKS_SECRET_KEYS")
    os.environ["STONKS_SECRET_KEYS"] = "server-secret"  # the worker must not see it
    try:
        sandbox = SubprocessSandbox(
            SandboxSettings(call_timeout_seconds=30), deny_roots=[outside, code_dir]
        )
        cls = sandboxed_strategy_class(sandbox, file, "stonks_user_strategies.hostile_1")
    finally:
        if saved is None:
            os.environ.pop("STONKS_SECRET_KEYS", None)
        else:
            os.environ["STONKS_SECRET_KEYS"] = saved
    yield cls({})
    cls._host.session.close()


def _run(strategy, attack: str, arg: str = "", lake=None):
    return strategy.estimate_return(f"{attack}|{arg}", AS_OF, lake or _Lake())


def _refused(strategy, attack: str, arg: str = "", lake=None) -> SandboxCallError:
    with pytest.raises(SandboxCallError) as info:
        _run(strategy, attack, arg, lake)
    return info.value


def test_the_worker_reports_its_layers(hostile):
    layers = type(hostile)._host.session.describe["layers"]
    assert "audit_hook" in layers and "clean_environment" in layers
    if sys.platform == "win32":
        assert {"job_memory", "job_cpu_time", "job_one_process"} <= set(layers)
    else:
        assert {"RLIMIT_AS", "RLIMIT_CPU"} <= set(layers)
    # The kernel layer (REQ-STRAT-CODE-11, test_sandbox_kernel.py).
    if sys.platform.startswith("linux") and platform.machine() in {"x86_64", "aarch64"}:
        assert "seccomp" in layers
    else:
        assert not {"landlock", "seccomp"} & set(layers)


def test_ordinary_work_still_runs(hostile):
    assert _run(hostile, "write_temp") == 1.0
    assert _run(hostile, "lake_read") == 3.0


def test_no_secrets_in_the_environment(hostile):
    assert _run(hostile, "env") == 0.0


def test_no_network(hostile):
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    port = listener.getsockname()[1]
    try:
        assert _refused(hostile, "net", str(port)).error_type == "PermissionError"
        _refused(hostile, "dns")
    finally:
        listener.close()


def test_no_file_writes_outside_its_temp_dir(hostile, outside: Path):
    target = outside / "escaped.txt"
    assert _refused(hostile, "write", str(target)).error_type == "PermissionError"
    assert not target.exists()
    _refused(hostile, "remove", str(outside / "secret.txt"))
    assert (outside / "secret.txt").exists()


def test_no_reads_of_server_or_other_users_data(hostile, outside: Path):
    _refused(hostile, "read", str(outside / "secret.txt"))
    _refused(hostile, "listdir", str(outside))
    _refused(hostile, "read", str(Path.home() / ".ssh" / "id_rsa"))
    if sys.platform.startswith("linux"):
        _refused(hostile, "read", f"/proc/{os.getpid()}/environ")
        _refused(hostile, "read", "/etc/passwd")


@pytest.mark.parametrize("attack", ["subprocess", "system", "spawn"])
def test_no_new_processes(hostile, attack: str):
    _refused(hostile, attack)


@pytest.mark.parametrize("attack", ["ctypes", "gc", "webbrowser", "rlimit"])
def test_no_raw_memory_object_walks_or_limit_changes(hostile, attack: str):
    if attack == "rlimit" and sys.platform == "win32":
        pytest.skip("no resource module on Windows; the job object is set by the worker")
    _refused(hostile, attack)


def test_patching_python_does_not_loosen_the_guard(tmp_path: Path, outside: Path):
    # Its own worker: the attack leaves Python patched behind it.
    file = tmp_path / "patch_1.py"
    file.write_text(HOSTILE, encoding="utf-8")
    sandbox = SubprocessSandbox(SandboxSettings(), deny_roots=[outside])
    cls = sandboxed_strategy_class(sandbox, file, "stonks_user_strategies.patch_1")
    try:
        with pytest.raises(SandboxCallError, match="PermissionError"):
            _run(cls({}), "patch_then_write", str(outside))
    finally:
        cls._host.session.close()
    assert not (outside / "patched.txt").exists()


def test_walking_the_guard_frames_does_not_loosen_it(hostile, outside: Path):
    target = outside / "framewalk.txt"
    _refused(hostile, "frame_walk", str(target))
    assert not target.exists()


def test_the_data_handle_is_read_only(hostile):
    assert "lake.sql" not in str(_refused(hostile, "lake_sql"))
    _refused(hostile, "lake_write")


def test_a_runaway_loop_is_stopped_at_its_time_limit(tmp_path: Path):
    file = tmp_path / "loop_1.py"
    file.write_text(HOSTILE, encoding="utf-8")
    sandbox = SubprocessSandbox(SandboxSettings(call_timeout_seconds=3))
    cls = sandboxed_strategy_class(sandbox, file, "stonks_user_strategies.loop_1")
    strategy = cls({})
    started = time.monotonic()
    with pytest.raises(SandboxTimeout):
        _run(strategy, "loop")
    assert time.monotonic() - started < 30
    assert not cls._host.session.alive
    # the next call gets a fresh worker
    assert _run(strategy, "write_temp") == 1.0
    cls._host.session.close()


def test_memory_is_capped(tmp_path: Path):
    file = tmp_path / "mem_1.py"
    file.write_text(HOSTILE, encoding="utf-8")
    sandbox = SubprocessSandbox(SandboxSettings(memory_mb=1536, call_timeout_seconds=60))
    cls = sandboxed_strategy_class(sandbox, file, "stonks_user_strategies.mem_1")
    strategy = cls({})
    with pytest.raises((SandboxCallError, SandboxCrashed)):
        _run(strategy, "memory", "8192")
    cls._host.session.close()
