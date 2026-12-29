"""Lock-down of a sandbox worker process (runs in the worker only).

Layers, applied by :mod:`stonks.sandbox.worker` before any user code runs:

1. **The environment.** The parent starts the worker with a scrubbed
   environment (no ``STONKS_*`` or broker keys), ``-I`` (no user site, no
   current directory on ``sys.path``) and its own temp directory as the
   working directory, ``TEMP`` and ``HOME``.
2. **OS limits** (:func:`apply_os_limits`). On Windows the worker puts itself
   in a job object: a committed-memory cap, a CPU time cap and an active
   process limit of one, so it cannot start any other process. On Linux and
   macOS it sets ``RLIMIT_AS``, ``RLIMIT_CPU``, ``RLIMIT_FSIZE``, ``RLIMIT_CORE``
   and, for a non-root user, ``RLIMIT_NPROC = 0`` (no new processes). On
   Linux it also tries a fresh network namespace (no interfaces at all)
   when unprivileged user namespaces are allowed.
3. **The kernel layer** (:mod:`stonks.sandbox.kernel`, Linux only): Landlock
   file rules and a seccomp system call filter, applied before the libraries
   load.
4. **An audit hook** (:func:`install_audit_guard`, PEP 578). It refuses
   sockets, every way of starting a process, ``ctypes``, the registry, the
   Win32 API module, ``gc`` object walks, raising the OS limits, reads
   outside the Python install, the code on ``sys.path`` and the worker's
   temp directory (and inside the data directories even there), and every
   write outside the temp directory. The hook keeps its state in closure
   cells over immutable values and calls only C functions captured when it
   is installed, so user code cannot patch what it checks against.

An audit hook alone is not a security boundary (the CPython docs say so);
the OS limits, the kernel layer and the separate process with no secrets are
what make the whole a sandbox. docs/security.md#code-strategies lists what is left.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Iterable
from typing import Any

__all__ = ["DENIED_IMPORTS", "apply_os_limits", "install_audit_guard", "isolate_network"]

#: Modules user code may not import (they reach the network, other
#: processes or raw memory). Ones already imported by numpy or pandas are
#: still covered by the audit events their calls raise.
DENIED_IMPORTS: frozenset[str] = frozenset(
    {
        "_ctypes",
        "_posixsubprocess",
        "_socket",
        "_ssl",
        "_winapi",
        "aiohttp",
        "asyncio",
        "ctypes",
        "ftplib",
        "http.client",
        "httpx",
        "imaplib",
        "mmap",
        "msvcrt",
        "multiprocessing",
        "nntplib",
        "poplib",
        "pty",
        "requests",
        "smtplib",
        "socket",
        "socketserver",
        "ssl",
        "subprocess",
        "telnetlib",
        "urllib.request",
        "urllib3",
        "webbrowser",
        "winreg",
        "xmlrpc.client",
    }
)

_DENIED_EVENT_PREFIXES: tuple[str, ...] = (
    "socket.",
    "subprocess.",
    "os.system",
    "os.exec",
    "os.spawn",
    "os.posix_spawn",
    "os.fork",
    "os.forkpty",
    "os.startfile",
    "os.kill",
    "os.killpg",
    "os.add_dll_directory",
    "os.putenv",
    "os.unsetenv",
    "os.setuid",
    "os.setgid",
    "os.symlink",
    "os.link",
    "ctypes.",
    "winreg.",
    "_winapi.",
    "msvcrt.",
    "resource.setrlimit",
    "resource.prlimit",
    "webbrowser.",
    "urllib.Request",
    "http.client.",
    "ftplib.",
    "smtplib.",
    "poplib.",
    "imaplib.",
    "nntplib.",
    "telnetlib.",
    "sqlite3.connect",
    "pty.",
    "gc.get_objects",
    "gc.get_referrers",
    "gc.get_referents",
    "sys.remote_exec",
    "signal.pthread_kill",
    "_posixsubprocess.",
    "os.unshare",
    "os.setns",
    "os.chroot",
)

#: Events whose first argument (and second, for the two-path ones) is a
#: path that gets changed: allowed only under the writable root.
_WRITE_EVENTS: frozenset[str] = frozenset(
    {
        "os.remove",
        "os.rmdir",
        "os.mkdir",
        "os.chmod",
        "os.chown",
        "os.chflags",
        "os.lchflags",
        "os.truncate",
        "os.utime",
        "os.setxattr",
        "os.removexattr",
        "shutil.rmtree",
        "shutil.chown",
    }
)
_TWO_PATH_WRITE_EVENTS: frozenset[str] = frozenset({"os.rename", "os.replace"})
_READ_EVENTS: frozenset[str] = frozenset(
    {"os.listdir", "os.scandir", "os.listxattr", "os.getxattr", "glob.glob", "os.chdir"}
)


def install_audit_guard(
    *,
    read_roots: Iterable[str],
    write_root: str,
    deny_roots: Iterable[str] = (),
) -> None:
    """Install the worker's audit hook. ``read_roots`` may be read,
    ``write_root`` read and written; anything under ``deny_roots`` is
    refused even inside a read root."""
    windows = sys.platform == "win32"
    sep = "\\" if windows else "/"
    # Captured C callables and immutable values only (see the module doc).
    normpath = getattr(os, "_path_normpath", None) or os.path.normpath
    getcwd = os.getcwd
    fspath = os.fspath
    is_str = str.__instancecheck__
    is_bytes = bytes.__instancecheck__
    is_int = int.__instancecheck__
    decode = bytes.decode
    lower = str.lower
    startswith = str.startswith
    endswith = str.endswith
    denied = PermissionError
    any_, len_, bool_ = any, len, bool
    flags_write = (
        os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_TRUNC | getattr(os, "O_EXCL", 0)
    )

    def norm(path: Any) -> str | None:
        if path is None:
            path = getcwd()
        if is_int(path):
            return None
        try:
            path = fspath(path)
        except TypeError:
            return ""
        if is_bytes(path):
            path = decode(path, "utf-8", "surrogateescape")
        if not is_str(path) or "\x00" in path:
            return ""
        absolute = (
            (len_(path) >= 3 and path[1] == ":" and path[2] in "\\/") or startswith(path, "\\\\")
            if windows
            else startswith(path, "/")
        )
        if not absolute:
            path = getcwd() + sep + path
        path = normpath(path)
        return lower(path) if windows else path

    def prepare(roots: Iterable[str]) -> tuple[str, ...]:
        out = []
        for root in roots:
            n = norm(root)
            if n:
                out.append(n if endswith(n, sep) else n + sep)
        return tuple(out)

    writable = prepare([write_root])
    readable = prepare([*read_roots, write_root])
    forbidden = prepare(deny_roots)
    denied_imports = DENIED_IMPORTS
    denied_prefixes = _DENIED_EVENT_PREFIXES
    write_events = _WRITE_EVENTS
    two_path_events = _TWO_PATH_WRITE_EVENTS
    read_events = _READ_EVENTS

    def under(path: str, roots: tuple[str, ...]) -> bool:
        probe = path + sep
        # A loop, not any(): user code can rebind builtins.any.
        for root in roots:  # noqa: SIM110
            if startswith(probe, root):
                return True
        return False

    def check(path: Any, *, write: bool, event: str) -> None:
        n = norm(path)
        if n is None:  # an already-open file descriptor
            return
        ok = n != "" and not under(n, forbidden) and under(n, writable if write else readable)
        if not ok:
            what = "write" if write else "read"
            raise denied(f"sandbox: may not {what} {path!r} ({event})")

    def hook(event: str, args: tuple[Any, ...]) -> None:
        if event == "open":
            path, mode, flags = args[0], args[1], args[2]
            if is_str(mode):
                write = "w" in mode or "a" in mode or "x" in mode or "+" in mode
            else:
                write = bool_(flags & flags_write) if is_int(flags) else True
            check(path, write=write, event=event)
            return
        if event == "import":
            name = args[0]
            if is_str(name) and (
                name in denied_imports or any_(startswith(name, d + ".") for d in denied_imports)
            ):
                raise denied(f"sandbox: may not import {name}")
            return
        for prefix in denied_prefixes:
            if startswith(event, prefix):
                raise denied(f"sandbox: {event} is not allowed")
        if event in write_events:
            check(args[0], write=True, event=event)
        elif event in two_path_events:
            check(args[0], write=True, event=event)
            check(args[1], write=True, event=event)
        elif event in read_events and args:
            check(args[0], write=False, event=event)

    sys.addaudithook(hook)


def isolate_network() -> bool:
    """Move the worker into fresh user and network namespaces (Linux only,
    before any thread starts). True when it worked; the audit hook blocks
    sockets either way."""
    unshare = getattr(os, "unshare", None)
    flags = getattr(os, "CLONE_NEWUSER", 0) | getattr(os, "CLONE_NEWNET", 0)
    if unshare is None or not flags or not sys.platform.startswith("linux"):
        return False
    try:
        unshare(flags)
    except OSError:
        return False
    return True


def apply_os_limits(*, memory_mb: int, cpu_seconds: int, max_file_mb: int) -> list[str]:
    """Cap the worker's memory, CPU time, file size and child processes.
    Returns the names of the limits that took effect."""
    if sys.platform == "win32":
        return _windows_job(memory_mb=memory_mb, cpu_seconds=cpu_seconds)
    return _posix_limits(memory_mb=memory_mb, cpu_seconds=cpu_seconds, max_file_mb=max_file_mb)


def _posix_limits(*, memory_mb: int, cpu_seconds: int, max_file_mb: int) -> list[str]:
    import resource

    applied: list[str] = []
    wanted = {
        "RLIMIT_AS": memory_mb * 1024 * 1024,
        "RLIMIT_CPU": cpu_seconds,
        "RLIMIT_FSIZE": max_file_mb * 1024 * 1024,
        "RLIMIT_CORE": 0,
    }
    if hasattr(os, "geteuid") and os.geteuid() != 0:
        wanted["RLIMIT_NPROC"] = 0
    for name, value in wanted.items():
        which = getattr(resource, name, None)
        if which is None:
            continue
        try:
            _soft, hard = resource.getrlimit(which)
            cap = value if hard == resource.RLIM_INFINITY else min(value, hard)
            resource.setrlimit(which, (cap, cap))
        except (OSError, ValueError):
            continue
        applied.append(name)
    return applied


def _windows_job(*, memory_mb: int, cpu_seconds: int) -> list[str]:
    import ctypes
    from ctypes import wintypes

    if sys.platform != "win32":  # pragma: no cover - narrows for type checkers
        return []

    class _BasicLimits(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class _IoCounters(ctypes.Structure):
        _fields_ = [
            (name, ctypes.c_ulonglong)
            for name in (
                "ReadOperationCount",
                "WriteOperationCount",
                "OtherOperationCount",
                "ReadTransferCount",
                "WriteTransferCount",
                "OtherTransferCount",
            )
        ]

    class _ExtendedLimits(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", _BasicLimits),
            ("IoInfo", _IoCounters),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    limit_process_time = 0x00000002
    limit_active_process = 0x00000008
    limit_process_memory = 0x00000100
    limit_die_on_unhandled_exception = 0x00000400
    job_object_extended_limit_information = 9

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel32.SetInformationJobObject.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]

    job = kernel32.CreateJobObjectW(None, None)
    if not job:
        raise OSError(ctypes.get_last_error(), "CreateJobObjectW failed")
    info = _ExtendedLimits()
    basic = info.BasicLimitInformation
    basic.LimitFlags = (
        limit_process_time
        | limit_active_process
        | limit_process_memory
        | limit_die_on_unhandled_exception
    )
    basic.PerProcessUserTimeLimit = cpu_seconds * 10_000_000  # 100 ns units
    basic.ActiveProcessLimit = 1
    info.ProcessMemoryLimit = memory_mb * 1024 * 1024
    if not kernel32.SetInformationJobObject(
        job, job_object_extended_limit_information, ctypes.byref(info), ctypes.sizeof(info)
    ):
        raise OSError(ctypes.get_last_error(), "SetInformationJobObject failed")
    if not kernel32.AssignProcessToJobObject(job, kernel32.GetCurrentProcess()):
        raise OSError(ctypes.get_last_error(), "AssignProcessToJobObject failed")
    # The handle stays open for the worker's life (the job ends with it).
    return ["job_memory", "job_cpu_time", "job_one_process"]
