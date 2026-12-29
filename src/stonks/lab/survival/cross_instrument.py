"""Cross-instrument consistency test (BL-19, after Kaufman and Carver).

An edge that lives in one ticker is a story about that ticker, not a
strategy. This test backtests the tuned params on each ticker alone over
the validation window: every universe ticker, plus held-out tickers of the
same asset class(es) as the universe (``held_out`` names them;
``held_out_auto`` picks that many more from the lake, see below). Each run
rebuilds and fits the strategy with the tuned params on a one-ticker
dataset; a strategy with a ``ticker`` parameter (single-ticker strategies)
gets that parameter set to the ticker under test.

Held-out tickers are votes like any other, so :func:`pick_held_out` picks
names the strategy could have traded instead of the universe's:

- the asset class and the exchange suffix of a universe ticker;
- enough bars before the validation window for the strategy's warm-up, and
  a bar in the window's first days;
- of those, the names whose median traded value before the window is
  closest to that of the universe on the same exchange. Equal distances
  (and lakes without volumes) are settled by a draw seeded with the
  universe and the window, never by the alphabet.

Nothing later in the window steers the pick (P12): a name that is delisted
inside it stays a candidate, so the pick does not keep survivors only. The
same run always picks the same names, and the report's notes list them.

Per ticker, P&L is the sum of its round trips' P&L (open lots marked at
the last close) and expectancy is the mean P&L per round trip. It passes
when:

- at least ``min_positive_share`` of the tickers have a positive
  validation expectancy (a ticker with no trade has none);
- the total P&L is positive and no ticker holds more than
  ``max_pnl_share`` of it.

Fewer than ``min_tickers`` tickers fails for insufficient data (RS-24):
there is nothing to be consistent across, and a pass would let every
single-ticker strategy skip the P4 check. The ``promotion`` preset sets
``held_out_auto`` to ``min_tickers``, so every universe is also judged on
names it was not tuned on, and a single ticker has enough of them. With
enough tickers but no trade in any of them the test also fails for
insufficient data.

The per-ticker backtests run on the lab process pool (``lab.parallel``
via ``_reruns``); nothing is random, so the report does not depend on
``max_workers``.
"""

from __future__ import annotations

<<<<<<< HEAD
import dataclasses
=======
import hashlib
import math
from collections.abc import Collection, Sequence
from datetime import timedelta
>>>>>>> origin/main
from typing import Any

import numpy as np
import pandas as pd
from pydantic import BaseModel, ConfigDict, Field

from stonks.backtest.tax_facts import with_tax_facts
from stonks.core.protocols import Strategy, SurvivalReport
from stonks.core.timeutil import day_start
from stonks.lab.dataset import embargo_calendar_days
from stonks.lab.survival._reruns import Rerun, RerunResult, run_reruns
from stonks.logging import get_logger
from stonks.strategies.base import strategy_metadata

_log = get_logger("stonks.lab.survival.cross_instrument")

_DEFAULT_ASSET_CLASS = "equity"
#: Fewest bars before the validation window a held-out name needs, and the
#: least its traded value is measured on (about a month of daily bars).
_MIN_HISTORY_BARS = 20
#: A held-out name must have a bar this early in the validation window.
_OPENING_BARS = 5


class CrossInstrumentOptions(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    min_positive_share: float = Field(
        default=0.6,
        ge=0.5,
        le=0.8,
        description="Share of tickers that must make money per trade on average.",
    )
    max_pnl_share: float = Field(
        default=0.5,
        gt=0.0,
        le=1.0,
        description="Largest share of the total profit one ticker may hold.",
    )
    min_tickers: int = Field(
        default=3, ge=2, description="Fewest tickers to judge. Fewer fails for lack of data."
    )
    #: Extra tickers to test; any outside the universe's asset classes are
    #: dropped (and named in the notes).
    held_out: list[str] = Field(
        default_factory=list,
        description="Extra tickers to test that the strategy was not tuned on. Tickers of other asset classes are dropped.",
    )
    #: How many more tickers to pick from the lake (see :func:`pick_held_out`).
    held_out_auto: int = Field(
        default=0,
        ge=0,
        description="How many more tickers of the same asset class to pick from the stored data.",
    )
    #: Worker processes; ``None`` means ``lab.parallel.default_max_workers()``.
    max_workers: int | None = Field(default=None, ge=1)


class CrossInstrumentTest:
    id = "cross_instrument"
    Options = CrossInstrumentOptions

    def __init__(self, options: CrossInstrumentOptions | None = None, **overrides: Any) -> None:
        base = options or CrossInstrumentOptions()
        self.options = (
            CrossInstrumentOptions.model_validate({**base.model_dump(), **overrides})
            if overrides
            else base
        )

    @classmethod
    def build(cls, options: CrossInstrumentOptions) -> CrossInstrumentTest:
        return cls(options)

    def run(self, strategy: Strategy, context: Any) -> SurvivalReport:
        opts = self.options
        universe = list(context.universe)
        held_out, dropped = self._held_out(strategy, context, universe)
        tickers = universe + held_out
        notes: list[str] = []
        if held_out:
            notes.append(f"held out: {', '.join(held_out)}")
        if dropped:
            notes.append(f"dropped (other asset class): {', '.join(dropped)}")
        found = sum(t not in opts.held_out for t in held_out)
        if found < opts.held_out_auto:
            notes.append(f"only {found} of {opts.held_out_auto} comparable tickers found")
        metrics: dict[str, float] = {
            "n_tickers": float(len(tickers)),
            "n_held_out": float(len(held_out)),
        }
        if len(tickers) < opts.min_tickers:
            notes.insert(0, f"insufficient data: {len(tickers)} tickers, {opts.min_tickers} needed")
            return SurvivalReport(self.id, False, metrics, "; ".join(notes))

        _log.info("cross_instrument.start", tickers=len(tickers), held_out=len(held_out))
        base_params = dict(getattr(strategy, "params", None) or {})
        has_ticker = any(s.name == "ticker" for s in type(strategy).parameter_spec())
        reruns = [
            Rerun(
                params={**base_params, "ticker": t} if has_ticker else base_params,
                universe=(t,),
            )
            for t in tickers
        ]
        results = run_reruns(
            strategy,
            _with_market_taxes(context, held_out),
            reruns,
            max_workers=opts.max_workers,
            log_prefix="cross_instrument",
        )
        failed = [t for t, r in zip(tickers, results, strict=True) if not r.ok]
        if failed:
            notes.append(f"backtest failed (counted as no edge): {', '.join(failed)}")
        by_ticker: dict[str, RerunResult] = dict(zip(tickers, results, strict=True))
        n_trips = sum(r.n_round_trips for r in results if r.ok)
        metrics["n_round_trips"] = float(n_trips)
        if n_trips == 0:
            notes.insert(0, "insufficient data: no trades on any ticker in the validation window")
            return SurvivalReport(self.id, False, metrics, "; ".join(notes))

        positive = [
            t for t, r in by_ticker.items() if r.ok and r.n_round_trips and r.expectancy > 0
        ]
        positive_share = len(positive) / len(tickers)
        pnl = {t: (r.pnl if r.ok else 0.0) for t, r in by_ticker.items()}
        total = sum(pnl.values())
        top = max(pnl, key=lambda t: pnl[t])
        metrics["positive_share"] = positive_share
        metrics["total_pnl"] = total

        failures: list[str] = []
        if positive_share < opts.min_positive_share:
            failures.append(
                f"{len(positive)}/{len(tickers)} tickers with positive expectancy "
                f"({positive_share:.2f} < {opts.min_positive_share})"
            )
        if total <= 0:
            failures.append(f"total P&L {total:.2f} is not positive")
        else:
            share = pnl[top] / total
            metrics["max_pnl_share"] = share
            if share > opts.max_pnl_share:
                failures.append(
                    f"{top} holds {share:.0%} of total P&L (> {opts.max_pnl_share:.0%})"
                )
        notes.insert(0, "; ".join(failures) if failures else "edge holds across tickers")
        return SurvivalReport(self.id, not failures, metrics, "; ".join(notes))

    def _held_out(
        self, strategy: Strategy, context: Any, universe: list[str]
    ) -> tuple[list[str], list[str]]:
        """``(kept, dropped)`` held-out tickers (see module doc)."""
        opts = self.options
        explicit = [t for t in dict.fromkeys(opts.held_out) if t not in universe]
        if not explicit and opts.held_out_auto == 0:
            return [], []
        lake = context.lake
        classes = _asset_classes(lake, universe + explicit)
        wanted = {classes[t] for t in universe}
        kept = [t for t in explicit if classes[t] in wanted]
        dropped = [t for t in explicit if classes[t] not in wanted]
        if opts.held_out_auto:
            kept += pick_held_out(
                strategy,
                context,
                universe,
                classes=wanted,
                n=opts.held_out_auto,
                exclude=explicit,
            )
        return kept, dropped


<<<<<<< HEAD
def _with_market_taxes(context: Any, tickers: list[str]) -> Any:
    """``context`` with the market taxes of the held-out tickers too, which
    the run did not look up."""
    costs = getattr(context, "costs", None)
    if costs is None or not tickers:
        return context
    start, end = context.val_window
    taxed = with_tax_facts(costs, context.lake, tickers, start=start, end=end)
    return context if taxed is costs else dataclasses.replace(context, costs=taxed)
=======
def pick_held_out(
    strategy: Any,
    context: Any,
    universe: Sequence[str],
    *,
    classes: Collection[str],
    n: int,
    exclude: Collection[str] = (),
) -> list[str]:
    """Up to ``n`` tickers of the lake that trade like ``universe`` and are
    not in it or in ``exclude`` (see the module doc), the closest first."""
    interval = context.interval
    opening = context.val_window[0]
    needed = max(strategy_metadata(strategy).required_history_bars, _MIN_HISTORY_BARS)
    # twice the calendar time those bars take, so a name with holes still counts
    since = opening - timedelta(days=2 * embargo_calendar_days(needed, interval))
    until = opening + timedelta(days=embargo_calendar_days(_OPENING_BARS, interval))
    frame: pd.DataFrame = context.lake.sql(
        """
        WITH names AS (
            SELECT i.id
              FROM instruments i
             WHERE COALESCE(i.asset_class, ?) = ANY(?)
               AND CASE WHEN contains(i.id, '.')
                        THEN string_split(i.id, '.')[-1] ELSE '' END = ANY(?)
               AND NOT (i.id = ANY(?))
            UNION
            SELECT unnest(?)
        )
        SELECT b.ticker,
               COUNT(*) FILTER (WHERE b.timestamp < ?) AS history,
               COUNT(*) FILTER (WHERE b.timestamp >= ?) AS opening,
               MEDIAN(b.close * b.volume) FILTER (WHERE b.timestamp < ?) AS traded
          FROM bars b JOIN names ON names.id = b.ticker
         WHERE b.interval = ? AND b.timestamp >= ? AND b.timestamp < ?
         GROUP BY b.ticker
        """,
        [
            _DEFAULT_ASSET_CLASS,
            sorted(classes),
            sorted({_exchange_suffix(t) for t in universe}),
            list(exclude),
            list(universe),
            *[day_start(opening)] * 3,
            interval.code,
            day_start(since),
            day_start(until),
        ],
    )
    names: list[dict[str, Any]] = frame.to_dict("records")
    own = set(universe)
    traded: dict[str, list[float]] = {}
    for row in names:
        if row["ticker"] in own and row["traded"] > 0:  # NaN, no value, fails this too
            traded.setdefault(_exchange_suffix(row["ticker"]), []).append(row["traded"])
    seed = "|".join([str(opening), *sorted(universe)])
    ranked: list[tuple[float, str, str]] = []
    for row in names:
        ticker = row["ticker"]
        if ticker in own or row["history"] < needed or row["opening"] == 0:
            continue
        reference = traded.get(_exchange_suffix(ticker))
        distance = math.inf  # no volume to compare: after every name that has one
        if reference and row["traded"] > 0:
            distance = abs(math.log(row["traded"] / float(np.median(reference))))
        draw = hashlib.sha256(f"{seed}|{ticker}".encode()).hexdigest()
        ranked.append((distance, draw, ticker))
    return [ticker for _, _, ticker in sorted(ranked)[:n]]


def _exchange_suffix(ticker: str) -> str:
    """``US`` for ``AAPL.US``, empty for a ticker without a suffix."""
    return ticker.rpartition(".")[2] if "." in ticker else ""
>>>>>>> origin/main


def _asset_classes(lake: Any, tickers: list[str]) -> dict[str, str]:
    """Asset class per ticker; a missing instrument row or NULL is equity
    (the engine's convention)."""
    frame: pd.DataFrame = lake.sql(
        "SELECT id, asset_class FROM instruments WHERE id = ANY(?)", [tickers]
    )
    found = {
        row.id: row.asset_class or _DEFAULT_ASSET_CLASS for row in frame.itertuples(index=False)
    }
    return {t: found.get(t, _DEFAULT_ASSET_CLASS) for t in tickers}
