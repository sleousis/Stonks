"""One-click unsubscribe from alert email (REQ-NOTIF-MAIL-3, RFC 8058).

Every alert email names an ``https`` address in ``List-Unsubscribe``. A mail
client posts to it and email goes off for the alert's category, with no
sign-in. The token in the address is sealed with the install's key ring
(``STONKS_SECRET_KEYS``, AES-GCM): it names one person and the categories,
cannot be changed or made up, and does nothing but turn email off. It does
not expire, since people unsubscribe from old mail too.

An install with no ``https`` public address or no secret key sends mail with
no such headers: RFC 8058 allows nothing but ``https``.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import datetime
from urllib.parse import quote

from stonks.accounts import AuditLog
from stonks.notify.events import CATEGORIES
from stonks.notify.prefs import Preference, PreferenceStore
from stonks.security import SecretBox, SecretBoxError
from stonks.store.state import SqliteState

PATH = "/api/notifications/unsubscribe"
TOKEN_MAX = 1024
_AAD = "notify.email.unsubscribe.v1"


def env_box() -> SecretBox | None:
    """The install's key ring, or ``None`` while it has no key."""
    try:
        return SecretBox.from_env()
    except SecretBoxError:
        return None


class UnsubscribeLinks:
    def __init__(self, box: SecretBox | None, base_url: str | None) -> None:
        self._box = box
        self._base = (base_url or "").rstrip("/")

    @classmethod
    def from_env(cls, base_url: str | None) -> UnsubscribeLinks:
        return cls(env_box(), base_url)

    def url(self, user_id: str, categories: Sequence[str]) -> str | None:
        """The address that turns email off for ``categories``, or ``None``
        when this install cannot offer one."""
        if self._box is None or not self._base.startswith("https://"):
            return None
        claims = json.dumps({"u": user_id, "c": sorted(set(categories))}, separators=(",", ":"))
        token = self._box.seal(claims.encode(), aad=_AAD).token
        return f"{self._base}{PATH}?token={quote(token, safe='')}"

    def read(self, token: str) -> tuple[str, tuple[str, ...]] | None:
        """Who a token is for and which categories, or ``None``."""
        if self._box is None or len(token) > TOKEN_MAX:
            return None
        try:
            claims = json.loads(self._box.open(token, aad=_AAD))
            return str(claims["u"]), tuple(str(c) for c in claims["c"])
        except (SecretBoxError, ValueError, KeyError, TypeError):
            return None


def unsubscribe_email(
    state: SqliteState, user_id: str, categories: Sequence[str], *, now: datetime
) -> bool:
    """Turn email off for ``categories``, for every strategy too, and drop
    what is still queued there. Every other channel stays as it is. False
    when there is nobody or nothing to turn off."""
    known = [c for c in dict.fromkeys(categories) if c in CATEGORIES]
    people = state.sql("SELECT 1 FROM users WHERE id = ? AND status = 'active'", [user_id])
    if not known or not people:
        return False
    marks = ", ".join("?" for _ in known)
    with state.transaction():
        state.execute(
            "DELETE FROM notification_prefs WHERE user_id = ? AND channel = 'email'"
            f" AND category IN ({marks})",
            [user_id, *known],
        )
        PreferenceStore(state).set(
            user_id,
            [Preference(c, "email", False) for c in known],  # type: ignore[arg-type]
            now=now,
        )
        state.execute(
            "UPDATE notification_deliveries SET status = 'skipped', updated_at = ?,"
            " last_error = 'unsubscribed' WHERE user_id = ? AND channel = 'email'"
            " AND status IN ('pending', 'deferred', 'failed') AND notification_id IN"
            f" (SELECT id FROM notification_outbox WHERE user_id = ? AND category IN ({marks}))",
            [now.isoformat(timespec="seconds"), user_id, user_id, *known],
        )
        AuditLog(state).record(
            f"user:{user_id}",
            "notify.email.unsubscribe",
            "user",
            user_id,
            details={"categories": known},
        )
    return True
