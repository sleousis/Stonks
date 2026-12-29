"""REQ-STRAT-CODE-11: the system call filter and the file rules of the sandbox
worker's kernel layer, checked without a Linux kernel: a small interpreter
runs the filter program for both processors it supports.

The interpreter and the list of calls follow Vibe-Trading's own test of the
file this layer is ported from (MIT, Copyright (c) 2026 Vibe-Trading
Contributors, see third_party/vibe-trading/).
"""

from __future__ import annotations

import struct

import pytest

from stonks.sandbox import kernel, seccomp

ALLOW, EPERM, ENOSYS = 0x7FFF0000, 0x00050001, 0x00050026
X86, ARM = 0xC000003E, 0xC00000B7

# Numbers from the Linux tables, written here apart from the filter's own.
DENIED = [
    ("socket", 41, 198),
    ("socketpair", 53, 199),
    ("io_uring_setup", 425, 425),
    ("io_uring_enter", 426, 426),
    ("io_uring_register", 427, 427),
    ("execve", 59, 221),
    ("execveat", 322, 281),
    ("fork", 57, None),
    ("vfork", 58, None),
    ("kill", 62, 129),
    ("tkill", 200, 130),
    ("tgkill", 234, 131),
    ("rt_sigqueueinfo", 129, 138),
    ("rt_tgsigqueueinfo", 297, 240),
    ("pidfd_send_signal", 424, 424),
    ("pidfd_open", 434, 434),
    ("pidfd_getfd", 438, 438),
    ("ptrace", 101, 117),
    ("process_vm_readv", 310, 270),
    ("process_vm_writev", 311, 271),
    ("unshare", 272, 97),
    ("setns", 308, 268),
    ("bpf", 321, 280),
    ("perf_event_open", 298, 241),
    ("userfaultfd", 323, 282),
    ("chmod", 90, None),
    ("fchmod", 91, 52),
    ("fchmodat", 268, 53),
    ("fchmodat2", 452, 452),
    ("chown", 92, None),
    ("fchown", 93, 55),
    ("lchown", 94, None),
    ("fchownat", 260, 54),
    ("utime", 132, None),
    ("utimes", 235, None),
    ("futimesat", 261, None),
    ("utimensat", 280, 88),
    ("setxattr", 188, 5),
    ("lsetxattr", 189, 6),
    ("fsetxattr", 190, 7),
    ("removexattr", 197, 14),
    ("lremovexattr", 198, 15),
    ("fremovexattr", 199, 16),
    ("setxattrat", 463, 463),
    ("removexattrat", 466, 466),
    ("file_setattr", 469, 469),
    ("shmget", 29, 194),
    ("shmctl", 31, 195),
    ("shmat", 30, 196),
    ("shmdt", 67, 197),
    ("semget", 64, 190),
    ("semctl", 66, 191),
    ("semtimedop", 220, 192),
    ("semop", 65, 193),
    ("msgget", 68, 186),
    ("msgctl", 71, 187),
    ("msgrcv", 70, 188),
    ("msgsnd", 69, 189),
    ("add_key", 248, 217),
    ("request_key", 249, 218),
    ("keyctl", 250, 219),
]
ARCHES = [("x86_64", X86), ("aarch64", ARM)]
# clone, ioctl, truncate, the open calls with the position of their flags.
ARGUMENT_CALLS = {
    "x86_64": (56, 16, 76, ((2, 1), (257, 2))),
    "aarch64": (220, 29, 45, ((56, 2),)),
}


def _run(program, arch: int, nr: int, *args: int) -> int:
    data = struct.pack("<IIQ6Q", nr, arch, 0, *args, *([0] * (6 - len(args))))
    accumulator = pc = 0
    while True:
        code, if_true, if_false, value = program[pc]
        pc += 1
        if code == 0x20:
            accumulator = struct.unpack_from("<I", data, value)[0]
        elif code == 0x54:
            accumulator &= value
        elif code == 0x06:
            return value
        else:
            hit = {
                0x15: accumulator == value,
                0x25: accumulator > value,
                0x45: bool(accumulator & value),
            }[code]
            pc += if_true if hit else if_false


@pytest.mark.parametrize(("name", "x86", "arm"), DENIED, ids=[d[0] for d in DENIED])
def test_the_filter_refuses_the_call(name: str, x86: int, arm: int | None):
    for (machine, arch), nr in zip(ARCHES, (x86, arm), strict=True):
        if nr is not None:
            assert _run(seccomp.program(machine, 6), arch, nr) == EPERM


@pytest.mark.parametrize(("machine", "arch"), ARCHES)
def test_the_filter_leaves_ordinary_calls_alone(machine: str, arch: int):
    """read, write, close, mmap, getpid, exit_group, prlimit64 and futex."""
    ordinary = {
        "x86_64": (0, 1, 3, 9, 39, 231, 302, 202),
        "aarch64": (63, 64, 57, 222, 172, 94, 261, 98),
    }
    for abi in (0, 3, 6):
        for nr in ordinary[machine]:
            assert _run(seccomp.program(machine, abi), arch, nr) == ALLOW


@pytest.mark.parametrize(("machine", "arch"), ARCHES)
def test_threads_may_start_but_processes_and_namespaces_may_not(machine: str, arch: int):
    clone = ARGUMENT_CALLS[machine][0]
    program = seccomp.program(machine, 6)
    thread = 0x3D0F00  # what the C library passes to start a thread
    assert _run(program, arch, clone, thread) == ALLOW
    assert _run(program, arch, clone, 0x01200011) == EPERM  # what it passes for fork
    for namespace in (0x20000, 0x02000000, 0x04000000, 0x08000000, 0x10000000, 0x40000000):
        assert _run(program, arch, clone, thread | namespace) == EPERM
    # clone3 hides its flags behind a pointer: "not there" sends the C
    # library back to clone.
    assert _run(program, arch, 435) == ENOSYS


@pytest.mark.parametrize(
    ("machine", "arch", "prlimit"), [("x86_64", X86, 302), ("aarch64", ARM, 261)]
)
def test_the_worker_may_set_its_own_limits_but_not_the_servers(
    machine: str, arch: int, prlimit: int
):
    """prlimit64 takes the process first, and 0 is the caller."""
    program = seccomp.program(machine, 6)
    assert _run(program, arch, prlimit, 0) == ALLOW
    assert _run(program, arch, prlimit, 4242) == EPERM


@pytest.mark.parametrize(("machine", "arch"), ARCHES)
def test_unknown_calls_and_other_calling_conventions_are_refused(machine: str, arch: int):
    program = seccomp.program(machine, 6)
    assert _run(program, arch, 437) == ENOSYS  # openat2 hides its flags too
    assert _run(program, arch, 470) == ENOSYS
    assert _run(program, 0x40000003, 102) == EPERM  # 32-bit x86
    assert _run(program, 0x40000028, 1) == EPERM  # 32-bit ARM
    if machine == "x86_64":
        assert _run(program, arch, 0x40000000 | 39) == EPERM  # x32


@pytest.mark.parametrize(("machine", "arch"), ARCHES)
def test_the_filter_refuses_the_device_calls_that_escape(machine: str, arch: int):
    ioctl = ARGUMENT_CALLS[machine][1]
    program = seccomp.program(machine, 6)
    for request in (0x5412, 0x541C, 0x40086602, 0x401C5820):
        assert _run(program, arch, ioctl, 0, request) == EPERM
    assert _run(program, arch, ioctl, 0, 0x5413) == ALLOW  # the terminal's size


@pytest.mark.parametrize(("machine", "arch"), ARCHES)
def test_emptying_a_file_is_refused_where_landlock_cannot_see_it(machine: str, arch: int):
    """Landlock covers truncation from its third version on."""
    _clone, _ioctl, truncate, opens = ARGUMENT_CALLS[machine]
    new = seccomp.program(machine, 3)
    assert _run(new, arch, truncate) == ALLOW
    for abi in (0, 1, 2):
        old = seccomp.program(machine, abi)
        assert _run(old, arch, truncate) == EPERM
        for nr, position in opens:
            before = (0,) * position
            for flags in (0o1000, 0o1003, 0o2001000):
                assert _run(old, arch, nr, *before, flags) == EPERM
                assert _run(new, arch, nr, *before, flags) == ALLOW
            for flags in (0, 1, 2, 0o1001, 0o1002, 0o2000000):
                assert _run(old, arch, nr, *before, flags) == ALLOW


def test_another_processor_gets_no_filter():
    with pytest.raises(ValueError, match="riscv64"):
        seccomp.program("riscv64", 6)


def test_the_file_rules_ask_only_for_what_the_kernel_knows():
    sizes = {}
    for abi in range(1, 8):
        ruleset, sizes[abi] = kernel.ruleset(abi)
        files = ruleset.handled_access_fs
        assert files & 0x1FFF == 0x1FFF  # every right of the first version
        assert bool(files & (1 << 13)) == (abi >= 2)  # moves between folders
        assert bool(files & (1 << 14)) == (abi >= 3)  # truncation
        assert bool(files & (1 << 15)) == (abi >= 5)  # device calls
        assert ruleset.handled_access_net == (3 if abi >= 4 else 0)
        assert ruleset.scoped == (3 if abi >= 6 else 0)
    assert sizes == {1: 8, 2: 8, 3: 8, 4: 16, 5: 16, 6: 24, 7: 24}


def test_the_temp_directory_may_not_hold_programs_devices_or_links():
    for forbidden in (0, 6, 9, 10, 11, 12, 15):  # execute, devices, sockets, pipes, links
        assert not kernel.WRITE & (1 << forbidden)


def test_there_is_no_kernel_layer_off_linux(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(kernel.sys, "platform", "win32")
    assert kernel.lock_down(read_roots=["/"], write_root="/tmp") == []
