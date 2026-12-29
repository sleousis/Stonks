"""The system call filter of the sandbox worker's kernel layer
(REQ-STRAT-CODE-11): a classic BPF program for Linux on x86-64 and ARM64.

The filter refuses what a strategy never needs and what the file rules of
:mod:`stonks.sandbox.kernel` do not cover: sockets, starting or replacing a
process, signals and debugging calls to other processes, reading or changing
their limits, new namespaces, shared memory of the older kind, the key store,
and changes to a file's mode, owner, times or extended attributes. It is a
list of refusals, so a call the kernel gains later is answered with "no such
call" until someone looks at it.

Ported from ``agent/src/paper/sandbox/_seccomp.py`` of Vibe-Trading
(https://github.com/HKUDS/Vibe-Trading), MIT licence, Copyright (c) 2026
Vibe-Trading Contributors. third_party/vibe-trading/ holds the licence and
lists what changed.
"""

from __future__ import annotations

import ctypes

__all__ = ["Instruction", "install", "program"]

#: One BPF instruction: code, jump if true, jump if false, value.
Instruction = tuple[int, int, int, int]

# The numbers are from Linux v6.17: arch/x86/entry/syscalls/syscall_64.tbl and
# scripts/syscall.tbl (the arm64 table).
_MAX_SYSCALL = 469
_CLONE3, _OPENAT2 = 435, 437
_COMMON_DENIED = (
    *(425, 426, 427),  # io_uring, which makes calls the filter never sees
    *(424, 434, 438),  # signals to and handles on another process
    *(452, 463, 466, 469),  # fchmodat2, extended attributes, file flags
)
_X86_64_DENIED = (
    *(41, 53),  # socket, socketpair
    *(57, 58, 59, 322),  # fork, vfork, execve, execveat
    *(62, 129, 200, 234, 297),  # signals
    *(101, 310, 311),  # ptrace, reading and writing another process's memory
    *(272, 308),  # unshare, setns
    *(298, 321, 323),  # perf_event_open, bpf, userfaultfd
    *(29, 30, 31, 64, 65, 66, 67, 68, 69, 70, 71, 220),  # System V IPC
    *(248, 249, 250),  # the key store
    *(90, 91, 92, 93, 94, 132, 235, 260, 261, 268, 280),  # modes, owners, times
    *(188, 189, 190, 197, 198, 199),  # extended attributes
)
_AARCH64_DENIED = (
    *(198, 199),  # socket, socketpair
    *(221, 281),  # execve, execveat
    *(129, 130, 131, 138, 240),  # signals
    *(117, 270, 271),  # ptrace, reading and writing another process's memory
    *(97, 268),  # unshare, setns
    *(241, 280, 282),  # perf_event_open, bpf, userfaultfd
    *(186, 187, 188, 189, 190, 191, 192, 193, 194, 195, 196, 197),  # System V IPC
    *(217, 218, 219),  # the key store
    *(52, 53, 54, 55, 88),  # modes, owners, times
    *(5, 6, 7, 14, 15, 16),  # extended attributes
)

# BPF operations.
_LOAD, _EQUAL, _GREATER, _ANY_BIT, _AND, _RETURN = 0x20, 0x15, 0x25, 0x45, 0x54, 0x06
_ALLOW = 0x7FFF0000
_DENY = 0x00050000 | 1  # EPERM
_NO_SUCH_CALL = 0x00050000 | 38  # ENOSYS
# Where the kernel puts the call's number, its calling convention and the low
# half of its first three arguments (little-endian machines only).
_NR, _ARCH, _ARG0, _ARG1, _ARG2 = 0, 4, 16, 24, 32
_X32_BIT = 0x40000000
_O_ACCMODE, _O_TRUNC = 3, 0o1000
_CLONE_THREAD = 0x10000
_CLONE_NAMESPACES = 0x7E020000  # CLONE_NEWNS, NEWCGROUP, NEWUTS, NEWIPC, NEWUSER, NEWPID, NEWNET
# TIOCSTI, TIOCLINUX, FS_IOC_SETFLAGS and FS_IOC_FSSETXATTR.
_DENIED_IOCTLS = (0x5412, 0x541C, 0x40086602, 0x401C5820)


def program(machine: str, landlock_abi: int) -> list[Instruction]:
    """The filter for ``machine``. ``landlock_abi`` is the version of Landlock
    in force, 0 for none: before version 3 it does not cover truncation, so
    the filter refuses the ways to empty a file without write access."""
    if machine == "x86_64":
        arch, clone, ioctl, prlimit, truncate = 0xC000003E, 56, 16, 302, 76
        opens = ((2, _ARG1), (257, _ARG2))  # open, openat
        denied = _X86_64_DENIED
    elif machine == "aarch64":
        arch, clone, ioctl, prlimit, truncate = 0xC00000B7, 220, 29, 261, 45
        opens = ((56, _ARG2),)  # openat
        denied = _AARCH64_DENIED
    else:
        raise ValueError(f"no system call filter for {machine}")

    code: list[Instruction] = [
        (_LOAD, 0, 0, _ARCH),
        (_EQUAL, 1, 0, arch),
        (_RETURN, 0, 0, _DENY),
        (_LOAD, 0, 0, _NR),
    ]
    if machine == "x86_64":
        code += [(_ANY_BIT, 0, 1, _X32_BIT), (_RETURN, 0, 0, _DENY)]
    code += [(_GREATER, 0, 1, _MAX_SYSCALL), (_RETURN, 0, 0, _NO_SUCH_CALL)]
    # These two keep their flags behind a pointer, which a filter cannot read.
    # "No such call" sends the C library back to clone and openat.
    for call in (_CLONE3, _OPENAT2):
        code += [(_EQUAL, 0, 1, call), (_RETURN, 0, 0, _NO_SUCH_CALL)]
    for call in (*denied, *_COMMON_DENIED):
        code += [(_EQUAL, 0, 1, call), (_RETURN, 0, 0, _DENY)]

    # A check of an argument always returns, so the call's number is still
    # loaded when the next call is compared.
    code += _when(
        clone,
        [
            (_LOAD, 0, 0, _ARG0),
            (_ANY_BIT, 0, 1, _CLONE_NAMESPACES),
            (_RETURN, 0, 0, _DENY),
            (_ANY_BIT, 1, 0, _CLONE_THREAD),
            (_RETURN, 0, 0, _DENY),
        ],
    )
    requests: list[Instruction] = [(_LOAD, 0, 0, _ARG1)]
    for request in _DENIED_IOCTLS:
        requests += [(_EQUAL, 0, 1, request), (_RETURN, 0, 0, _DENY)]
    code += _when(ioctl, requests)
    # The first argument is the process, and 0 is the caller itself.
    code += _when(prlimit, [(_LOAD, 0, 0, _ARG0), (_EQUAL, 1, 0, 0), (_RETURN, 0, 0, _DENY)])
    if landlock_abi < 3:
        code += [(_EQUAL, 0, 1, truncate), (_RETURN, 0, 0, _DENY)]
        for call, flags in opens:
            code += _when(
                call,
                [
                    (_LOAD, 0, 0, flags),
                    (_AND, 0, 0, _O_ACCMODE | _O_TRUNC),
                    (_EQUAL, 0, 1, _O_TRUNC),
                    (_RETURN, 0, 0, _DENY),
                    (_EQUAL, 0, 1, _O_ACCMODE | _O_TRUNC),
                    (_RETURN, 0, 0, _DENY),
                ],
            )
    code.append((_RETURN, 0, 0, _ALLOW))
    return code


def _when(call: int, checks: list[Instruction]) -> list[Instruction]:
    """Run ``checks`` for ``call`` only, and allow it when none refuses."""
    body = [*checks, (_RETURN, 0, 0, _ALLOW)]
    return [(_EQUAL, 0, len(body), call), *body]


class _BpfInstruction(ctypes.Structure):
    _fields_ = [
        ("code", ctypes.c_uint16),
        ("jump_true", ctypes.c_uint8),
        ("jump_false", ctypes.c_uint8),
        ("value", ctypes.c_uint32),
    ]


class _BpfProgram(ctypes.Structure):
    _fields_ = [
        ("length", ctypes.c_ushort),
        ("instructions", ctypes.POINTER(_BpfInstruction)),
    ]


def install(libc: ctypes.CDLL, machine: str, landlock_abi: int) -> bool:
    """Put the filter on the calling thread and on every thread it starts,
    for good. The caller has set "no new privileges" before."""
    try:
        code = program(machine, landlock_abi)
    except ValueError:
        return False
    instructions = (_BpfInstruction * len(code))(*(_BpfInstruction(*entry) for entry in code))
    filter_ = _BpfProgram(len(code), instructions)
    set_seccomp, mode_filter = 22, 2
    return libc.prctl(set_seccomp, mode_filter, ctypes.byref(filter_), None, None) == 0
