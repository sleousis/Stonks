"""The kernel layer of a sandbox worker (REQ-STRAT-CODE-11, Linux only, runs
in the worker only).

The audit hook of :mod:`stonks.sandbox.guard` lives inside Python, so native
code can go around it. This layer cannot be gone around from the process: the
kernel enforces it, and nothing in the process can lift it.

- **Landlock** gives the worker a list of folders. It reads the Python
  install, the code on its path and the system libraries, and writes only its
  own temp directory. It may start no program, reach no TCP port and, on a
  recent kernel, signal no process outside the sandbox.
- **seccomp** (:mod:`stonks.sandbox.seccomp`) refuses the system calls a
  strategy never needs.

A kernel without one of them still gets the other, and the worker reports the
layers that took effect. Landlock has no list of refusals, so a data directory
inside a readable folder rests on the audit hook alone.

Ported from ``agent/src/paper/sandbox/_linux.py`` of Vibe-Trading
(https://github.com/HKUDS/Vibe-Trading), MIT licence, Copyright (c) 2026
Vibe-Trading Contributors. third_party/vibe-trading/ holds the licence and
lists what changed.
"""

from __future__ import annotations

import ctypes
import os
import platform
import stat
import struct
import sys
from collections.abc import Iterable

from stonks.sandbox import seccomp

__all__ = ["LAYERS", "READ", "WRITE", "lock_down", "ruleset"]

#: The names :func:`lock_down` reports, in the order they are applied.
LAYERS = ("landlock", "seccomp")

_CREATE_RULESET, _ADD_RULE, _RESTRICT_SELF = 444, 445, 446  # on every architecture
_SET_NO_NEW_PRIVS = 38

# Landlock's rights over files.
_WRITE_FILE, _READ_FILE, _READ_DIR = 1 << 1, 1 << 2, 1 << 3
_REMOVE_DIR, _REMOVE_FILE, _MAKE_DIR, _MAKE_REG = 1 << 4, 1 << 5, 1 << 7, 1 << 8
_REFER, _TRUNCATE, _IOCTL_DEV = 1 << 13, 1 << 14, 1 << 15
_FIRST_VERSION = (1 << 13) - 1
_FILE_RIGHTS = _WRITE_FILE | _READ_FILE | _TRUNCATE
_TCP = 0b11  # bind and connect
_SCOPES = 0b11  # abstract sockets and signals

READ = _READ_FILE | _READ_DIR
#: What the worker may do in its temp directory. No programs, devices,
#: sockets, pipes or links.
WRITE = READ | _WRITE_FILE | _TRUNCATE | _REMOVE_DIR | _REMOVE_FILE | _MAKE_DIR | _MAKE_REG | _REFER

#: What the C library and native wheels read while they load.
_SYSTEM_READ = (
    "/lib",
    "/lib64",
    "/usr/lib",
    "/usr/lib64",
    "/usr/share/zoneinfo",
    "/etc/ld.so.cache",
    "/etc/localtime",
    "/proc/cpuinfo",
    "/sys/devices/system/cpu",
    "/dev/urandom",
)


class _Ruleset(ctypes.Structure):
    _fields_ = [
        ("handled_access_fs", ctypes.c_uint64),
        ("handled_access_net", ctypes.c_uint64),
        ("scoped", ctypes.c_uint64),
    ]


def ruleset(abi: int) -> tuple[_Ruleset, int]:
    """What Landlock version ``abi`` can refuse, and the size of the struct it
    knows. A right that is asked for and granted nowhere is refused."""
    files, size = _FIRST_VERSION, 8
    if abi >= 2:
        files |= _REFER
    if abi >= 3:
        files |= _TRUNCATE
    if abi >= 4:
        size = 16
    if abi >= 5:
        files |= _IOCTL_DEV
    if abi >= 6:
        size = 24
    return _Ruleset(files, _TCP if abi >= 4 else 0, _SCOPES if abi >= 6 else 0), size


def lock_down(*, read_roots: Iterable[str], write_root: str) -> list[str]:
    """Apply both layers to the calling thread and every thread it starts, so
    call it before a library starts one. Returns the layers that took effect
    (:data:`LAYERS`), an empty list off Linux."""
    if not sys.platform.startswith("linux"):
        return []
    libc = ctypes.CDLL(None, use_errno=True)
    libc.syscall.restype = ctypes.c_long
    one = ctypes.c_ulong(1)
    if libc.prctl(_SET_NO_NEW_PRIVS, one, None, None, None) != 0:
        return []
    applied: list[str] = []
    abi = _restrict_files(libc, [*read_roots, *_SYSTEM_READ], write_root)
    if abi:
        applied.append("landlock")
    # The filter reads the low half of an argument, which is where a 64-bit
    # little-endian machine keeps it.
    native = sys.byteorder == "little" and ctypes.sizeof(ctypes.c_void_p) == 8
    if native and seccomp.install(libc, platform.machine(), abi):
        applied.append("seccomp")
    return applied


def _restrict_files(libc: ctypes.CDLL, read: Iterable[str], write: str) -> int:
    """Apply Landlock. Returns its version, or 0 when it is not in force."""
    abi = int(libc.syscall(_CREATE_RULESET, None, None, 1))
    if abi < 1:
        return 0
    rules, size = ruleset(abi)
    handle = int(libc.syscall(_CREATE_RULESET, ctypes.byref(rules), ctypes.c_size_t(size), 0))
    if handle < 0:
        return 0
    try:
        grants = [*((path, READ) for path in read), (write, WRITE), ("/dev/null", _FILE_RIGHTS)]
        handled = int(rules.handled_access_fs)
        if not all(_grant(libc, handle, path, rights & handled) for path, rights in grants):
            return 0
        return abi if libc.syscall(_RESTRICT_SELF, handle, 0) == 0 else 0
    finally:
        os.close(handle)


def _grant(libc: ctypes.CDLL, handle: int, path: str, rights: int) -> bool:
    """Allow ``rights`` at ``path`` and below. A path that is not there needs
    no rule."""
    if sys.platform != "linux":  # pragma: no cover - narrows for type checkers
        return False
    try:
        fd = os.open(path, os.O_PATH | os.O_CLOEXEC)
    except FileNotFoundError:
        return True
    except OSError:
        return False
    try:
        if not stat.S_ISDIR(os.fstat(fd).st_mode):
            rights &= _FILE_RIGHTS
        rule = struct.pack("=Qi", rights, fd)  # the rights, then the folder's descriptor
        return libc.syscall(_ADD_RULE, handle, 1, rule, 0) == 0
    finally:
        os.close(fd)
