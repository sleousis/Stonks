"""The terms, privacy notice and risk notice people accept at sign-up.

Plain Markdown in ``config/legal/<kind>.md`` (the working folder's copy wins,
like ``config/default.toml``). Their versions live in ``[accounts.signup]``:
raising one makes everyone accept that document again.
"""

from __future__ import annotations

from pathlib import Path

from stonks.app.errors import NotFoundError

KINDS = ("terms", "privacy", "risk")
_PROJECT_LEGAL = Path(__file__).resolve().parents[3] / "config" / "legal"


def legal_path(kind: str) -> Path:
    if kind not in KINDS:
        raise NotFoundError(f"no document {kind!r}")
    local = Path.cwd() / "config" / "legal" / f"{kind}.md"
    return local if local.is_file() else _PROJECT_LEGAL / f"{kind}.md"


def legal_text(kind: str) -> str:
    path = legal_path(kind)
    if not path.is_file():
        raise NotFoundError(f"the {kind} document is missing on this server")
    return path.read_text(encoding="utf-8")
