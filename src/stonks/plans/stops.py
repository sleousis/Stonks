"""When a plan stops buying a ticker (REQ-LEAD-PLAN-11).

A ticker that is delisted, merged into another company, suspended, or that
the account may not buy any more (a fund that lost its key information
document) stops the plan's buys of it from the next date. Its share of the
money is kept (``held_back`` in :mod:`stonks.plans.sizing`) and never
spread over the other tickers, and the plan never picks a replacement. The
person is told the same day with the reason, once. When the ticker can be
bought again the stop is cleared, the person is told once, and the money
kept for it is spent from the next date.

What is true about a ticker comes from the caller
(:meth:`~stonks.plans.runner.PlanActions.statuses`). This module keeps the
rows of ``invest_plan_stops``.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Literal

from stonks.core.clock import SYSTEM_CLOCK, iso_now
from stonks.store.state import SqliteState

__all__ = ["StopKind", "TickerStop", "mark_told", "open_stops", "sync_stops", "untold_stops"]

StopKind = Literal["delisted", "merged", "suspended", "not_buyable"]


@dataclass(frozen=True)
class TickerStop:
    ticker: str
    kind: StopKind
    #: Why, in plain words.
    reason: str
    since: date | None = None


def _now() -> str:
    return iso_now(SYSTEM_CLOCK)


def open_stops(state: SqliteState, plan_id: str) -> dict[str, TickerStop]:
    """The tickers the plan does not buy now."""
    rows = state.sql(
        "SELECT ticker, kind, reason, since FROM invest_plan_stops"
        " WHERE plan_id = ? AND cleared_at IS NULL ORDER BY ticker",
        [plan_id],
    )
    return {
        r["ticker"]: TickerStop(r["ticker"], r["kind"], r["reason"], date.fromisoformat(r["since"]))
        for r in rows
    }


def sync_stops(
    state: SqliteState,
    plan_id: str,
    owner_id: str,
    tickers: Sequence[str],
    found: Mapping[str, TickerStop],
    today: date,
) -> list[TickerStop]:
    """Write the stops that began and clear the ones that ended. Returns the
    cleared stops of tickers still in the mix. A ticker the person took out
    of the mix is cleared without a word."""
    now = _now()
    have = open_stops(state, plan_id)
    cleared: list[TickerStop] = []
    with state.transaction():
        for ticker, stop in have.items():
            if ticker in tickers and ticker in found:
                continue
            state.execute(
                "UPDATE invest_plan_stops SET cleared_at = ? WHERE plan_id = ? AND ticker = ?"
                " AND cleared_at IS NULL",
                [now, plan_id, ticker],
            )
            if ticker in tickers:
                cleared.append(stop)
        for ticker in tickers:
            stop = found.get(ticker)
            if stop is None or ticker in have:
                continue
            state.execute(
                "INSERT INTO invest_plan_stops (plan_id, ticker, since, owner_id, kind, reason)"
                " VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (plan_id, ticker, since)"
                " DO UPDATE SET cleared_at = NULL, kind = excluded.kind, reason = excluded.reason",
                [plan_id, ticker, today.isoformat(), owner_id, stop.kind, stop.reason],
            )
    return cleared


def untold_stops(state: SqliteState, plan_id: str) -> list[TickerStop]:
    rows = state.sql(
        "SELECT ticker, kind, reason, since FROM invest_plan_stops"
        " WHERE plan_id = ? AND cleared_at IS NULL AND told_at IS NULL ORDER BY ticker",
        [plan_id],
    )
    return [
        TickerStop(r["ticker"], r["kind"], r["reason"], date.fromisoformat(r["since"]))
        for r in rows
    ]


def mark_told(state: SqliteState, plan_id: str, stops: Sequence[TickerStop]) -> None:
    now = _now()
    with state.transaction():
        for stop in stops:
            state.execute(
                "UPDATE invest_plan_stops SET told_at = ? WHERE plan_id = ? AND ticker = ?"
                " AND cleared_at IS NULL",
                [now, plan_id, stop.ticker],
            )
