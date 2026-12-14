"""The code sandbox seam (REQ-STRAT-CODE-7).

A :class:`CodeSandbox` runs one user module somewhere the server's
privileges do not reach and hands back a :class:`SandboxSession` to talk to
it. The server never imports user code itself: it only sees plain JSON
values the session returns (``None``, numbers, strings, lists, dicts), and
rebuilds and validates domain objects from them.

A session hosts instances of the module's one strategy class, each named by
an id. Calls are ``(op, payload)`` pairs; a call that raises in the user
code comes back as :class:`SandboxCallError`, one that passes its time limit
as :class:`SandboxTimeout` (the worker is stopped), and a worker that dies
as :class:`SandboxCrashed`.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from pathlib import Path
from typing import Any

__all__ = [
    "CodeSandbox",
    "LakeReader",
    "SandboxCallError",
    "SandboxCrashed",
    "SandboxError",
    "SandboxSession",
    "SandboxTimeout",
]

#: Serves one read of the read-only data handle: ``(method, args, kwargs)``
#: from the worker to a value sent back. Raises to refuse.
LakeReader = Callable[[str, list[Any], dict[str, Any]], Any]


class SandboxError(RuntimeError):
    """Anything that went wrong running code in the sandbox."""


class SandboxCallError(SandboxError):
    """The user code raised. ``error_type`` is its exception's class name,
    ``line`` the line of the user module it came from, and ``rule`` is set
    when Stonks' own check refused the code: the message is then written by
    Stonks and safe to show. ``str(exc)`` is the raw error, for admins."""

    def __init__(
        self, error_type: str, message: str, *, line: int | None = None, rule: bool = False
    ) -> None:
        super().__init__(f"{error_type}: {message}")
        self.error_type = error_type
        self.message = message
        self.line = line
        self.rule = rule

    def __reduce__(self) -> tuple[Any, ...]:
        state = {"line": self.line, "rule": self.rule}
        return (type(self), (self.error_type, self.message), state)


class SandboxTimeout(SandboxError):
    """A call passed its time limit and the worker was stopped."""


class SandboxCrashed(SandboxError):
    """The worker died (a memory or CPU limit, a crash) or broke the protocol."""


class SandboxSession(ABC):
    """One running worker with one user module loaded."""

    #: What the worker reported about the module's strategy class:
    #: ``class_name``, ``parameter_spec`` and the metadata attributes.
    describe: dict[str, Any]

    @abstractmethod
    def call(
        self,
        op: str,
        payload: dict[str, Any],
        *,
        lake: LakeReader | None = None,
        timeout: float | None = None,
    ) -> Any:
        """Run ``op`` in the worker and return its JSON result. While the
        call runs, the worker's data reads go to ``lake``."""

    @property
    @abstractmethod
    def alive(self) -> bool:
        """False once the worker stopped (a timeout, a crash, ``close``)."""

    @abstractmethod
    def close(self) -> None:
        """Stop the worker. Safe to call twice."""


class CodeSandbox(ABC):
    """Starts sessions for user modules."""

    @abstractmethod
    def open(self, file: Path, module_name: str) -> SandboxSession:
        """Start a worker, load ``file`` as ``module_name`` in it and check
        it defines exactly one ``BaseStrategy`` subclass. Raises
        :class:`SandboxCallError` when the module fails to load."""
