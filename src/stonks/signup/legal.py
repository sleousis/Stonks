"""The terms, privacy notice and risk notice people accept at sign-up.

Plain Markdown in ``config/legal/<kind>.md`` (the working folder's copy wins,
like ``config/default.toml``). Their versions live in ``[accounts.signup]``:
raising one makes everyone accept that document again.

``{contact}`` in a text becomes a sentence with the address an admin set in
``accounts.signup.contact_email`` (REQ-QUAL-PRIV-1), so no address is ever
written in the repository.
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


def contact_sentence(email: str | None) -> str:
    if email:
        return f"Write to them at {email}."
    return "They have not set a contact address here yet, so ask them in person."


def legal_text(kind: str, *, contact_email: str | None = None) -> str:
    path = legal_path(kind)
    if not path.is_file():
        raise NotFoundError(f"the {kind} document is missing on this server")
    text = path.read_text(encoding="utf-8")
    return text.replace("{contact}", contact_sentence(contact_email))
