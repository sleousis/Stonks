"""What will need the owner while they are away (REQ-OPS-ABS-7).

Before a planned absence the owner lists the dates, and this module puts in
one list what falls due in them, each with its day:

- ``broker_login``: every Sunday while an IB Gateway is set, the weekly
  login that needs a second factor (``ibkr_reauth_reminder``);
- ``ticket``: order tickets waiting for approval, by their deadline;
- ``data_plan``: a paid data plan that runs out (``[ensure] plan_ends``);
- ``strategy_review``: an active strategy's periodic review
  (:mod:`stonks.registry.reviews`);
- ``controls_review``: a quarter that ends unsigned
  (:mod:`stonks.production.controls_review`);
- ``key_locations``: the yearly confirmation of where the keys are kept.

It only reads. Something already overdue is listed on the first day, since
it needs the owner before they leave.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta
from typing import Any, Literal

from stonks.logging import get_logger
from stonks.store.state import SqliteState

__all__ = ["AwayItem", "AwayKind", "away_plan"]

_log = get_logger("stonks.production.away")

AwayKind = Literal[
    "broker_login", "ticket", "data_plan", "strategy_review", "controls_review", "key_locations"
]

#: The longest absence one list covers.
MAX_DAYS = 366


@dataclass(frozen=True)
class AwayItem:
    #: The day it falls due (the first day when it is overdue already).
    on: date
    kind: AwayKind
    title: str
    detail: str
    #: Where in the console to act on it.
    link: str | None = None

    def as_dict(self) -> dict[str, Any]:
        out = asdict(self)
        out["on"] = self.on.isoformat()
        return out


def _table(state: SqliteState, name: str) -> bool:
    return bool(state.sql("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", [name]))


def _broker_logins(settings: Any, start: date, end: date) -> list[AwayItem]:
    from stonks.production.broker_health import gateway_targets

    targets = gateway_targets(settings.brokers.ibkr)
    if not targets:
        return []
    names = ", ".join(t.name for t in targets)
    day = start + timedelta(days=(6 - start.weekday()) % 7)  # the first Sunday
    out: list[AwayItem] = []
    while day <= end:
        out.append(
            AwayItem(
                on=day,
                kind="broker_login",
                title="Approve the weekly IBKR login",
                detail=(
                    f"Interactive Brokers resets the gateway session ({names}). Approve the"
                    " login in IBKR Mobile that evening, or the gateway stays logged out."
                ),
            )
        )
        day += timedelta(days=7)
    return out


def _tickets(state: SqliteState, start: date, end: date) -> list[AwayItem]:
    if not _table(state, "order_tickets"):
        return []
    rows = state.sql(
        "SELECT id, portfolio_id, ticker, side, quantity, expires_at FROM order_tickets"
        " WHERE status = 'awaiting_approval' AND substr(expires_at, 1, 10) <= ?"
        " ORDER BY expires_at, id",
        [end.isoformat()],
    )
    out: list[AwayItem] = []
    for r in rows:
        expires = datetime.fromisoformat(r["expires_at"]).date()
        out.append(
            AwayItem(
                on=max(expires, start),
                kind="ticket",
                title="An order waits for approval",
                detail=(
                    f"{r['side'].capitalize()} {r['quantity']:g} {r['ticker']} in"
                    f" {r['portfolio_id']}, until {r['expires_at']}"
                ),
                link="/orders/approvals",
            )
        )
    return out


def _data_plans(settings: Any, start: date, end: date) -> list[AwayItem]:
    out: list[AwayItem] = []
    for source, ends in sorted(settings.ensure.plan_ends.items()):
        if ends is not None and start <= ends <= end:
            plan = settings.ensure.plans.get(source, "")
            out.append(
                AwayItem(
                    on=ends,
                    kind="data_plan",
                    title=f"The {source} data plan ends",
                    detail=(
                        f"The {plan or 'paid'} plan of {source} runs out. Renew it before then,"
                        " or data updates fall back to what the free plan serves."
                    ),
                )
            )
    return out


def _strategy_reviews(state: SqliteState, settings: Any, start: date, end: date) -> list[AwayItem]:
    from stonks.registry.reviews import review_states

    if not _table(state, "strategy_reviews"):
        return []
    out: list[AwayItem] = []
    for r in review_states(state, start, settings.registry.review_days):
        if r.next_review_on is None or r.next_review_on > end:
            continue
        out.append(
            AwayItem(
                on=max(r.next_review_on, start),
                kind="strategy_review",
                title=f"Review strategy {r.strategy_id}",
                detail=f"Its periodic review is due on {r.next_review_on.isoformat()}.",
                link=f"/strategies/{r.strategy_id}",
            )
        )
    return out


def _controls_reviews(state: SqliteState, start: date, end: date) -> list[AwayItem]:
    from stonks.production.controls_review import latest_sign_off, quarter_bounds, quarter_of

    out: list[AwayItem] = []
    quarter = quarter_of(start)
    while True:
        _, ends = quarter_bounds(quarter)
        if ends > end:
            break
        if latest_sign_off(state, quarter) is None:
            out.append(
                AwayItem(
                    on=ends,
                    kind="controls_review",
                    title=f"Controls review for {quarter}",
                    detail="The quarter ends unsigned. Sign the review off before you leave.",
                    link="/ops/halts",
                )
            )
        quarter = quarter_of(ends + timedelta(days=1))
    return out


def _key_locations(state: SqliteState, settings: Any, start: date, end: date) -> list[AwayItem]:
    from stonks.production.key_locations import confirm_by, read

    if not _table(state, "key_locations"):
        return []
    due = confirm_by(read(state), settings.production.health)
    if due is None or due.date() > end:
        return []
    return [
        AwayItem(
            on=max(due.date(), start),
            kind="key_locations",
            title="Confirm where the keys are kept",
            detail="The yearly confirmation of the recorded places falls due.",
            link="/ops/schedule",
        )
    ]


def away_plan(state: SqliteState, settings: Any, start: date, end: date) -> list[AwayItem]:
    """Everything that needs the owner from ``start`` to ``end``, both
    included, sorted by day. A source that cannot be read is left out and
    logged, so the list always comes back (P49)."""
    if end < start:
        raise ValueError("the last day comes before the first")
    if (end - start).days > MAX_DAYS:
        raise ValueError(f"list at most {MAX_DAYS} days at a time")
    parts = (
        ("broker_login", lambda: _broker_logins(settings, start, end)),
        ("ticket", lambda: _tickets(state, start, end)),
        ("data_plan", lambda: _data_plans(settings, start, end)),
        ("strategy_review", lambda: _strategy_reviews(state, settings, start, end)),
        ("controls_review", lambda: _controls_reviews(state, start, end)),
        ("key_locations", lambda: _key_locations(state, settings, start, end)),
    )
    items: list[AwayItem] = []
    for name, read_part in parts:
        try:
            items.extend(read_part())
        except Exception as exc:
            _log.warning("away.part_failed", part=name, error=str(exc))
    return sorted(items, key=lambda i: (i.on, i.kind, i.title))
