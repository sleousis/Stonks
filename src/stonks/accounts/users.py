"""``users`` repository. Passwords, second factors and sessions arrive with
step S2 (``auth/``); this layer keeps identity, role and status. Permission
checks (who may create or disable users) live in S2's policy, not here."""

from __future__ import annotations

import json
import unicodedata
import uuid
from collections.abc import Mapping
from typing import Any

from stonks.accounts.audit import AuditLog, iso_now
from stonks.accounts.models import (
    NUMBER_LOCALE,
    NUMBER_LOCALE_MAX,
    NotFound,
    Role,
    UiLanguage,
    User,
    UserKind,
    UserStatus,
    stored_role,
)
from stonks.core.clock import SYSTEM_CLOCK
from stonks.core.zones import DEFAULT_ZONE, known_zone
from stonks.store.state import SqliteState


def normalize_email(email: str) -> str:
    """The one spelling of an email we store and look up: trimmed,
    lowercased and in Unicode NFC, so an accent typed as one character or
    as a letter plus a mark is the same address (REQ-QUAL-I18N-8). (The
    column is also ``COLLATE NOCASE``, so rows written before this rule
    still match.)"""
    return unicodedata.normalize("NFC", email.strip()).lower()


def valid_number_locale(locale: str) -> bool:
    """A BCP 47 tag of the shape figures and dates are formatted with."""
    return len(locale) <= NUMBER_LOCALE_MAX and NUMBER_LOCALE.fullmatch(locale) is not None


class UserRepository:
    def __init__(self, state: SqliteState) -> None:
        self._state = state
        self._audit = AuditLog(state)

    def get(self, user_id: str) -> User:
        rows = self._state.sql("SELECT * FROM users WHERE id = ?", [user_id])
        if not rows:
            raise NotFound(f"user {user_id!r} not found")
        return User.from_row(rows[0])

    def get_by_email(self, email: str) -> User:
        rows = self._state.sql("SELECT * FROM users WHERE email = ?", [normalize_email(email)])
        if not rows:
            raise NotFound("user not found")
        return User.from_row(rows[0])

    def list_all(self) -> list[User]:
        """Every user (admin services only)."""
        return [User.from_row(r) for r in self._state.sql("SELECT * FROM users ORDER BY id")]

    def create(
        self,
        *,
        display_name: str,
        role: Role,
        actor: str,
        email: str | None = None,
        kind: UserKind = "human",
        timezone: str | None = None,
    ) -> User:
        """``timezone`` None: not known yet, the console sets it from the
        browser at the person's first sign-in."""
        user_id = f"usr_{uuid.uuid4().hex[:12]}"
        now = iso_now()
        base_role, is_deputy = stored_role(role)
        with self._state.transaction():
            self._state.execute(
                "INSERT INTO users (id, kind, email, display_name, role, is_deputy, timezone,"
                " created_at, timezone_set_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    user_id,
                    kind,
                    normalize_email(email) if email else None,
                    display_name,
                    base_role,
                    is_deputy,
                    timezone or DEFAULT_ZONE,
                    now,
                    now if timezone else None,
                ],
            )
            self._audit.record(
                actor,
                "user.create",
                "user",
                user_id,
                details={"role": Role(role).value},
            )
        return self.get(user_id)

    def set_status(self, user_id: str, status: UserStatus, *, actor: str) -> User:
        """Disabling a user pauses their auto subscriptions (reason
        ``user_disabled``); S2 also revokes their sessions and tokens."""
        from stonks.notify.outbox import cancel_queued

        before = self.get(user_id)
        with self._state.transaction():
            self._state.execute("UPDATE users SET status = ? WHERE id = ?", [status, user_id])
            if status == "disabled":
                self.pause_trading_follows(user_id, "user_disabled", actor=actor)
            if status != before.status:
                # Nothing queued before the change goes out: not while the
                # account is off, and no backlog once it is back
                # (REQ-NOTIF-ROLE-6).
                cancel_queued(
                    self._state, user_id, reason="recipient disabled", now=SYSTEM_CLOCK.now()
                )
            self._audit.record(
                actor,
                "user.status",
                "user",
                user_id,
                details={"from": before.status, "to": status},
            )
        return self.get(user_id)

    def set_language(self, user_id: str, language: UiLanguage | None, *, actor: str) -> User:
        """Keep the console language on the account (REQ-QUAL-I18N-9); None
        goes back to following the browser."""
        if language not in (None, "en", "el"):
            raise ValueError(f"unknown console language {language!r}")
        self.get(user_id)
        with self._state.transaction():
            self._state.execute("UPDATE users SET language = ? WHERE id = ?", [language, user_id])
            self._audit.record(
                actor, "user.language", "user", user_id, details={"language": language}
            )
        return self.get(user_id)

    def set_number_locale(self, user_id: str, locale: str | None, *, actor: str) -> User:
        """Keep the region format for figures and dates on the account
        (REQ-QUAL-I18N-4), a BCP 47 tag such as ``de-DE``; None goes back to
        following the browser."""
        if locale is not None and not valid_number_locale(locale):
            raise ValueError(f"not a locale tag: {locale[:40]!r}")
        self.get(user_id)
        with self._state.transaction():
            self._state.execute(
                "UPDATE users SET number_locale = ? WHERE id = ?", [locale, user_id]
            )
            self._audit.record(
                actor, "user.number_locale", "user", user_id, details={"number_locale": locale}
            )
        return self.get(user_id)

    def set_timezone(
        self, user_id: str, timezone: str, *, actor: str, only_if_unset: bool = False
    ) -> User:
        """Keep the person's IANA time zone (REQ-ACCT-ID-9). Quiet hours,
        daily summaries and the times in messages follow it at once.
        ``only_if_unset`` fills in an account that has none and leaves any
        other alone, so a browser never overrides a choice."""
        if known_zone(timezone) is None:
            raise ValueError(f"unknown time zone {timezone[:64]!r}")
        with self._state.transaction():
            unset = " AND timezone_set_at IS NULL" if only_if_unset else ""
            cur = self._state.execute(
                f"UPDATE users SET timezone = ?, timezone_set_at = ? WHERE id = ?{unset}",
                [timezone, iso_now(), user_id],
            )
            if cur.rowcount:
                # Where someone is, is personal data: it goes with the account
                # (REQ-ACCT-ID-12), so the row that stays never names the zone.
                self._audit.record(actor, "user.timezone", "user", user_id)
        return self.get(user_id)

    def pause_trading_follows(self, user_id: str, reason: str, *, actor: str) -> int:
        """Pause every ``approve`` and ``auto`` follow of the user that is
        not paused yet (``paused_reason = reason``), with an audit row when
        any paused. Paper and alerts-only follows go on. Returns how many
        paused. Call it inside the caller's transaction."""
        cur = self._state.execute(
            "UPDATE subscriptions SET paused_reason = ?, updated_at = ?"
            " WHERE user_id = ? AND mode IN ('approve', 'auto') AND paused_reason IS NULL",
            [reason, iso_now(), user_id],
        )
        count = int(cur.rowcount or 0)
        if count:
            self._audit.record(
                actor,
                "subscriptions.paused",
                "user",
                user_id,
                details={"reason": reason, "count": count},
            )
        return count

    def risk_policy(self, user_id: str) -> dict[str, Any]:
        """The user's own risk limits: a partial ``RiskPolicy`` that
        tightens every portfolio they own (``{}``: none)."""
        rows = self._state.sql("SELECT risk_policy_json FROM users WHERE id = ?", [user_id])
        if not rows:
            raise NotFound(f"user {user_id!r} not found")
        return json.loads(rows[0]["risk_policy_json"] or "{}")

    def set_risk_policy(
        self,
        user_id: str,
        overrides: Mapping[str, Any] | None,
        *,
        actor: str,
        reason: str | None = None,
    ) -> dict[str, Any]:
        """Replace the user's risk limits (validated; tighten only, merged by
        :func:`stonks.accounts.book.tighter_of` in the tick). The audit row
        keeps the old and new limits and the reason (REQ-PORT-RULE-21)."""
        from stonks.accounts.book import partial_risk_policy

        before = self.risk_policy(user_id)
        policy = partial_risk_policy(overrides)
        with self._state.transaction():
            self._state.execute(
                "UPDATE users SET risk_policy_json = ? WHERE id = ?",
                [json.dumps(policy, sort_keys=True), user_id],
            )
            self._audit.record(
                actor,
                "user.risk_policy",
                "user",
                user_id,
                details={"from": before, "to": policy, "reason": reason},
            )
        return policy
