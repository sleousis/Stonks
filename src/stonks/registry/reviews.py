"""Periodic strategy review (owner STRAT5, SR 11-7, REQ-STRAT-MON-4).

Every approved (``active``) strategy carries a next review date, counted
from its last review, or from its approval when it has none. How many days
depends on its materiality tier (REQ-STRAT-INV-7): ``[registry]
review_every_days`` (90) with real money, ``review_every_days_paper`` (180)
on paper, ``review_every_days_research`` (365) when nobody follows it. Approval is the latest status change
to ``active``. A passed date makes the strategy "Review due": its page and
the review queue show it, and the admins get one alert per due date. A
missed review never pauses trading.

``strategy_reviews`` is append-only: an admin's review adds a row with its
outcome (REQ-STRAT-MON-5): ``passed``, ``watch`` (keep it, look again) or
``retire``. The service logs each one as a ``review`` intervention too.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal, get_args

from stonks.logging import get_logger
from stonks.registry.materiality import MaterialityTier, materiality_tiers
from stonks.store.state import SqliteState

__all__ = [
    "REVIEW_OUTCOMES",
    "ReviewOutcome",
    "ReviewState",
    "record_review",
    "review_states",
    "send_review_alerts",
]

_log = get_logger("stonks.registry.reviews")

ReviewOutcome = Literal["passed", "watch", "retire"]
REVIEW_OUTCOMES: tuple[str, ...] = get_args(ReviewOutcome)


@dataclass(frozen=True)
class ReviewState:
    strategy_id: str
    #: When it was last approved (the latest change to ``active``).
    approved_at: date | None
    last_reviewed_at: date | None
    last_reviewed_by: str | None
    next_review_on: date | None
    #: The next review date has passed.
    due: bool
    #: How much hangs on it, from who follows it (REQ-STRAT-INV-7).
    tier: MaterialityTier
    #: Days between reviews at this tier.
    every_days: int
    #: What the last review found (REQ-STRAT-MON-5), ``None`` without one.
    last_outcome: str | None = None


def _day(value: str | None) -> date | None:
    if not value:
        return None
    return datetime.fromisoformat(value).date()


def review_states(
    state: SqliteState,
    today: date,
    every_days: int | Mapping[str, int],
    strategy_ids: list[str] | None = None,
) -> list[ReviewState]:
    """The review state of every active strategy (or of ``strategy_ids``,
    active or not: only an active one can be due). ``every_days`` maps a
    tier to its days (``RegistryConfig.review_days``), or is one number for
    every tier."""
    if strategy_ids is None:
        rows = state.sql("SELECT id, status FROM strategies WHERE status = 'active' ORDER BY id")
    else:
        if not strategy_ids:
            return []
        marks = ", ".join("?" for _ in strategy_ids)
        rows = state.sql(
            f"SELECT id, status FROM strategies WHERE id IN ({marks}) ORDER BY id",
            list(strategy_ids),
        )
    out: list[ReviewState] = []
    tiers = materiality_tiers(state, [r["id"] for r in rows])
    for row in rows:
        sid = row["id"]
        tier = tiers[sid]
        every = every_days if isinstance(every_days, int) else every_days[tier]
        approved = state.sql(
            "SELECT created_at FROM status_changes WHERE strategy_id = ? AND kind = 'status'"
            " AND to_status = 'active' ORDER BY id DESC LIMIT 1",
            [sid],
        )
        review = state.sql(
            "SELECT * FROM strategy_reviews WHERE strategy_id = ? ORDER BY id DESC LIMIT 1",
            [sid],
        )
        approved_at = _day(approved[0]["created_at"]) if approved else None
        reviewed_at = _day(review[0]["reviewed_at"]) if review else None
        base = max((d for d in (approved_at, reviewed_at) if d is not None), default=None)
        active = row["status"] == "active"
        next_on = base + timedelta(days=every) if active and base is not None else None
        out.append(
            ReviewState(
                strategy_id=sid,
                approved_at=approved_at,
                last_reviewed_at=reviewed_at,
                last_reviewed_by=review[0]["reviewed_by"] if review else None,
                next_review_on=next_on,
                due=next_on is not None and next_on <= today,
                tier=tier,
                every_days=every,
                last_outcome=dict(review[0]).get("outcome", "passed") if review else None,
            )
        )
    return out


def record_review(
    state: SqliteState,
    strategy_id: str,
    *,
    actor: str,
    notes: str = "",
    now: datetime | None = None,
    outcome: ReviewOutcome = "passed",
) -> None:
    """Add a review row (the caller checks the strategy and the admin)."""
    if outcome not in REVIEW_OUTCOMES:
        raise ValueError(f"a review outcome is one of {list(REVIEW_OUTCOMES)}, got {outcome!r}")
    stamp = (now or datetime.now(UTC)).astimezone(UTC).isoformat(timespec="seconds")
    state.execute(
        "INSERT INTO strategy_reviews (strategy_id, reviewed_by, reviewed_at, notes, outcome)"
        " VALUES (?, ?, ?, ?, ?)",
        [strategy_id, actor, stamp, notes, outcome],
    )


def send_review_alerts(
    state: SqliteState,
    today: date,
    every_days: int | Mapping[str, int],
    publish: Callable[[Any], Any] | None = None,
) -> list[str]:
    """Tell the admins about every active strategy whose review is due,
    once per due date (the dedupe key). The ids alerted on. Never raises
    on a failed send."""
    from stonks.notify.events import Audience, Event
    from stonks.notify.router import configured_router

    due = [s for s in review_states(state, today, every_days) if s.due]
    if not due:
        return []
    send = publish or configured_router(state).publish
    sent: list[str] = []
    for item in due:
        event = Event(
            category="system",
            level="warning",
            title="Strategy review due",
            body=(
                f"Strategy {item.strategy_id} was due for review on {item.next_review_on}. "
                "Check how it trades against its lab result, then mark it reviewed on its page. "
                "Trading goes on while it waits."
            ),
            audience=Audience.admins(),
            dedupe_key=f"strategy_review:{item.strategy_id}:{item.next_review_on}",
            deep_link=f"/strategies/{item.strategy_id}",
            strategy_id=item.strategy_id,
        )
        try:
            send(event)
        except Exception as exc:
            _log.error("strategy_review.alert_failed", strategy_id=item.strategy_id, error=str(exc))
            continue
        sent.append(item.strategy_id)
    return sent
