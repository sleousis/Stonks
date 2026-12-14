"""Which credential an audited action came through (REQ-API-AUTH-15).

``audit_log.actor`` names the person. This module adds the way in: a
browser session, one API token, the shared token, the assistant, a linked
Telegram chat or the shell. A leaked token's writes can then be told apart
from the same person's own.

- The API opens one :class:`AuditTrail` per request
  (:mod:`stonks.api.audit_trail`) and fills in the credential when it
  resolves the caller. The trail is one shared object, so a route that runs
  on a worker thread stamps its rows too.
- The shell sets one credential for the whole process
  (:func:`set_process_credential`), and :func:`acting_through` sets one for
  a block of code.
- Nothing set: the row has no credential (the scheduler, a background job).

The id of a session is the first characters of its stored hash, enough to
tell two sessions apart. No secret is ever part of a credential.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

#: Characters of a session's hash kept on an audit row.
SESSION_ID_CHARS = 12


@dataclass(frozen=True)
class Credential:
    #: ``session``, ``token``, ``legacy``, ``assistant``, ``telegram``,
    #: ``cli`` or ``scheduler`` (:data:`stonks.auth.principal.Via`).
    kind: str
    #: The token id, or the start of the session hash. ``None`` when the
    #: kind has no id.
    id: str | None = None

    @classmethod
    def of(cls, kind: str, credential_id: str | None) -> Credential:
        if kind == "session" and credential_id:
            credential_id = credential_id[:SESSION_ID_CHARS]
        return cls(kind, credential_id)


@dataclass
class AuditTrail:
    """What one request (or one block) knows about its audit rows."""

    credential: Credential | None = None
    #: Audit rows written since the credential was bound.
    rows: int = 0

    def bind(self, credential: Credential) -> None:
        """The caller is known now. Rows written while signing it in (a
        token's first use of the day) do not count as the request's own."""
        if self.credential != credential:
            self.credential = credential
            self.rows = 0


_TRAIL: ContextVar[AuditTrail | None] = ContextVar("stonks_audit_trail", default=None)
_process: Credential | None = None


@contextmanager
def audit_trail(trail: AuditTrail | None = None) -> Iterator[AuditTrail]:
    """Open a trail for the block. An inner one hides the outer one."""
    trail = trail if trail is not None else AuditTrail()
    token = _TRAIL.set(trail)
    try:
        yield trail
    finally:
        _TRAIL.reset(token)


@contextmanager
def acting_through(kind: str, credential_id: str | None = None) -> Iterator[None]:
    """Stamp every audit row of the block with this credential."""
    with audit_trail(AuditTrail(Credential.of(kind, credential_id))):
        yield


def set_process_credential(kind: str | None) -> None:
    """The credential of every row this process writes outside a trail (the
    shell). ``None`` clears it."""
    global _process
    _process = None if kind is None else Credential(kind)


def bind_credential(kind: str, credential_id: str | None) -> None:
    """Fill in the open trail's credential. No trail: nothing to do."""
    trail = _TRAIL.get()
    if trail is not None:
        trail.bind(Credential.of(kind, credential_id))


def current_credential() -> Credential | None:
    trail = _TRAIL.get()
    return trail.credential if trail is not None else _process


def note_audit_row() -> None:
    """An audit row was written: count it on the open trail."""
    trail = _TRAIL.get()
    if trail is not None:
        trail.rows += 1
