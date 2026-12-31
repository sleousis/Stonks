"""The record of a portfolio that never traded real money (REQ-LEAD-GAP-2):
its own paper result next to the test book and the replayed test of the
strategies it follows, over the same sessions.

Nothing here is stored. Each line is read again from what other jobs keep:

- **own**: the portfolio's daily values with deposits and withdrawals
  taken out (``production.risk_curve``);
- **test book**: the model books of the strategies, weighted by the
  follows (``shadow_portfolio_snapshots``);
- **replayed test**: the weekly rerun of each strategy, weighted the same
  way (``production.trial_rerun``).

A session without a value stays missing with its reason, never zero. A
portfolio that once traded real money has the stored real-money record
instead, and the two are never joined.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date
from itertools import pairwise

from stonks.core.protocols import SurvivalReport
from stonks.production.live.expectation import Expectation, ExpectedStrategy, build_expectation
from stonks.production.live.record import NO_LIVE, NO_MODEL, RecordDay
from stonks.store.state import SqliteState

NO_RERUN = "the weekly replay of its strategies has not reached this session"
#: The follow modes that trade in the portfolio.
TRADING_MODES = ("paper", "approve", "auto")


def paper_follows(state: SqliteState, portfolio_id: str) -> list[tuple[ExpectedStrategy, date]]:
    """Each strategy the portfolio trades now, and since when."""
    marks = ", ".join("?" for _ in TRADING_MODES)
    return [
        (
            ExpectedStrategy(r["strategy_id"], float(r["weight"]), r["mode"]),
            date.fromisoformat(str(r["created_at"])[:10]),
        )
        for r in state.sql(
            "SELECT strategy_id, weight, mode, created_at FROM subscriptions"
            f" WHERE portfolio_id = ? AND enabled = 1 AND weight > 0 AND mode IN ({marks})"
            " ORDER BY strategy_id",
            [portfolio_id, *TRADING_MODES],
        )
    ]


def paper_series(state: SqliteState, portfolio_id: str) -> tuple[date | None, list[RecordDay]]:
    """The first day and the three returns of every session after it. The
    first day is the last value the portfolio had when it began to follow
    the oldest of its strategies, or its first value after that."""
    follows = paper_follows(state, portfolio_id)
    if not follows:
        return None, []
    since = min(day for _, day in follows)
    values = _values(
        state,
        "SELECT as_of, total_value FROM portfolio_snapshots WHERE portfolio_id = ? ORDER BY as_of, id",
        portfolio_id,
    )
    started = max((d for d in values if d <= since), default=since)
    kept = sorted((d, v) for d, v in values.items() if d >= started)
    if not kept:
        return None, []
    from stonks.production.risk_curve import adjusted_curve

    own = _returns(adjusted_curve(state, portfolio_id, kept))
    weights = {s.strategy_id: s.weight for s, _ in follows}
    books = {sid: _model_returns(state, sid) for sid in weights}
    reruns = {sid: _rerun_returns(state, sid) for sid in weights}
    out = []
    for day, _ in kept[1:]:
        live = own.get(day)
        model, replay = _weighted(books, weights, day), _weighted(reruns, weights, day)
        out.append(
            RecordDay(
                portfolio_id=portfolio_id,
                session_date=day,
                stage="paper",
                live_return=live,
                live_missing=NO_LIVE if live is None else None,
                model_return=model,
                model_missing=NO_MODEL if model is None else None,
                replay_return=replay,
                replay_missing=NO_RERUN if replay is None else None,
            )
        )
    return kept[0][0], out


def paper_expectation(state: SqliteState, portfolio_id: str, first_day: date) -> Expectation:
    """What the newest tests of the followed strategies expect. Not frozen:
    that happens at the move to real money (REQ-LEAD-GAP-5)."""
    from stonks.production.quit_rule import latest_metrics

    return build_expectation(
        portfolio_id,
        first_day,
        [
            (
                strategy,
                [
                    SurvivalReport(test_id=test_id, passed=True, metrics=metrics)
                    for test_id, metrics in latest_metrics(state, strategy.strategy_id).items()
                ],
            )
            for strategy, _ in paper_follows(state, portfolio_id)
        ],
        {},
    )


def _values(state: SqliteState, sql: str, key: str) -> dict[date, float]:
    """The last value of each day."""
    return {
        date.fromisoformat(str(r["as_of"])[:10]): float(r["total_value"])
        for r in state.sql(sql, [key])
    }


def _returns(curve: Sequence[tuple[date, float]]) -> dict[date, float]:
    return {day: now / before - 1.0 for (_, before), (day, now) in pairwise(curve) if before > 0}


def _model_returns(state: SqliteState, strategy_id: str) -> dict[date, float]:
    values = _values(
        state,
        "SELECT as_of, total_value FROM shadow_portfolio_snapshots WHERE strategy_id = ?"
        " ORDER BY as_of",
        strategy_id,
    )
    return _returns(sorted(values.items()))


def _rerun_returns(state: SqliteState, strategy_id: str) -> dict[date, float]:
    from stonks.production.trial_rerun import latest_rerun

    found = latest_rerun(state, strategy_id)
    return _returns(found.points) if found is not None else {}


def _weighted(
    returns: Mapping[str, Mapping[date, float]], weights: Mapping[str, float], day: date
) -> float | None:
    """The weighted return of ``day``, or ``None`` while one strategy has
    none: a part of the book is not the book."""
    found = {sid: returns[sid].get(day) for sid in weights}
    if any(r is None for r in found.values()):
        return None
    return sum(weights[sid] * (r or 0.0) for sid, r in found.items()) / sum(weights.values())
