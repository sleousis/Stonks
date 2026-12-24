"""``QuotaService``: per-person limits (REQ-ACCT-SIGNUP-27).

Open sign-up lets anyone spend vendor credits and CPU, so each person has a
daily or standing limit per kind, from ``[accounts.quotas]`` with per-user
overrides (``users.quota_overrides_json``) an admin sets. Admins, service
accounts and work without an owner are exempt.

Counted from the tables that already hold the work where one exists (lab
jobs from ``jobs``, alerts from their own tables, exports from
``account_exports``); the rest (vendor credits, assistant messages) from
``usage_counters``. Over the limit is 429 ``quota_exceeded`` with
``Retry-After`` at the next UTC midnight for daily kinds.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, ClassVar

from stonks.accounts.audit import AuditLog
from stonks.app.errors import AppError, NotFoundError, ValidationError
from stonks.lab.governance import LAB_JOB_KINDS
from stonks.quotas.settings import DAILY_KINDS, QUOTA_KINDS, QuotaSettings
from stonks.signup.limits import next_utc_midnight
from stonks.store.state import SqliteState

StateFactory = Callable[[], AbstractContextManager[SqliteState]]
Clock = Callable[[], datetime]


#: Plain names for the quota message (copy deck D23).
LABELS: dict[str, str] = {
    "lab_jobs_per_day": "lab runs",
    "lab_jobs_running": "lab runs at once",
    "vendor_credits_per_day": "data credits",
    "price_alerts_active": "price alerts",
    "screen_alerts_active": "screen alerts",
    "assistant_messages_per_day": "assistant messages",
    "data_exports_per_day": "data exports",
    "portfolios_active": "portfolios",
    "subscriptions_active": "strategy follows",
}


class QuotaExceeded(AppError):
    title = "Too Many Requests"
    code = "quota_exceeded"
    http_status: ClassVar[int] = 429

    def __init__(self, kind: str, used: int, limit: int, resets_at: datetime | None) -> None:
        label = LABELS.get(kind, kind)
        when = f" It resets at {resets_at.isoformat(timespec='minutes')}." if resets_at else ""
        super().__init__(
            f"you've used {used} of {limit} {label}.{when} Ask an admin for a higher limit."
        )
        self.kind = kind
        self.used = used
        self.limit = limit
        self.resets_at = resets_at
        self.headers: dict[str, str] | None = None

    def problem_extensions(self) -> dict[str, object]:
        return {
            "errors": [
                {
                    "field": self.kind,
                    "code": "quota_exceeded",
                    "used": self.used,
                    "limit": self.limit,
                    "resets_at": self.resets_at.isoformat() if self.resets_at else None,
                }
            ]
        }


@dataclass(frozen=True)
class QuotaUse:
    kind: str
    used: int
    limit: int | None
    resets_at: str | None


class QuotaService:
    def __init__(
        self,
        state_factory: StateFactory,
        settings: Callable[[], QuotaSettings],
        *,
        clock: Clock | None = None,
    ) -> None:
        self._state_factory = state_factory
        self._settings = settings
        self._clock = clock or (lambda: datetime.now(UTC))

    @contextmanager
    def _state(self) -> Iterator[SqliteState]:
        with self._state_factory() as state:
            yield state

    def _now(self) -> datetime:
        return self._clock().astimezone(UTC)

    def _day(self) -> str:
        return self._now().date().isoformat()

    # ---- who is limited ---------------------------------------------------------

    @staticmethod
    def _person(state: SqliteState, user_id: str | None) -> dict[str, Any] | None:
        """The user row when quotas apply to them, else None (exempt)."""
        if not user_id:
            return None
        rows = state.sql(
            "SELECT id, role, kind, quota_overrides_json FROM users WHERE id = ?", [user_id]
        )
        if not rows or rows[0]["kind"] != "human" or rows[0]["role"] == "admin":
            return None
        return dict(rows[0])

    def _limit(self, person: Mapping[str, Any], kind: str) -> int | None:
        overrides = json.loads(person.get("quota_overrides_json") or "{}")
        if kind in overrides:
            value = overrides[kind]
            return None if value is None else int(value)
        return self._settings().limit(kind)

    # ---- counting ------------------------------------------------------------------

    def _used(self, state: SqliteState, user_id: str, kind: str) -> int:
        day = self._day()
        marks = ", ".join("?" for _ in LAB_JOB_KINDS)
        if kind == "lab_jobs_per_day":
            sql = (
                f"SELECT COUNT(*) AS n FROM jobs WHERE owner_id = ? AND kind IN ({marks})"
                " AND created_at >= ?"
            )
            params: list[Any] = [user_id, *LAB_JOB_KINDS, day]
        elif kind == "lab_jobs_running":
            sql = (
                f"SELECT COUNT(*) AS n FROM jobs WHERE owner_id = ? AND kind IN ({marks})"
                " AND status IN ('queued', 'running')"
            )
            params = [user_id, *LAB_JOB_KINDS]
        elif kind == "price_alerts_active":
            sql = "SELECT COUNT(*) AS n FROM price_alert_rules WHERE owner_id = ? AND enabled = 1"
            params = [user_id]
        elif kind == "screen_alerts_active":
            sql = "SELECT COUNT(*) AS n FROM screen_alerts WHERE owner_id = ? AND enabled = 1"
            params = [user_id]
        elif kind == "portfolios_active":
            sql = "SELECT COUNT(*) AS n FROM portfolios WHERE owner_id = ? AND status != 'archived'"
            params = [user_id]
        elif kind == "subscriptions_active":
            sql = "SELECT COUNT(*) AS n FROM subscriptions WHERE user_id = ? AND enabled = 1"
            params = [user_id]
        elif kind == "data_exports_per_day":
            sql = "SELECT COUNT(*) AS n FROM account_exports WHERE user_id = ? AND created_at >= ?"
            params = [user_id, day]
        else:
            sql = "SELECT used AS n FROM usage_counters WHERE user_id = ? AND kind = ? AND day = ?"
            params = [user_id, kind, day]
        rows = state.sql(sql, params)
        return int(rows[0]["n"]) if rows and rows[0]["n"] is not None else 0

    # ---- the checks ------------------------------------------------------------------

    def check(self, user_id: str | None, kind: str, amount: int = 1) -> None:
        """Raise :class:`QuotaExceeded` when ``amount`` more of ``kind``
        would pass ``user_id``'s limit."""
        if kind not in QUOTA_KINDS:
            raise ValueError(f"unknown quota {kind!r}")
        with self._state() as state:
            person = self._person(state, user_id)
            if person is None:
                return
            limit = self._limit(person, kind)
            if limit is None:
                return
            used = self._used(state, person["id"], kind)
            if used + amount <= limit:
                return
            resets = next_utc_midnight(self._now()) if kind in DAILY_KINDS else None
            self._audit_once(state, person["id"], kind, limit)
        error = QuotaExceeded(kind, used, limit, resets)
        if resets is not None:
            seconds = max(1, int((resets - self._now()).total_seconds()))
            error.headers = {"Retry-After": str(seconds)}
        raise error

    def record(self, user_id: str | None, kind: str, amount: int = 1) -> None:
        """Count use that no other table records (vendor credits, assistant
        messages). Exempt people are not counted."""
        if amount <= 0:
            return
        with self._state() as state:
            if self._person(state, user_id) is None:
                return
            state.execute(
                "INSERT INTO usage_counters (user_id, kind, day, used) VALUES (?, ?, ?, ?)"
                " ON CONFLICT (user_id, kind, day) DO UPDATE SET used = used + excluded.used",
                [user_id, kind, self._day(), int(amount)],
            )

    def charge(self, user_id: str | None, kind: str, amount: int = 1) -> None:
        """:meth:`check` then :meth:`record` (for counter kinds)."""
        self.check(user_id, kind, amount)
        self.record(user_id, kind, amount)

    def refund(self, user_id: str, kind: str, day: str, amount: int = 1) -> None:
        """Give back use charged on ``day`` (an ISO date) for work that never
        started (a queued message taken back)."""
        with self._state() as state:
            state.execute(
                "UPDATE usage_counters SET used = MAX(0, used - ?)"
                " WHERE user_id = ? AND kind = ? AND day = ?",
                [int(amount), user_id, kind, day],
            )

    def _audit_once(self, state: SqliteState, user_id: str, kind: str, limit: int) -> None:
        """At most one ``quota.exceeded`` row per person, kind and day."""
        seen = state.sql(
            "SELECT details_json FROM audit_log WHERE actor = ? AND action = 'quota.exceeded'"
            " AND created_at >= ?",
            [f"user:{user_id}", self._day()],
        )
        if any(json.loads(r["details_json"] or "{}").get("kind") == kind for r in seen):
            return
        AuditLog(state).record(
            f"user:{user_id}",
            "quota.exceeded",
            "user",
            user_id,
            details={"kind": kind, "limit": limit},
        )

    # ---- reads and admin ----------------------------------------------------------------

    def usage(self, user_id: str) -> list[QuotaUse]:
        """Use against limits for the profile page (limits are None for
        exempt people and kinds without a limit)."""
        resets = next_utc_midnight(self._now()).isoformat()
        with self._state() as state:
            person = self._person(state, user_id)
            out = []
            for kind in QUOTA_KINDS:
                limit = self._limit(person, kind) if person is not None else None
                out.append(
                    QuotaUse(
                        kind=kind,
                        used=self._used(state, user_id, kind),
                        limit=limit,
                        resets_at=resets if kind in DAILY_KINDS else None,
                    )
                )
        return out

    def overrides_for_admin(
        self, user_id: str, *, actor: str, ip: str | None = None
    ) -> dict[str, int | None]:
        """:meth:`overrides` for an admin reading about a person, audited
        (REQ-ACCT-TEN-7)."""
        out = self.overrides(user_id)
        with self._state() as state:
            AuditLog(state).record_admin_read(actor, "quotas", target_id=user_id, ip=ip)
        return out

    def overrides(self, user_id: str) -> dict[str, int | None]:
        with self._state() as state:
            rows = state.sql("SELECT quota_overrides_json FROM users WHERE id = ?", [user_id])
        if not rows:
            raise NotFoundError("this account no longer exists")
        return json.loads(rows[0]["quota_overrides_json"] or "{}")

    def set_overrides(
        self,
        user_id: str,
        overrides: Mapping[str, int | None],
        *,
        actor: str,
        ip: str | None = None,
    ) -> dict[str, int | None]:
        """Replace one person's overrides. ``None`` for a kind means no
        limit; a kind left out uses the default. Callers check
        ``users.manage``."""
        clean: dict[str, int | None] = {}
        for kind, value in overrides.items():
            if kind not in QUOTA_KINDS:
                raise ValidationError(f"unknown quota {kind!r}")
            if value is not None and (not isinstance(value, int) or value < 0):
                raise ValidationError(f"{kind} must be a whole number of 0 or more, or empty")
            clean[kind] = value
        with self._state() as state, state.transaction():
            rows = state.sql("SELECT kind FROM users WHERE id = ?", [user_id])
            if not rows or rows[0]["kind"] != "human":
                raise NotFoundError("this account no longer exists")
            state.execute(
                "UPDATE users SET quota_overrides_json = ? WHERE id = ?",
                [json.dumps(clean, sort_keys=True), user_id],
            )
            AuditLog(state).record(
                actor, "user.quotas", "user", user_id, details={"overrides": clean}, ip=ip
            )
        return clean


def quotas_for(context: Any) -> QuotaService:
    """A :class:`QuotaService` over an ``AppContext``'s live settings, for
    the services that enforce a quota (lab, alerts, assistant, ensure)."""
    return QuotaService(context.state, lambda: context.settings.accounts.quotas)


def estimate_credits(interval: str, tickers: int) -> int:
    """EODHD credits an on-demand fetch of ``tickers`` may spend: 1 a ticker
    for end-of-day bars, 5 for intraday (the measured costs per request in
    CLAUDE.md). An upper bound: tickers already in the lake cost nothing."""
    per = 5 if interval.endswith(("m", "h")) else 1
    return max(0, int(tickers)) * per
