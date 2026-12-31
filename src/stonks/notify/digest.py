"""Daily summary per category (REQ-NOTIF-PREF-12), and how many
notifications each category sent (REQ-NOTIF-PREF-11).

A person may turn a category into one summary a day. The router then writes
the feed row as always, but queues the notification here in place of single
deliveries. The ``notification_digest`` scheduler job sends, for each person
and category, one message about everything that was held before the latest
passing of the person's chosen time (``notification_settings.digest_at``, in
their time zone). Something that arrives later waits for the next day.

``high`` urgency (halts and failures on real money) is never held. A summary
goes to the channels the category is on for, and waits for the end of quiet
hours like any other ``normal`` message. Turning the summary off changes
what comes next: what was held already still goes out at its time.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from stonks.accounts import AccountsError, AuditLog, NotFound, Scope
from stonks.core.clock import SYSTEM_CLOCK
from stonks.logging import get_logger
from stonks.notify.events import BODY_MAX, CATEGORIES, Audience, Event, clean_text
from stonks.notify.outbox import enqueue
from stonks.notify.quiet import parse_hhmm, user_zone
from stonks.store.state import SqliteState

if TYPE_CHECKING:
    from stonks.notify.router import NotificationRouter

_log = get_logger("stonks.notify.digest")

#: The local time a summary goes out until the person picks their own.
DEFAULT_DIGEST_AT = "18:00"
#: The counts cover this many days.
COUNT_DAYS = 7
#: Titles a summary names before it counts the rest.
_NAMED = 3

#: ``(one, many)`` of each category, as a summary's title counts them.
_WORDS: dict[str, tuple[str, str]] = {
    "signal": ("signal", "signals"),
    "price_alert": ("price alert", "price alerts"),
    "event_alert": ("upcoming event", "upcoming events"),
    "screen_alert": ("screen alert", "screen alerts"),
    "order": ("order alert", "order alerts"),
    "fill": ("fill", "fills"),
    "risk": ("risk alert", "risk alerts"),
    "briefing": ("briefing", "briefings"),
    "system": ("system alert", "system alerts"),
    "deploy": ("update notice", "update notices"),
}


def _iso(ts: datetime) -> str:
    return ts.astimezone(UTC).isoformat(timespec="seconds")


# ---- storage ---------------------------------------------------------------------


class DigestStore:
    """The categories each person gets as a summary, and what is held."""

    def __init__(self, state: SqliteState) -> None:
        self._state = state

    def categories(self, user_id: str) -> set[str]:
        rows = self._state.sql(
            "SELECT category FROM notification_digest_prefs WHERE user_id = ? AND enabled = 1",
            [user_id],
        )
        return {r["category"] for r in rows}

    def enabled(self, user_id: str, category: str) -> bool:
        return category in self.categories(user_id)

    def set(self, user_id: str, categories: Mapping[str, bool], *, now: datetime) -> None:
        for category, on in categories.items():
            self._state.execute(
                "INSERT INTO notification_digest_prefs (user_id, category, enabled, updated_at)"
                " VALUES (?, ?, ?, ?) ON CONFLICT(user_id, category) DO UPDATE SET"
                " enabled = excluded.enabled, updated_at = excluded.updated_at",
                [user_id, category, int(on), _iso(now)],
            )

    def send_at(self, user_id: str) -> str:
        rows = self._state.sql(
            "SELECT digest_at FROM notification_settings WHERE user_id = ?", [user_id]
        )
        return (rows[0]["digest_at"] if rows else None) or DEFAULT_DIGEST_AT

    def set_send_at(self, user_id: str, at: str, *, now: datetime) -> None:
        self._state.execute(
            "INSERT INTO notification_settings (user_id, digest_at, updated_at) VALUES (?, ?, ?)"
            " ON CONFLICT(user_id) DO UPDATE SET digest_at = excluded.digest_at,"
            " updated_at = excluded.updated_at",
            [user_id, at, _iso(now)],
        )

    def hold(self, notification_id: int, user_id: str, category: str, *, now: datetime) -> None:
        self._state.execute(
            "INSERT INTO notification_digest_queue (notification_id, user_id, category,"
            " created_at) VALUES (?, ?, ?, ?)",
            [notification_id, user_id, category, _iso(now)],
        )


def last_passing(at: str, timezone: str | None, now: datetime) -> datetime:
    """The latest moment at or before ``now`` when the clock in ``timezone``
    read ``at`` (UTC)."""
    zone = user_zone(timezone)
    day = now.astimezone(zone).date()
    moment = datetime.combine(day, parse_hhmm(at), tzinfo=zone).astimezone(UTC)
    if moment > now:
        day -= timedelta(days=1)
        moment = datetime.combine(day, parse_hhmm(at), tzinfo=zone).astimezone(UTC)
    return moment


# ---- the job ---------------------------------------------------------------------


@dataclass
class DigestStats:
    """One pass: summaries queued, and the notifications they stand for."""

    sent: int = 0
    notifications: int = 0
    failed: int = 0

    def as_dict(self) -> dict[str, int]:
        return {"sent": self.sent, "notifications": self.notifications, "failed": self.failed}


def run_digests(router: NotificationRouter, *, now: datetime) -> DigestStats:
    """Queue every summary that is due. Safe to run again: a held row leaves
    the queue in the transaction that queues its summary. One person's
    failure never stops the others."""
    state = router.state
    stats = DigestStats()
    held = state.sql(
        "SELECT DISTINCT q.user_id, q.category, u.timezone, u.status"
        " FROM notification_digest_queue q JOIN users u ON u.id = q.user_id"
        " ORDER BY q.user_id, q.category"
    )
    for row in held:
        user_id, category = row["user_id"], row["category"]
        try:
            cutoff = last_passing(DigestStore(state).send_at(user_id), row["timezone"], now)
            with state.transaction():
                count = _send_one(
                    router, user_id, category, cutoff, now, active=row["status"] == "active"
                )
        except Exception as exc:
            stats.failed += 1
            _log.error(
                "notify.digest.failed",
                user_id=user_id,
                category=category,
                error_type=type(exc).__name__,
            )
            continue
        if count:
            stats.sent += 1
            stats.notifications += count
    if held:
        _log.info("notify.digest", **stats.as_dict())
    return stats


def _send_one(
    router: NotificationRouter,
    user_id: str,
    category: str,
    cutoff: datetime,
    now: datetime,
    *,
    active: bool,
) -> int:
    """One person's summary of one category. Returns how many notifications
    it stands for, 0 when none was sent."""
    state = router.state
    due = state.execute(
        "DELETE FROM notification_digest_queue WHERE user_id = ? AND category = ?"
        " AND created_at < ? RETURNING notification_id",
        [user_id, category, _iso(cutoff)],
    ).fetchall()
    if not due or not active:
        return 0
    ids = {r["notification_id"] for r in due}
    notes = state.sql(
        "SELECT id, title, strategy_id FROM notification_outbox"
        " WHERE user_id = ? AND category = ? AND id BETWEEN ? AND ? ORDER BY id",
        [user_id, category, min(ids), max(ids)],
    )
    # Channels may have changed since: each alert counts only while it would
    # still reach the person, and the summary goes where any of them would.
    reach: dict[str | None, list[tuple[str, str]]] = {}
    titles: list[str] = []
    for note in notes:
        if note["id"] not in ids:
            continue
        strategy_id = note["strategy_id"]
        if strategy_id not in reach:
            reach[strategy_id] = router.targets(
                user_id,
                Event(
                    category=category,  # type: ignore[arg-type]
                    title="summary",
                    body="",
                    audience=Audience.users(user_id),
                    urgency="normal",
                    strategy_id=strategy_id,
                ),
            )
        if reach[strategy_id]:
            titles.append(str(note["title"]))
    if not titles:
        return 0
    one, many = _WORDS.get(category, ("alert", "alerts"))
    enqueue(
        state,
        user_id=user_id,
        category=category,
        title=f"Daily summary: {len(titles)} {one if len(titles) == 1 else many}",
        body=_summary(titles),
        deep_link="/notifications",
        targets=sorted({t for found in reach.values() for t in found}),
        now=now,
    )
    return len(titles)


def _summary(titles: list[str]) -> str:
    unique = list(dict.fromkeys(titles))
    more = len(unique) - _NAMED
    tail = f" and {more} more" if more > 0 else ""
    return clean_text("; ".join(unique[:_NAMED]), BODY_MAX - len(tail)) + tail


# ---- settings --------------------------------------------------------------------


@dataclass(frozen=True)
class CategoryVolume:
    category: str
    #: Notifications the person got in the last :data:`COUNT_DAYS` days.
    received_7d: int
    #: Sent as one daily summary in place of single messages.
    digest: bool


@dataclass(frozen=True)
class DigestSettings:
    send_at: str
    timezone: str
    categories: tuple[CategoryVolume, ...]


def _timezone(state: SqliteState, scope: Scope) -> str:
    if scope.is_service:
        raise AccountsError("service principals have no notifications")
    rows = state.sql(
        "SELECT timezone FROM users WHERE id = ? AND status = 'active' AND kind = 'human'",
        [scope.user_id],
    )
    if not rows:
        raise NotFound("user not found")
    return rows[0]["timezone"] or "UTC"


def digest_settings(
    state: SqliteState, scope: Scope, *, now: datetime | None = None
) -> DigestSettings:
    """The caller's summary time, and per category how many notifications
    came in the last 7 days (the ones they cleared count too) and whether it
    comes as a summary."""
    timezone = _timezone(state, scope)
    now = now or SYSTEM_CLOCK.now()
    rows = state.sql(
        "SELECT category, COUNT(*) AS n FROM alerts WHERE user_id = ? AND created_at >= ?"
        " GROUP BY category",
        [scope.user_id, _iso(now - timedelta(days=COUNT_DAYS))],
    )
    counts = {r["category"]: int(r["n"]) for r in rows}
    store = DigestStore(state)
    chosen = store.categories(scope.user_id)
    return DigestSettings(
        send_at=store.send_at(scope.user_id),
        timezone=timezone,
        categories=tuple(CategoryVolume(c, counts.get(c, 0), c in chosen) for c in CATEGORIES),
    )


def update_digest(
    state: SqliteState,
    scope: Scope,
    *,
    categories: Mapping[str, bool] | None = None,
    send_at: str | None = None,
) -> DigestSettings:
    """Change the caller's summaries. Only what is given changes."""
    _timezone(state, scope)
    changes = dict(categories or {})
    for category in changes:
        if category not in CATEGORIES:
            raise AccountsError(f"unknown category {category!r}")
    if send_at is not None:
        try:
            parse_hhmm(send_at)
        except ValueError as exc:
            raise AccountsError(str(exc)) from exc
    now = SYSTEM_CLOCK.now()
    store = DigestStore(state)
    with state.transaction():
        store.set(scope.user_id, changes, now=now)
        if send_at is not None:
            store.set_send_at(scope.user_id, send_at, now=now)
        AuditLog(state).record(
            scope.actor,
            "notify.digest.update",
            "user",
            scope.user_id,
            details={"categories": changes, "send_at": send_at},
        )
    return digest_settings(state, scope, now=now)
