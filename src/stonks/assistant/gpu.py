"""GPU memory readings from ``nvidia-smi``.

Memory in use tells "another program holds the GPU" apart from a model that
is simply too big (CHAT-FAIL-22). Free memory says, before a load, whether
the model fits on the GPU once the current one is unloaded (CHAT-MODEL-16).

The host PC also runs games. When a load runs out of memory while another
program holds GPU memory, the chat says "The GPU is busy with another
program" with a retry time, and the slot does not load another model into
the same full GPU.

No third-party library: ``nvidia-smi`` reports the memory used on each GPU.
It runs with no window, bounded in time. A machine without it, or any
failure, gives None, and the slot then keeps its out of memory answer.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Callable
from typing import Literal

from stonks.platform_monitor.hidden import run_hidden

#: ``nvidia-smi`` answers within this, or the reading is skipped.
NVIDIA_SMI_TIMEOUT_SECONDS = 3.0
_MB = 1024 * 1024

type Runner = Callable[[list[str], float], subprocess.CompletedProcess[str]]


def gpu_used_mb() -> int | None:
    """MiB of GPU memory in use on the first GPU, or None when unknown."""
    exe = shutil.which("nvidia-smi")
    if exe is None:
        return None
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    try:
        done = subprocess.run(
            [exe, "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=NVIDIA_SMI_TIMEOUT_SECONDS,
            check=False,
            creationflags=flags,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode != 0:
        return None
    return parse_used_mb(done.stdout)


def parse_used_mb(text: str) -> int | None:
    """The first GPU's figure from ``nvidia-smi --query-gpu=memory.used``."""
    for line in text.splitlines():
        value = line.strip()
        if value:
            try:
                return int(float(value))
            except ValueError:
                return None
    return None


def others_mb(used_mb: int | None, model_vram_bytes: int) -> int | None:
    """GPU memory held by programs other than the model server: all memory
    in use minus what the server's loaded models hold. None when unknown."""
    if used_mb is None:
        return None
    return max(0, used_mb - model_vram_bytes // _MB)


def gpu_free_bytes(
    *, exe: str | Literal["auto"] | None = "auto", run: Runner = run_hidden
) -> int | None:
    """Bytes of GPU memory free now on every NVIDIA card together, or None
    when there is no card, no driver or the reading failed (CHAT-MODEL-16)."""
    program = shutil.which("nvidia-smi") if exe == "auto" else exe
    if not program:
        return None
    try:
        done = run(
            [program, "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
            NVIDIA_SMI_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode != 0:
        return None
    return parse_free_bytes(done.stdout)


def parse_free_bytes(output: str) -> int | None:
    """The sum of ``nvidia-smi`` free memory lines (MiB), in bytes, or None
    when no line is a number."""
    total = 0.0
    found = False
    for line in output.splitlines():
        try:
            total += float(line.strip())
        except ValueError:
            continue
        found = True
    return int(total * _MB) if found else None
