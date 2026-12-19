"""GPU memory in use, for telling "another program holds the GPU" apart
from a model that is simply too big (CHAT-FAIL-22).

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

#: ``nvidia-smi`` answers within this, or the reading is skipped.
NVIDIA_SMI_TIMEOUT_SECONDS = 3.0
_MB = 1024 * 1024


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
