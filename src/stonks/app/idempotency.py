"""Idempotency keys for POST requests (REQ-API-WRITE-2).

A POST that carries an ``Idempotency-Key`` header is run once per user and
key. Its first answer is kept for ``[api] idempotency_hours`` (24); a
repeat with the same body gets that answer back, the same key with another
body is refused, and a repeat while the first is still running is told to
wait. The console sends a key on every POST (the server requires one on
console requests); scripts may leave it out.

An answer that shows a one-time secret (a new API token, recovery codes, a
private link) is never written here. Only its status is, so a repeat still
does not run again. A request may hold a secret too, so its fingerprint is
written as a salted slow hash (:func:`_seal`).

The API's middleware (:mod:`stonks.api.idempotency`) is the only caller.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal

from stonks.store.state import SqliteState

#: Longest key accepted (Stripe allows 255).
MAX_KEY_LENGTH = 255

#: A request still marked running after this long was cut off (a crash or
#: a restart): its key is free again.
_ABANDONED = timedelta(minutes=10)

#: Answers worth replaying: a success, or a refusal that will not change
#: (validation, not found, conflict). Auth failures, throttles and server
#: errors are not kept, so a retry runs again.
_KEPT = frozenset(range(200, 300)) | {400, 404, 409, 410, 413, 422}


def fingerprint(method: str, path: str, body: bytes) -> str:
    """What makes two requests the same. In memory only: the store writes
    :func:`_seal` of it."""
    digest = hashlib.sha256()
    digest.update(method.upper().encode())
    digest.update(b"\0")
    digest.update(path.encode())
    digest.update(b"\0")
    digest.update(body)
    return digest.hexdigest()


def _seal(fp: str, salt: bytes) -> str:
    """``fp`` as it is stored, ``<salt>:<hash>``. Slow on purpose (about
    10 ms), because a request body can hold a password."""
    digest = hashlib.scrypt(fp.encode(), salt=salt, n=2**12, r=8, p=1, dklen=32)
    return f"{salt.hex()}:{digest.hex()}"


def _matches(stored: str, fp: str) -> bool:
    """Whether ``stored`` is the seal of ``fp``. A row from before migration
    135 has no fingerprint any more: its key alone names the request."""
    if not stored:
        return True
    salt, _, _ = stored.partition(":")
    return hmac.compare_digest(stored, _seal(fp, bytes.fromhex(salt)))


#: Stands in for the content type of an answer that was not kept
#: (migration 135 writes it too).
_SHOWN_ONCE = "shown-once"


def keeps(status: int) -> bool:
    return status in _KEPT


@dataclass(frozen=True)
class Stored:
    status: int
    content_type: str | None
    body: bytes

    @property
    def shown_once(self) -> bool:
        """The request ran, and its answer held a secret that is not kept."""
        return self.content_type == _SHOWN_ONCE


Claim = Literal["new", "running", "mismatch"]


def _iso(ts: datetime) -> str:
    return ts.astimezone(UTC).isoformat(timespec="seconds")


class IdempotencyStore:
    def __init__(
        self,
        state_path: Callable[[], Path],
        *,
        hours: Callable[[], int],
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._path = state_path
        self._hours = hours
        self._clock = clock

    def _cutoff(self) -> str:
        return _iso(self._clock() - timedelta(hours=self._hours()))

    def claim(self, user_id: str, key: str, fp: str) -> Claim | Stored:
        """Reserve ``key`` for this request (``"new"``), or say why not: the
        kept answer of an earlier request, ``"running"`` while it runs, or
        ``"mismatch"`` when the key was used for another request."""
        sealed = _seal(fp, os.urandom(16))  # before the write lock: it is slow
        with SqliteState(self._path()) as state, state.transaction():
            state.execute(
                "DELETE FROM idempotency_keys WHERE user_id = ? AND key = ?"
                " AND (created_at < ? OR (status IS NULL AND created_at < ?))",
                [user_id, key, self._cutoff(), _iso(self._clock() - _ABANDONED)],
            )
            try:
                state.execute(
                    "INSERT INTO idempotency_keys (user_id, key, fingerprint, created_at)"
                    " VALUES (?, ?, ?, ?)",
                    [user_id, key, sealed, _iso(self._clock())],
                )
                return "new"
            except sqlite3.IntegrityError:
                pass
            row = state.sql(
                "SELECT fingerprint, status, content_type, body FROM idempotency_keys"
                " WHERE user_id = ? AND key = ?",
                [user_id, key],
            )[0]
        if not _matches(row["fingerprint"], fp):
            return "mismatch"
        if row["status"] is None:
            return "running"
        return Stored(int(row["status"]), row["content_type"], bytes(row["body"] or b""))

    def outcome(self, user_id: str, key: str) -> Stored | Literal["running"] | None:
        """What became of the POST that carried ``key`` (REQ-UX-RESIL-9): its
        kept answer, ``"running"`` while it runs, or None when this user sent
        no such request that is still kept (never arrived, or it failed with
        an answer that is not kept, which changed nothing). Read only."""
        with SqliteState(self._path()) as state:
            rows = state.sql(
                "SELECT status, content_type, body, created_at FROM idempotency_keys"
                " WHERE user_id = ? AND key = ? AND created_at >= ?",
                [user_id, key, self._cutoff()],
            )
        if not rows:
            return None
        row = rows[0]
        if row["status"] is None:
            if row["created_at"] < _iso(self._clock() - _ABANDONED):
                return None
            return "running"
        return Stored(int(row["status"]), row["content_type"], bytes(row["body"] or b""))

    def finish(
        self,
        user_id: str,
        key: str,
        status: int,
        content_type: str | None,
        body: bytes,
        *,
        shown_once: bool = False,
    ) -> None:
        """Keep the answer, or free the key when it is not worth replaying.
        ``shown_once``: the answer holds a secret, so keep only its status."""
        if shown_once:
            content_type, body = _SHOWN_ONCE, b""
        with SqliteState(self._path()) as state:
            if keeps(status):
                state.execute(
                    "UPDATE idempotency_keys SET status = ?, content_type = ?, body = ?"
                    " WHERE user_id = ? AND key = ?",
                    [status, content_type, body, user_id, key],
                )
            else:
                state.execute(
                    "DELETE FROM idempotency_keys WHERE user_id = ? AND key = ?", [user_id, key]
                )

    def release(self, user_id: str, key: str) -> None:
        with SqliteState(self._path()) as state:
            state.execute(
                "DELETE FROM idempotency_keys WHERE user_id = ? AND key = ? AND status IS NULL",
                [user_id, key],
            )


def prune(state: SqliteState, *, now: datetime, hours: int) -> int:
    """Delete kept answers older than ``hours`` (the housekeeping job)."""
    cur = state.execute(
        "DELETE FROM idempotency_keys WHERE created_at < ?", [_iso(now - timedelta(hours=hours))]
    )
    return cur.rowcount
