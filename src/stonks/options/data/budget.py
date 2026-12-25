"""The vendor call budget of an option ingest (REQ-ADV-OPTDATA-15).

An option ingest spends the same daily allowance as the backfill (one
EODHD key), so it uses the backfill's :class:`CallBudget`: before it
starts it asks for room for the calls it expects to make and refuses to
start without it, every request it sends is metered, and the calls it
spent are stored with the backfill's daily count so both see each other.

Only sources with a daily counter are budgeted (``METERED_SOURCES``).
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import TYPE_CHECKING, Any

import numpy as np

from stonks.core.clock import SYSTEM_CLOCK
from stonks.core.clock import today as clock_today
from stonks.ingest.backfill.budget import BudgetExhausted, CallBudget
from stonks.logging import get_logger

if TYPE_CHECKING:  # pragma: no cover
    from stonks.config import Settings
    from stonks.ingest.sources.base import DataSource

_log = get_logger("stonks.options.data.budget")

#: Sources whose requests count against a daily allowance.
METERED_SOURCES = frozenset({"eodhd"})
#: Requests one underlying's chain takes for one quote day: a chain inside
#: the default expiry and strike limits fits in one or two pages.
REQUESTS_PER_UNDERLYING_DAY = 2


def quote_days(since: date | None, until: date | None, today: date) -> int:
    """Weekdays a run asks for: one (the latest chain) without a range."""
    if since is None:
        return 1
    end = until or today
    if end < since:
        return 1
    return max(1, int(np.busday_count(since, end + timedelta(days=1))))


def estimate_calls(
    underlyings: int,
    since: date | None,
    until: date | None,
    *,
    cost_per_request: int = 1,
    today: date | None = None,
) -> int:
    """The calls a run over ``underlyings`` is expected to spend."""
    days = quote_days(since, until, today or clock_today(SYSTEM_CLOCK))
    return underlyings * days * REQUESTS_PER_UNDERLYING_DAY * max(cost_per_request, 0)


def request_cost(settings: Settings, source_id: str) -> int:
    """What one option chain request costs in the vendor's units."""
    if source_id == "eodhd":
        from stonks.ingest.sources.eodhd_options import EOD_PATH

        return settings.sources.eodhd.call_costs.cost(EOD_PATH)
    return 1


def options_budget(settings: Settings, source: DataSource, state: Any) -> CallBudget | None:
    """The day's budget for ``source`` (``None``: it has no daily counter).
    ``state`` is the open state database the backfill counts calls in."""
    if source.source_id not in METERED_SOURCES:
        return None
    from stonks.ingest.backfill.state import BackfillState

    cfg = settings.ingest.backfill
    bstate = BackfillState(state)
    ready = bstate.ready()
    return CallBudget(
        daily_budget=cfg.daily_budget,
        usage=source.fetch_usage,
        spent_today=(lambda day: bstate.calls_on(day).calls) if ready else None,
        requests_per_minute=cfg.requests_per_minute,
        usage_check_seconds=cfg.usage_check_seconds,
        reset_margin=timedelta(minutes=cfg.reset_margin_minutes),
    )


def store_spent(budget: CallBudget, state: Any) -> None:
    """Add the calls ``budget`` metered to the backfill's daily count."""
    from stonks.ingest.backfill.state import BackfillState

    bstate = BackfillState(state)
    if not bstate.ready():
        return
    for flushed in budget.flush():
        bstate.add_calls(flushed.day, flushed.calls)
        for used, limit, read_at in flushed.readings:
            bstate.record_vendor_usage(flushed.day, used, limit, read_at)


def refused_sentence(exc: BudgetExhausted) -> str:
    """The run row's plain sentence when the budget refused the run."""
    when = (
        f" It can run after the allowance resets at {exc.resets_at:%H:%M} UTC."
        if exc.resets_at is not None
        else ""
    )
    return (
        "The options load did not start: it would pass today's data allowance "
        f"({exc.reason}).{when}"
    )


def stopped_sentence(left: int, exc: BudgetExhausted | None) -> str:
    """The plain sentence when the allowance ran out part way."""
    plural = "underlying was" if left == 1 else "underlyings were"
    when = (
        f" They load on a run after {exc.resets_at:%H:%M} UTC."
        if exc is not None and exc.resets_at is not None
        else " They load on a later run."
    )
    return f"Today's data allowance ran out, so {left} {plural} not loaded.{when}"
