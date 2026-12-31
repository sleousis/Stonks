"""Why a backtest traded nothing (REQ-LAB-RUN-20, REQ-LAB-RUN-21).

A backtest that fills no order still finishes. Without a word it reads
as a strategy that found nothing worth buying, when the cause is often
the setup: a model never fitted, names outside the universe, bars of an
interval the lake lacks, an empty data table. :func:`explain_no_trades`
names the first cause it can prove, in this order:

1. ``not_fitted``: the strategy is a model (``is_fitted`` is False).
2. ``outside_universe``: it trades only fixed names
   (``traded_tickers()``) and none is in the universe.
3. ``no_bars``: the names it trades have no bars of the interval it reads
   (its own ``interval`` when it has one) up to the end.
4. ``short_history``: no name has ``required_history_bars`` bars by the end.
5. ``missing_data``: a table it reads (``data_tables``) holds no rows.
6. the strategy's own ``no_signal_reason`` hook (``no_earnings``,
   ``earnings_unranked``).
7. ``no_signals``, ``no_orders`` or ``no_fills``, from what the engine
   counted (:class:`~stonks.backtest.engine.Activity`).

:func:`refusal` returns the first two, the causes known before any bar is
read, so a backtest can be refused before its job starts.

Each reason has a code, plain params and an English sentence. The console
translates the sentence by its code, so a new code needs a sentence here,
in the console's ``no-trades.ts`` and its Greek text.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Literal, get_args

from stonks.core.interval import Interval
from stonks.logging import get_logger

__all__ = [
    "NO_TRADE_MESSAGES",
    "NoTradeCode",
    "NoTradeReason",
    "explain_no_trades",
    "refusal",
    "required_history",
    "strategy_interval",
    "traded_tickers",
]

_log = get_logger("stonks.backtest.no_trades")

NoTradeCode = Literal[
    "not_fitted",
    "outside_universe",
    "no_bars",
    "short_history",
    "missing_data",
    "no_earnings",
    "earnings_unranked",
    "no_signals",
    "no_orders",
    "no_fills",
]

#: The English sentence of each code. The console keeps the same texts
#: (``web/src/app/shared/lab-results/no-trades.ts``) with their Greek.
NO_TRADE_MESSAGES: Mapping[NoTradeCode, str] = {
    "not_fitted": (
        "{strategy} is a model that learns from data, and it was never fitted, so it "
        "holds nothing. Run it in the lab, which fits it on the training window, or "
        "backtest a version put on trial."
    ),
    "outside_universe": (
        "{strategy} trades only {tickers}, and none of them is in this backtest's "
        "universe. Backtest it on those tickers."
    ),
    "no_bars": (
        "There are no {interval} bars for {tickers} up to {end}, so {strategy} had "
        "nothing to read. Update their data, or set the strategy's interval to one "
        "the data holds."
    ),
    "short_history": (
        "{strategy} needs {required} bars of history, and the most any name had by "
        "{end} was {available}."
    ),
    "missing_data": "{strategy} reads the {table} table, and it holds no rows. Fill it first.",
    "no_earnings": (
        "The earnings calendar has no reports of these companies with an actual and an "
        "estimated EPS between {start} and {end}. Refresh the calendars first."
    ),
    "earnings_unranked": (
        "The earnings calendar has {reports} reports of these companies between {start} "
        "and {end}, and {ranked} of them could be ranked. A report needs {prior} earlier "
        "reports of its company and {peers} peer reports in the {peer_days} days before it."
    ),
    "no_signals": (
        "{strategy} gave no buy signal on any of the {days} days for the {names} names "
        "it was asked about."
    ),
    "no_orders": "{strategy} gave signals on {signal_days} days, but its rules placed no order.",
    "no_fills": (
        "{strategy} placed {orders} orders, and none of them filled. The bar after "
        "the order may have been missing or had no volume."
    ),
}

#: Names listed in a reason before it says "and N more".
_SHOWN = 5
_TABLE = re.compile(r"^[a-z_][a-z0-9_]*$")


@dataclass(frozen=True)
class NoTradeReason:
    code: NoTradeCode
    params: dict[str, str | int] = field(default_factory=dict)

    @property
    def message(self) -> str:
        return NO_TRADE_MESSAGES[self.code].format(**self.params)

    def view(self) -> dict[str, Any]:
        """The API shape: code, params and the English sentence."""
        return {"code": self.code, "params": dict(self.params), "message": self.message}


def names(tickers: Sequence[str]) -> str:
    """Up to five names, then "and N more"."""
    shown = ", ".join(tickers[:_SHOWN])
    extra = len(tickers) - _SHOWN
    return f"{shown} and {extra} more" if extra > 0 else shown


def strategy_name(strategy: Any) -> str:
    return str(getattr(strategy, "id", "") or type(strategy).__name__)


def _layers(strategy: Any) -> list[Any]:
    """``strategy`` and the strategies it wraps (``_inner``), outermost first."""
    out = [strategy]
    while (inner := getattr(out[-1], "_inner", None)) is not None and len(out) < 10:
        out.append(inner)
    return out


def traded_tickers(strategy: Any) -> tuple[str, ...]:
    """The fixed names ``strategy`` (or the strategy it wraps) can trade
    (``traded_tickers()``), empty when it trades whatever the universe holds."""
    for layer in _layers(strategy):
        fn = getattr(layer, "traded_tickers", None)
        if not callable(fn):
            continue
        try:
            listed: Any = fn()
            tickers = tuple(dict.fromkeys(str(t) for t in listed if t))
        except TypeError:  # called on a class: the hook needs bound params
            continue
        if tickers:
            return tickers
    return ()


def _unfitted(strategy: Any) -> bool:
    return any(getattr(layer, "is_fitted", None) is False for layer in _layers(strategy))


def refusal(strategy: Any, universe: Sequence[str]) -> NoTradeReason | None:
    """A reason the backtest of ``strategy`` on ``universe`` (every name
    it may hold over the window) can never trade, known before any bar."""
    name = strategy_name(strategy)
    if _unfitted(strategy):
        return NoTradeReason("not_fitted", {"strategy": name})
    fixed = traded_tickers(strategy)
    if fixed and universe and not set(fixed) & set(universe):
        return NoTradeReason("outside_universe", {"strategy": name, "tickers": names(fixed)})
    return None


def strategy_interval(strategy: Any, interval: Interval) -> Interval:
    """The bars ``strategy`` reads: its own interval, else the run's."""
    own = getattr(strategy, "interval", None)
    return own if isinstance(own, Interval) else interval


def required_history(strategy: Any) -> int:
    """The bars ``strategy`` needs before it can act, 0 when it names none."""
    value = getattr(strategy, "required_history_bars", 0)
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _empty_table(lake: Any, table: str) -> bool:
    """Whether ``table`` holds no rows (False when it can't be read)."""
    if not _TABLE.match(table):
        return False
    try:
        frame = lake.sql(f"SELECT COUNT(*) AS n FROM (SELECT 1 FROM {table} LIMIT 1)")
    except Exception as exc:  # a lake without the table, or a stand-in
        _log.debug("no_trades.table_unreadable", table=table, error=str(exc))
        return False
    return int(frame["n"].iloc[0]) == 0


def _data_reason(
    strategy: Any,
    lake: Any,
    traded: list[str],
    interval: Interval,
    start: date,
    end: date,
) -> NoTradeReason | None:
    name = strategy_name(strategy)
    reads = strategy_interval(strategy, interval)
    cov = lake.bar_coverage(traded, reads, start, end)
    if cov.empty:
        return NoTradeReason(
            "no_bars",
            {
                "strategy": name,
                "interval": reads.code,
                "tickers": names(traded),
                "end": end.isoformat(),
            },
        )
    required = required_history(strategy)
    available = int((cov["n_window"] + cov["n_before"]).max())
    if required > 0 and available < required:
        return NoTradeReason(
            "short_history",
            {
                "strategy": name,
                "required": required,
                "available": available,
                "end": end.isoformat(),
            },
        )
    for table in getattr(strategy, "data_tables", ()) or ():
        if _empty_table(lake, str(table)):
            return NoTradeReason("missing_data", {"strategy": name, "table": str(table)})
    hook = getattr(strategy, "no_signal_reason", None)
    if callable(hook):
        found: Any = hook(lake, traded, start, end)
        if found is not None:
            code, params = found
            if code in get_args(NoTradeCode):
                return NoTradeReason(code, {"strategy": name, **params})
    return None


def explain_no_trades(
    strategy: Any,
    *,
    lake: Any,
    universe: Sequence[str],
    interval: Interval,
    start: date,
    end: date,
    activity: Any,
) -> NoTradeReason:
    """Why the backtest of ``strategy`` on ``universe`` filled no order
    (module doc). ``activity`` is the engine's count of decisions,
    signals and orders."""
    name = strategy_name(strategy)
    early = refusal(strategy, universe)
    if early is not None:
        return early
    if activity.signals == 0:
        fixed = traded_tickers(strategy)
        traded = [t for t in fixed if t in set(universe)] if fixed else list(universe)
        try:
            found = _data_reason(strategy, lake, traded, interval, start, end)
        except Exception as exc:  # a finished backtest never fails over its reason
            _log.warning("no_trades.data_check_failed", error=str(exc))
            found = None
        if found is not None:
            return found
        return NoTradeReason(
            "no_signals", {"strategy": name, "days": activity.decisions, "names": len(traded)}
        )
    if activity.orders == 0:
        return NoTradeReason("no_orders", {"strategy": name, "signal_days": activity.signal_days})
    return NoTradeReason("no_fills", {"strategy": name, "orders": activity.orders})
