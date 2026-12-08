"""Run a child program with no console window (owner rule: no visible
windows). Every child process of the monitor goes through :func:`run_hidden`;
a test fails on any other ``subprocess`` use in this package."""

from __future__ import annotations

import subprocess
import sys

__all__ = ["CREATE_NO_WINDOW", "hidden_flags", "run_hidden"]

#: ``subprocess.CREATE_NO_WINDOW`` exists only on Windows.
CREATE_NO_WINDOW = 0x08000000


def hidden_flags(platform: str = sys.platform) -> int:
    return CREATE_NO_WINDOW if platform == "win32" else 0


def run_hidden(args: list[str], timeout: float) -> subprocess.CompletedProcess[str]:
    """Run ``args`` with no window, no stdin, captured text output and a
    timeout. Raises ``subprocess.TimeoutExpired`` or ``OSError``."""
    return subprocess.run(
        args,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
        creationflags=hidden_flags(),
    )
