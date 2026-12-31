"""One broad fund as the whole of a fixed mix plan (REQ-PORT-RULE-5,
REQ-LEAD-BUY-3, decision LEAD4).

The cap per ticker keeps one name from carrying a portfolio. A broad fund
spreads that risk by itself, so it may be the whole mix, but only when all
of this holds, checked again before every buy:

- the plan is a fixed mix of exactly one ticker;
- Stonks knows the fund's holdings (:mod:`stonks.funds`, point in time)
  and the list is not stale;
- the list names at least :data:`MIN_NAMES` holdings, and each of them is
  at most the portfolio's own cap per ticker. The part the list does not
  explain is held to the same cap, as if it were one name;
- the trader said yes once, for this plan and this ticker.

Only the plan's own buys get the exception. Every other rule and every halt
still acts on them, and an order a person places in the same portfolio keeps
the cap.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date

from stonks.accounts.audit import AuditLog
from stonks.core.clock import SYSTEM_CLOCK, iso_now
from stonks.funds import FundSnapshot
from stonks.plans.terms import MixTarget, PlanTerms
from stonks.store.state import SqliteState

__all__ = [
    "MIN_NAMES",
    "Broadness",
    "confirm",
    "confirmed",
    "judge",
    "only_ticker",
    "take_back",
    "whole_fund",
]

#: A fund with fewer listed holdings than this is not broad.
MIN_NAMES = 50


@dataclass(frozen=True)
class Broadness:
    """What Stonks sees inside a fund, and why it is not broad enough."""

    ticker: str
    names: int = 0
    #: The largest single holding, or the unlisted part when that is larger.
    largest: float = 0.0
    as_of: date | None = None
    #: ``None`` when the fund is broad enough.
    problem: str | None = None

    @property
    def broad(self) -> bool:
        return self.problem is None


def only_ticker(terms: PlanTerms) -> str | None:
    """The one ticker of a fixed mix of one, else ``None``."""
    if not isinstance(terms.target, MixTarget) or len(terms.target.weights) != 1:
        return None
    return next(iter(terms.target.weights))


def judge(ticker: str, snapshot: FundSnapshot | None, *, cap: float, day: date) -> Broadness:
    """Whether the fund is broad enough to be the whole mix of a portfolio
    whose cap per ticker is ``cap``."""
    if snapshot is None or not snapshot.constituents:
        return Broadness(ticker, problem="Stonks cannot see what it holds")
    listed = [c.weight for c in snapshot.constituents]
    if any(not 0.0 <= w <= 1.0 for w in listed):
        return Broadness(ticker, problem="its list of holdings cannot be read")
    names = sum(1 for w in listed if w > 0)
    largest = max(*listed, 1.0 - snapshot.covered)
    seen = Broadness(ticker, names, largest, snapshot.as_of)
    if snapshot.is_stale(day):
        return _not(seen, f"its list of holdings is from {snapshot.as_of.isoformat()}, too old")
    if names < MIN_NAMES:
        return _not(seen, f"it holds {names} names that Stonks can see, fewer than {MIN_NAMES}")
    if largest > cap + 1e-9:
        return _not(
            seen,
            f"its largest part is {largest:.1%} of the fund, above your limit of {cap:.0%} for"
            " one name",
        )
    return seen


def _not(seen: Broadness, problem: str) -> Broadness:
    return Broadness(seen.ticker, seen.names, seen.largest, seen.as_of, problem)


def confirmed(state: SqliteState, plan_id: str, ticker: str) -> str | None:
    """When the trader said yes to ``ticker`` for this plan, else ``None``."""
    rows = state.sql(
        "SELECT confirmed_at FROM invest_plan_whole_funds WHERE plan_id = ? AND ticker = ?",
        [plan_id, ticker],
    )
    return str(rows[0]["confirmed_at"]) if rows else None


def confirm(
    state: SqliteState,
    *,
    plan_id: str,
    owner_id: str,
    portfolio_id: str,
    seen: Broadness,
    actor: str,
) -> None:
    """Keep the trader's yes, with what the fund's list said at the time."""
    if not seen.broad or seen.as_of is None:
        raise ValueError(seen.problem or "Stonks cannot see what the fund holds")
    facts = {
        "ticker": seen.ticker,
        "names": seen.names,
        "largest": round(seen.largest, 6),
        "list_as_of": seen.as_of.isoformat(),
    }
    with state.transaction():
        state.execute(
            "INSERT INTO invest_plan_whole_funds (plan_id, ticker, owner_id, names, largest,"
            " list_as_of, confirmed_at) VALUES (?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT (plan_id, ticker) DO NOTHING",
            [
                plan_id,
                seen.ticker,
                owner_id,
                seen.names,
                facts["largest"],
                facts["list_as_of"],
                iso_now(SYSTEM_CLOCK),
            ],
        )
        AuditLog(state).record(
            actor, "plan.whole_fund", "plan", plan_id, portfolio_id=portfolio_id, details=facts
        )


def take_back(
    state: SqliteState, *, plan_id: str, portfolio_id: str, ticker: str, actor: str
) -> None:
    """The cap per ticker counts for the plan again."""
    with state.transaction():
        done = state.execute(
            "DELETE FROM invest_plan_whole_funds WHERE plan_id = ? AND ticker = ?",
            [plan_id, ticker],
        )
        if done.rowcount:
            AuditLog(state).record(
                actor,
                "plan.whole_fund_off",
                "plan",
                plan_id,
                portfolio_id=portfolio_id,
                details={"ticker": ticker},
            )


def whole_fund(
    state: SqliteState,
    plan_id: str,
    terms: PlanTerms,
    look: Callable[[str], Broadness],
) -> str | None:
    """The ticker the cap per ticker leaves alone for this plan's buys now:
    its only ticker, confirmed by the trader and still broad enough
    (``look`` reads it today). ``None`` keeps the cap."""
    ticker = only_ticker(terms)
    if ticker is None or confirmed(state, plan_id, ticker) is None:
        return None
    return ticker if look(ticker).broad else None
