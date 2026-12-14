"""One plain sentence for a strategy that failed, and the raw error for admins
(REQ-STRAT-XC-2, REQ-STRAT-SEC-8).

A raw error from a strategy's code or fit can name server paths or other
internals, so a trader never reads it. :func:`strategy_failure` turns an
exception into a :class:`Failure`: ``text`` says what failed and, for a code
strategy, on which line, and ``detail`` keeps the raw error with secrets
removed. ``text`` goes to everyone. ``detail`` goes into an
``error_detail`` field that only admins get, never into a notification or
the assistant.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from stonks.app.errors import AppError, ValidationError
from stonks.ingest.redact import format_exception
from stonks.sandbox import SandboxCallError, SandboxCrashed, SandboxError, SandboxTimeout

#: A check message longer than this is cut: one sentence, not a report.
_MAX_RULE_CHARS = 300

ASK_ADMIN = "Ask an admin to look at the details."


@dataclass(frozen=True)
class Failure:
    """What everyone reads (``text``) and what admins read (``detail``)."""

    text: str
    detail: str

    def error(self) -> ValidationError:
        """The failure as a service error (HTTP 422, or a job's error)."""
        return ValidationError(self.text).with_detail(self.detail)


def strategy_failure(
    exc: BaseException, *, doing: str = "running the strategy", checked: bool = False
) -> Failure:
    """``exc`` in plain words. ``doing`` names the step in lower case, for
    example ``"scoring UP.US"``. ``checked`` says that a ``ValueError`` or
    ``TypeError`` here comes from a Stonks check of the strategy, whose
    message is written for people."""
    if isinstance(exc, AppError):
        return Failure(str(exc), exc.admin_detail or str(exc))
    if checked and isinstance(exc, ValueError | TypeError):
        return Failure(f"Failed while {doing}: {_one_line(str(exc))}", format_exception(exc))
    return Failure(_sentence(exc, doing), format_exception(exc))


def _sentence(exc: BaseException, doing: str) -> str:
    if isinstance(exc, SandboxTimeout):
        return f"Stopped while {doing}: the code ran too long."
    if isinstance(exc, SandboxCrashed):
        return f"Stopped while {doing}: the code may have used too much memory or CPU time."
    if isinstance(exc, SandboxCallError):
        if exc.rule:  # written by a Stonks check, for people
            return f"Failed while {doing}: {_one_line(exc.message)}"
        kind = exc.error_type if exc.error_type.isidentifier() else "Error"
        where = "in the code" if exc.line is None else f"on line {exc.line} of the code"
        hint = ", something the sandbox does not allow" if kind == "PermissionError" else ""
        return f"Failed while {doing}: {kind} {where}{hint}."
    return f"Failed while {doing} because of a problem on our side. {ASK_ADMIN}"


def _one_line(text: str) -> str:
    text = " ".join(text.split())
    cut = text if len(text) <= _MAX_RULE_CHARS else f"{text[:_MAX_RULE_CHARS].rstrip()}..."
    return cut if cut.endswith(".") else f"{cut}."


@contextmanager
def plain_code_errors(doing: str) -> Iterator[None]:
    """Errors of sandboxed code inside the block leave as a plain
    :class:`~stonks.app.errors.ValidationError` with the raw text kept for
    admins. Other exceptions pass through."""
    try:
        yield
    except SandboxError as exc:
        raise strategy_failure(exc, doing=doing).error() from None
