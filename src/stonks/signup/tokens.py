"""Single-use account links (REQ-ACCT-SIGNUP-10).

A link carries 32 random bytes (URL-safe base64). Only their SHA-256 is
stored, with the purpose, an expiry, ``used_at`` and ``revoked_at``. Issuing
a token revokes the user's older live tokens of the same purpose, so only
the newest link works. The console puts the token in the URL fragment and
spends it with a POST, so a mail scanner that opens the link spends nothing.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal

from stonks.store.state import SqliteState

Purpose = Literal["verify_email", "reset_password", "mfa_recovery", "alert_email", "invite"]
Clock = Callable[[], datetime]

#: Longest token the API accepts (43 characters for 32 bytes).
TOKEN_MAX = 128


def _iso(ts: datetime) -> str:
    return ts.astimezone(UTC).isoformat(timespec="seconds")


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class LinkError(Exception):
    """Base of the two link answers. ``code`` is the API's machine code."""

    code = "link_invalid"


class LinkUsed(LinkError):
    code = "link_used"


class LinkInvalid(LinkError):
    """Expired, unknown, revoked by a newer link, or another purpose."""

    code = "link_invalid"


@dataclass(frozen=True)
class SpentToken:
    user_id: str
    purpose: Purpose


class AccountTokens:
    def __init__(self, state: SqliteState, *, clock: Clock | None = None) -> None:
        self._state = state
        self._clock = clock or (lambda: datetime.now(UTC))

    def issue(self, user_id: str, purpose: Purpose, ttl: timedelta) -> str:
        """A new raw token (send it, never store it). Call inside the
        caller's transaction."""
        now = self._clock()
        token = secrets.token_urlsafe(32)
        self._state.execute(
            "UPDATE account_tokens SET revoked_at = ? WHERE user_id = ? AND purpose = ?"
            " AND used_at IS NULL AND revoked_at IS NULL",
            [_iso(now), user_id, purpose],
        )
        self._state.execute(
            "INSERT INTO account_tokens (user_id, purpose, token_hash, created_at, expires_at)"
            " VALUES (?, ?, ?, ?, ?)",
            [user_id, purpose, token_hash(token), _iso(now), _iso(now + ttl)],
        )
        return token

    def issued_since(self, user_id: str, purpose: Purpose, since: datetime) -> int:
        """How many links of this purpose the person asked for after
        ``since``, spent and revoked ones too."""
        rows = self._state.sql(
            "SELECT COUNT(*) AS n FROM account_tokens WHERE user_id = ? AND purpose = ?"
            " AND created_at > ?",
            [user_id, purpose, _iso(since)],
        )
        return int(rows[0]["n"])

    def spend(self, token: str, purpose: Purpose) -> SpentToken:
        """Mark the token used and return whose it was, atomically: of two
        parallel spends only one wins. :class:`LinkUsed` when it was used
        before, :class:`LinkInvalid` for everything else."""
        if not token or len(token) > TOKEN_MAX:
            raise LinkInvalid()
        digest = token_hash(token)
        rows = self._state.sql("SELECT * FROM account_tokens WHERE token_hash = ?", [digest])
        if not rows or not hmac.compare_digest(rows[0]["token_hash"], digest):
            raise LinkInvalid()
        row = rows[0]
        if row["purpose"] != purpose:
            raise LinkInvalid()
        if row["used_at"] is not None:
            raise LinkUsed()
        now = self._clock()
        if row["revoked_at"] is not None or now >= datetime.fromisoformat(row["expires_at"]):
            raise LinkInvalid()
        claimed = self._state.execute(
            "UPDATE account_tokens SET used_at = ? WHERE id = ? AND used_at IS NULL"
            " AND revoked_at IS NULL",
            [_iso(now), row["id"]],
        )
        if claimed.rowcount != 1:
            raise LinkUsed()
        return SpentToken(user_id=row["user_id"], purpose=row["purpose"])

    def revoke_all(self, user_id: str, purpose: Purpose | None = None) -> None:
        now = _iso(self._clock())
        if purpose is None:
            self._state.execute(
                "UPDATE account_tokens SET revoked_at = ? WHERE user_id = ?"
                " AND used_at IS NULL AND revoked_at IS NULL",
                [now, user_id],
            )
        else:
            self._state.execute(
                "UPDATE account_tokens SET revoked_at = ? WHERE user_id = ? AND purpose = ?"
                " AND used_at IS NULL AND revoked_at IS NULL",
                [now, user_id, purpose],
            )
