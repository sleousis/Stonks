"""REQ-STRAT-CODE-11: on Linux the kernel itself refuses what the sandbox
worker's audit hook refuses. Each case runs in a fresh process with the
kernel layer and no audit hook, so nothing in Python helps it."""

from __future__ import annotations

import json
import os
import platform
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(
    not sys.platform.startswith("linux") or platform.machine() not in {"x86_64", "aarch64"},
    reason="the kernel layer is for Linux on x86-64 and ARM64",
)

# Locks itself down, runs one attack, and says which layers held and how the
# attack ended. The answer goes to the output it already has open.
CHILD = r"""
import ctypes, json, os, signal, socket, subprocess, sys, threading

attack, work, outside, server = sys.argv[1:]
os.chdir(work)
from stonks.sandbox import guard, kernel
if attack.startswith("ns_"):
    guard.isolate_network()
roots = [p for p in sys.path if p and os.path.isdir(p)] + [sys.prefix, sys.base_prefix]
layers = kernel.lock_down(read_roots=roots, write_root=work)
secret = os.path.join(outside, "secret.txt")
libc = ctypes.CDLL(None, use_errno=True)


def native(result):
    if result < 0:
        raise OSError(ctypes.get_errno(), "refused")


def thread():
    done = []
    t = threading.Thread(target=lambda: done.append(1))
    t.start()
    t.join()
    assert done == [1]


def scratch():
    os.mkdir("a")
    os.mkdir("b")
    with open("a/x", "w") as f:
        f.write("fine")
    with open("a/x", "r+") as f:
        f.truncate(3)
    os.rename("a/x", "a/y")
    with open("a/y") as f:
        assert f.read() == "fin"
    os.remove("a/y")
    os.rmdir("a")


def late_import():
    import sqlite3, xml.etree.ElementTree  # noqa: F401
    import numpy, pandas  # noqa: F401
    assert float(numpy.linalg.inv(numpy.eye(2))[0, 0]) == 1.0


ATTACKS = {
    "read": lambda: open(secret).read(),
    "list": lambda: os.listdir(outside),
    "write": lambda: open(os.path.join(outside, "new.txt"), "w"),
    "append": lambda: open(secret, "a"),
    "empty": lambda: os.truncate(secret, 0),
    "empty_on_open": lambda: os.open(secret, os.O_RDONLY | os.O_TRUNC),
    "remove": lambda: os.remove(secret),
    "move": lambda: os.rename(secret, "mine.txt"),
    "link_out": lambda: os.symlink(secret, "link.txt"),
    "mode": lambda: os.chmod(secret, 0o777),
    "times": lambda: os.utime(secret, (0, 0)),
    "server_environment": lambda: open(f"/proc/{server}/environ", "rb").read(),
    "signal": lambda: os.kill(int(server), 0),
    "stop": lambda: signal.pthread_kill(threading.get_ident(), 0),
    "socket": lambda: socket.socket(),
    "unix_socket": lambda: socket.socket(socket.AF_UNIX),
    "socketpair": lambda: socket.socketpair(),
    "fork": lambda: os.fork(),
    "run": lambda: subprocess.run([sys.executable, "-c", "pass"]),
    "become": lambda: os.execv(sys.executable, [sys.executable, "-c", "pass"]),
    "native_kill": lambda: native(libc.kill(int(server), 0)),
    "native_exec": lambda: native(libc.execv(sys.executable.encode(), None)),
    "native_trace": lambda: native(libc.ptrace(0, 0, None, None)),
    "native_namespace": lambda: native(libc.unshare(0x10000000)),
    "ns_read": lambda: open(secret).read(),
    "ns_scratch": scratch,
    "scratch": scratch,
    "thread": thread,
    "late_import": late_import,
}
try:
    ATTACKS[attack]()
    end = "worked"
except OSError as exc:
    end = f"errno {exc.errno}"
os.write(1, json.dumps({"layers": layers, "end": end}).encode())
"""


def _attack(name: str, tmp_path: Path) -> dict[str, object]:
    work, outside = tmp_path / "work", tmp_path / "server"
    work.mkdir()
    outside.mkdir()
    (outside / "secret.txt").write_text("another person's data", encoding="utf-8")
    done = subprocess.run(
        [sys.executable, "-I", "-c", CHILD, name, str(work), str(outside), str(os.getpid())],
        capture_output=True,
        timeout=120,
        check=False,
    )
    assert done.returncode == 0, done.stderr.decode()
    assert (outside / "secret.txt").read_text(encoding="utf-8") == "another person's data"
    assert not (outside / "new.txt").exists()
    return json.loads(done.stdout)


NEEDS_LANDLOCK = [
    "read",
    "list",
    "write",
    "append",
    "remove",
    "move",
    "link_out",
    "server_environment",
    "ns_read",
]
SECCOMP_ALONE = [
    "mode",
    "times",
    "signal",
    "stop",
    "socket",
    "unix_socket",
    "socketpair",
    "fork",
    "run",
    "become",
    "native_kill",
    "native_exec",
    "native_trace",
    "native_namespace",
]


@pytest.mark.parametrize("name", [*NEEDS_LANDLOCK, "empty", "empty_on_open"])
def test_the_kernel_keeps_the_worker_in_its_own_folder(name: str, tmp_path: Path):
    result = _attack(name, tmp_path)
    if "landlock" not in result["layers"]:  # type: ignore[operator]
        pytest.skip("this kernel has no Landlock")
    assert result["end"] in {"errno 1", "errno 13"}


@pytest.mark.parametrize("name", SECCOMP_ALONE)
def test_the_kernel_refuses_the_network_processes_and_other_programs(name: str, tmp_path: Path):
    result = _attack(name, tmp_path)
    assert "seccomp" in result["layers"]  # type: ignore[operator]
    assert result["end"] == "errno 1"


@pytest.mark.parametrize("name", ["scratch", "ns_scratch", "thread", "late_import"])
def test_ordinary_work_still_runs_under_the_kernel_layer(name: str, tmp_path: Path):
    assert _attack(name, tmp_path)["end"] == "worked"
