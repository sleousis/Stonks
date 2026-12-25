"""The code sandbox: user strategy code runs here, never in the server
(REQ-STRAT-CODE-7, docs/security.md#code-strategies).

:class:`~stonks.sandbox.base.CodeSandbox` is the seam; ``SANDBOXES`` maps
the ``[sandbox] kind`` setting to an implementation.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from stonks.sandbox.base import (
    CodeSandbox,
    SandboxCallError,
    SandboxCrashed,
    SandboxError,
    SandboxSession,
    SandboxTimeout,
)
from stonks.sandbox.boundary import code_strategies_blocked, code_strategies_on
from stonks.sandbox.process import SubprocessSandbox
from stonks.sandbox.settings import SandboxSettings

__all__ = [
    "SANDBOXES",
    "CodeSandbox",
    "SandboxCallError",
    "SandboxCrashed",
    "SandboxError",
    "SandboxSession",
    "SandboxSettings",
    "SandboxTimeout",
    "SubprocessSandbox",
    "code_strategies_blocked",
    "code_strategies_on",
    "make_sandbox",
]

SANDBOXES: dict[str, type[SubprocessSandbox]] = {"subprocess": SubprocessSandbox}


def make_sandbox(settings: SandboxSettings, *, deny_roots: Sequence[Path] = ()) -> CodeSandbox:
    """The sandbox ``settings.kind`` names."""
    return SANDBOXES[settings.kind](settings, deny_roots=deny_roots)
