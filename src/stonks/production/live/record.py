"""The real-money record: three returns for the same sessions
(REQ-LEAD-GAP-1).

After every session a portfolio at a real-money stage (``live_small``,
``live_scale``) stores, for that one session:

- **its own return**, the book's return with deposits and withdrawals taken
  out (the ``live_gate_days`` row of the session);
- **its model book's return**, the same strategies traded on paper next to
  it (the same row);
- **the replayed backtest's return**: a backtest of the same strategy
  versions (the frozen expectation, REQ-LEAD-GAP-5) that starts from the
  portfolio's value and holdings on its first live day, run through the
  session (:class:`ReplayBook`, :class:`BacktestReplay`).

A return that cannot be had is stored as missing with its reason, never as
zero (``live_record_days``: a CHECK makes a value and a reason exclusive).
A change of strategy, weight, amount, a deposit or a halt never restarts
or shortens the record: the first live day stays the first promotion into
``live_small``, and every session after it keeps its row.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time
from typing import Any, NamedTuple, Protocol

from stonks.core.clock import SYSTEM_CLOCK, Clock, iso_now
from stonks.core.types import Fill
from stonks.core.types import Portfolio as Book
from stonks.logging import get_logger
from stonks.production.live.expectation import ExpectedStrategy, frozen_expectations
from stonks.store.state import SqliteState

_log = get_logger("stonks.production.live.record")

TABLE = "live_record_days"
#: The stages that trade real money.
REAL_MONEY_STAGES = ("live_small", "live_scale")

NO_GATE_DAY = "no session figures were recorded for this session"
NO_LIVE = "the portfolio's value for this session or the one before is not known"
NO_MODEL = "the model book has no value for this session or the one before"
NO_REPLAY = "the replayed backtest has no value for this session"
NO_EXPECTATION = "no frozen expectation names the strategy versions to replay"
NO_START_BOOK = "the portfolio's holdings on its first live day are not known"
NO_START_RATE = "no exchange rate is known for a holding on the first live day"


@dataclass(frozen=True)
class RecordDay:
    portfolio_id: str
    session_date: date
    stage: str
    live_return: float | None
    live_missing: str | None
    model_return: float | None
    model_missing: str | None
    replay_return: float | None
    replay_missing: str | None
    computed_at: str = ""


class ReplayBook(Protocol):
    """The replayed backtest's session returns from the first live day
    through ``day``, or the reason there are none."""

    def returns(
        self, state: SqliteState, portfolio_id: str, first_day: date, day: date
    ) -> Mapping[date, float] | str: ...


def first_live_day(state: SqliteState, portfolio_id: str) -> date | None:
    """The day the portfolio first moved up into ``live_small``: the start
    of its record. Later moves, down or up again, never move it."""
    rows = state.sql(
        "SELECT MIN(created_at) AS at FROM live_stage_changes WHERE portfolio_id = ?"
        " AND to_stage = 'live_small' AND direction = 'promote'",
        [portfolio_id],
    )
    at = rows[0]["at"] if rows else None
    return date.fromisoformat(str(at)[:10]) if at else None


def real_money_portfolios(state: SqliteState) -> list[str]:
    """Portfolios at a real-money stage now."""
    marks = ", ".join("?" for _ in REAL_MONEY_STAGES)
    rows = state.sql(
        f"SELECT id FROM portfolios WHERE live_stage IN ({marks}) ORDER BY id",
        list(REAL_MONEY_STAGES),
    )
    return [r["id"] for r in rows]


def compute_record_day(
    state: SqliteState,
    portfolio_id: str,
    day: date,
    *,
    replay: ReplayBook,
    stage: str,
    clock: Clock = SYSTEM_CLOCK,
) -> RecordDay:
    """The three returns of ``day``, each with its reason when missing."""
    rows = state.sql(
        "SELECT live_return, model_return FROM live_gate_days WHERE portfolio_id = ?"
        " AND session_date = ?",
        [portfolio_id, day.isoformat()],
    )
    if rows:
        live, model = rows[0]["live_return"], rows[0]["model_return"]
        live_why = None if live is not None else NO_LIVE
        model_why = None if model is not None else NO_MODEL
    else:
        live = model = None
        live_why = model_why = NO_GATE_DAY
    replayed, replay_why = _replay_return(state, portfolio_id, day, replay)
    return RecordDay(
        portfolio_id=portfolio_id,
        session_date=day,
        stage=stage,
        live_return=None if live is None else float(live),
        live_missing=live_why,
        model_return=None if model is None else float(model),
        model_missing=model_why,
        replay_return=replayed,
        replay_missing=replay_why,
        computed_at=iso_now(clock),
    )


def _replay_return(
    state: SqliteState, portfolio_id: str, day: date, replay: ReplayBook
) -> tuple[float | None, str | None]:
    first = first_live_day(state, portfolio_id)
    if first is None:
        return None, "the portfolio never moved up to real money"
    try:
        got = replay.returns(state, portfolio_id, first, day)
    except Exception as exc:  # stored as missing with its reason, never zero
        _log.warning("live.record_replay_failed", portfolio_id=portfolio_id, error=str(exc))
        return None, f"the replayed backtest could not run: {exc}"
    if isinstance(got, str):
        return None, got
    value = got.get(day)
    return (float(value), None) if value is not None else (None, NO_REPLAY)


def store_record_day(state: SqliteState, record: RecordDay) -> None:
    state.execute(
        f"INSERT INTO {TABLE} (portfolio_id, session_date, stage, live_return, live_missing,"
        " model_return, model_missing, replay_return, replay_missing, computed_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
        " ON CONFLICT (portfolio_id, session_date) DO UPDATE SET stage = excluded.stage,"
        " live_return = excluded.live_return, live_missing = excluded.live_missing,"
        " model_return = excluded.model_return, model_missing = excluded.model_missing,"
        " replay_return = excluded.replay_return, replay_missing = excluded.replay_missing,"
        " computed_at = excluded.computed_at",
        [
            record.portfolio_id,
            record.session_date.isoformat(),
            record.stage,
            record.live_return,
            record.live_missing,
            record.model_return,
            record.model_missing,
            record.replay_return,
            record.replay_missing,
            record.computed_at,
        ],
    )


def record_days(
    state: SqliteState,
    day: date,
    *,
    replay: ReplayBook,
    clock: Clock = SYSTEM_CLOCK,
) -> list[RecordDay]:
    """Store ``day`` for every portfolio at a real-money stage. One that
    fails is logged and the others go on."""
    out: list[RecordDay] = []
    rows = state.sql(
        "SELECT id, live_stage FROM portfolios WHERE live_stage IN (?, ?) ORDER BY id",
        list(REAL_MONEY_STAGES),
    )
    for row in rows:
        try:
            record = compute_record_day(
                state, row["id"], day, replay=replay, stage=row["live_stage"], clock=clock
            )
            store_record_day(state, record)
            out.append(record)
        except Exception as exc:
            _log.error("live.record_day_failed", portfolio_id=row["id"], error=str(exc))
    return out


def record_series(state: SqliteState, portfolio_id: str) -> list[RecordDay]:
    """Every stored session of the record, oldest first."""
    rows = state.sql(
        f"SELECT * FROM {TABLE} WHERE portfolio_id = ? ORDER BY session_date", [portfolio_id]
    )
    return [
        RecordDay(
            portfolio_id=r["portfolio_id"],
            session_date=date.fromisoformat(r["session_date"]),
            stage=r["stage"],
            live_return=r["live_return"],
            live_missing=r["live_missing"],
            model_return=r["model_return"],
            model_missing=r["model_missing"],
            replay_return=r["replay_return"],
            replay_missing=r["replay_missing"],
            computed_at=r["computed_at"],
        )
        for r in rows
    ]


# ---- the replayed backtest -----------------------------------------------------------


def start_book(state: SqliteState, portfolio_id: str, first_day: date) -> Book | None:
    """The portfolio's cash and holdings at the end of its first live day:
    its last snapshot of that day or before."""
    rows = state.sql(
        "SELECT cash, positions_json FROM portfolio_snapshots WHERE portfolio_id = ?"
        " AND as_of <= ? ORDER BY as_of DESC, id DESC LIMIT 1",
        [portfolio_id, first_day.isoformat()],
    )
    if not rows:
        return None
    try:
        positions = json.loads(rows[0]["positions_json"] or "{}")
    except (TypeError, ValueError):
        return None
    return Book(
        cash=float(rows[0]["cash"]),
        positions={str(k): float(v) for k, v in dict(positions).items() if float(v) != 0.0},
    )


#: Loads one strategy at its frozen version.
StrategyLoader = Callable[[ExpectedStrategy], Any]


class ReplayRun(NamedTuple):
    """One replay: the value of its book per session and what it filled."""

    dates: Sequence[date]
    curve: Sequence[float]
    fills: Sequence[Fill] = ()

    @classmethod
    def of(cls, found: ReplayRun | tuple[Sequence[date], Sequence[float]]) -> ReplayRun:
        """What a :data:`BacktestRunner` gave, with no fills when it named none."""
        return found if isinstance(found, ReplayRun) else cls(found[0], found[1])


#: Runs a backtest: ``(strategies, weights, start book, first day, day,
#: the book's currency)`` to a :class:`ReplayRun` (or its dates and curve
#: alone) in that currency, or the reason it cannot.
BacktestRunner = Callable[
    [Sequence[Any], Sequence[float], Book, date, date, str | None],
    "ReplayRun | tuple[Sequence[date], Sequence[float]] | str",
]


class BacktestReplay:
    """:class:`ReplayBook` by a backtest of the frozen strategy versions,
    from the portfolio's book on its first live day through the session.
    The backtest is rerun from the first live day each time, so the
    returns of every session come from one run. A run is kept, so the
    gap's split (:mod:`stonks.production.live.gap_sessions`) reads the same
    one. It is kept in the portfolio's currency, as the real book is."""

    def __init__(self, load: StrategyLoader, run: BacktestRunner) -> None:
        self._load = load
        self._run = run
        self._runs: dict[tuple[str, date, date], ReplayRun] = {}

    def returns(
        self, state: SqliteState, portfolio_id: str, first_day: date, day: date
    ) -> Mapping[date, float] | str:
        run = self.run(state, portfolio_id, first_day, day)
        return run if isinstance(run, str) else session_returns(run.dates, run.curve)

    def run(
        self, state: SqliteState, portfolio_id: str, first_day: date, day: date
    ) -> ReplayRun | str:
        """The whole replay through ``day``, or the reason there is none."""
        key = (portfolio_id, first_day, day)
        if (kept := self._runs.get(key)) is not None:
            return kept
        found = self._replay(state, portfolio_id, first_day, day)
        if not isinstance(found, str):  # what kept it from running may be put right
            self._runs[key] = found
        return found

    def _replay(
        self, state: SqliteState, portfolio_id: str, first_day: date, day: date
    ) -> ReplayRun | str:
        expectations = frozen_expectations(state, portfolio_id)
        if not expectations or not expectations[0].strategies:
            return NO_EXPECTATION
        if day <= first_day:
            return ReplayRun((), ())
        book = start_book(state, portfolio_id, first_day)
        if book is None:
            return NO_START_BOOK
        frozen = expectations[0].strategies
        strategies = [self._load(s) for s in frozen]
        rows = state.sql("SELECT base_currency FROM portfolios WHERE id = ?", [portfolio_id])
        currency = str(rows[0]["base_currency"]) if rows and rows[0]["base_currency"] else None
        weights = [s.weight for s in frozen]
        found = self._run(strategies, weights, book, first_day, day, currency)
        return found if isinstance(found, str) else ReplayRun.of(found)


def session_returns(dates: Sequence[date], curve: Sequence[float]) -> dict[date, float]:
    """The return into each date of an equity curve after its first."""
    out: dict[date, float] = {}
    for i in range(1, min(len(dates), len(curve))):
        before = float(curve[i - 1])
        if before > 0:
            d = dates[i]
            out[d.date() if isinstance(d, datetime) else d] = float(curve[i]) / before - 1.0
    return out


#: A broker over a book, for the names and the first and last day of a run.
BrokerOf = Callable[[Book, Sequence[str], date, date], Any]


def lake_backtest_runner(
    lake: Any,
    universe: Sequence[str] | Callable[[date, date], Sequence[str]],
    *,
    make_broker: BrokerOf | None = None,
    options: Mapping[str, Any] | None = None,
) -> BacktestRunner:
    """The production :class:`BacktestRunner`: the lab's ``Backtester``
    with a simulated broker that starts from the portfolio's own book, in
    the portfolio's currency. A holding with no exchange rate on the first
    day would count as nothing and jump later, so the replay says why it
    has no return instead.
    ``universe`` is a list, or gives every name of a window's first and
    last day. ``make_broker`` builds the broker with the test's costs and
    fills for a window's names (default: none), ``options`` are the test's other
    ``BacktestConfig`` settings.

    A strategy without a list of its own ranks these names and its
    reference tickers, as in the lab, never the whole lake (P49)."""

    def run(
        strategies: Sequence[Any],
        weights: Sequence[float],
        book: Book,
        first_day: date,
        day: date,
        currency: str | None,
    ) -> ReplayRun | str:
        from stonks.backtest.engine import BacktestConfig, Backtester
        from stonks.backtest.simulated_broker import SimulatedBroker
        from stonks.fx.account import load_account_money
        from stonks.strategies.base import strategy_data_tickers

        holds = [t for t, q in book.positions.items() if q]
        fx = load_account_money(lake, holds, currency=currency, end=day).at_close(first_day)
        if fx is not None and fx.missing:
            return NO_START_RATE

        members = universe(first_day, day) if callable(universe) else universe
        names = sorted({*members, *book.positions})
        read = [t for s in strategies for t in strategy_data_tickers(s)]
        config = BacktestConfig(
            start=datetime.combine(first_day, time.min),
            end=datetime.combine(day, time.max),
            universe=names,
            strategy_weights=list(weights) if len(strategies) > 1 else None,
            listed_tickers=(*names, *read),
            account_currency=currency,
            **(options or {}),
        )
        held = Book(cash=book.cash, positions=dict(book.positions))
        broker = (
            SimulatedBroker(held)
            if make_broker is None
            else make_broker(held, names, first_day, day)
        )
        report = Backtester(list(strategies), broker, lake, config).run()
        return ReplayRun(report.equity_dates, report.equity_curve, tuple(broker.fills))

    return run
