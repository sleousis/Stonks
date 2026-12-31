"""Shared plumbing for cross-sectional (universe-ranking) strategies.

The engine and the ranker ask ``estimate_return`` one ticker at a time,
but a cross-sectional rule (top decile, top 20%) needs the whole universe
at once. :class:`CrossSectionMemo` computes the cross section on the first
ask of a ``(lake, as_of)`` and answers the rest from memory, so every
ticker gets the same, order-independent answer and ``decide`` (which may
run on a fresh instance in production) only needs the picks.

The universe is the strategy's ``universe`` param (comma-separated
tickers) or, when that is empty, every ticker with daily bars in the lake
whose asset class (when known) the strategy applies to.

:class:`_CrossSectionStrategy` holds that much. A strategy that trades at the
end of a month in ``rebalance_months`` is a :class:`_MonthEndStrategy`: it
ranks the universe on that session (the anchor) and answers the same until
the next one. A portfolio that sizes from the scores and never asks
``decide`` then keeps the strategy's rhythm too.
"""

from __future__ import annotations

import weakref
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from datetime import date, datetime, time
from typing import Any

from stonks.core.interval import Interval
from stonks.core.params import ParameterSpec
from stonks.core.types import Order, Portfolio
from stonks.features.rhythm import is_month_end_due, last_month_end
from stonks.logging import get_logger
from stonks.portfolio.base import ConstructionInput, PortfolioConstructor, get_constructor
from stonks.portfolio.orders import orders_from_targets
from stonks.store.pit import PointInTimeLake
from stonks.strategies._common import (
    DayMemo,
    LakeBarCaches,
    as_datetime,
    decision_interval,
    is_fresh,
    memo_scope,
    visible_cutoff,
)
from stonks.strategies.base import BaseStrategy

_log = get_logger("stonks.strategies.cross_section")

EVERY_MONTH = ",".join(str(m) for m in range(1, 13))
#: No month has more sessions.
MOST_SESSIONS_PER_MONTH = 23
#: The ``rebalance_months`` a strategy offers unless it has a list of its own.
REBALANCE_MONTHS = (EVERY_MONTH, "3,6,9,12", "2,5,8,11", "1,4,7,10", "6,12", "12")


def session_cutoff(as_of: Any) -> tuple[date, datetime]:
    """``as_of``'s calendar day and the decision time to hand the bar
    cache. The cache's "as of" readers show only daily bars complete at that
    decision (``strategies._common.visible_cutoff``, RS-03): the day's own
    bar at a daily decision, the previous session's mid-session."""
    at = as_datetime(as_of)
    return at.date(), at


def parse_universe(spec: str) -> list[str]:
    return list(dict.fromkeys(t.strip() for t in spec.split(",") if t.strip()))


def lake_universe(lake: Any, asset_classes: Iterable[str]) -> list[str]:
    """Tickers with daily bars in ``lake``, minus those whose known asset
    class is outside ``asset_classes`` (unknown classes are kept)."""
    reader: Any = getattr(lake, "bar_tickers", None)
    if callable(reader):  # a typed read, so a point-in-time lake allows it (BL-49)
        names: Any = reader(Interval.DAY_1)
        tickers = [str(t) for t in names]
    else:
        rows = lake.sql(
            "SELECT DISTINCT ticker FROM bars WHERE interval = ? ORDER BY ticker",
            [Interval.DAY_1.code],
        )
        tickers = [str(t) for t in rows["ticker"]]
    known = lake.get_asset_classes(tickers) if tickers else {}
    allowed = set(asset_classes)
    return [t for t in tickers if t not in known or known[t] in allowed]


class CrossSectionMemo:
    """Per-instance memo of one cross section per ``(lake, as_of day)``.
    ``day`` may be any key that sorts by day.

    Keeps only the latest day per lake (backtests move forward), or the days
    a wrapper replays (:class:`~stonks.strategies._common.DayMemo`), and
    holds lakes weakly, so the lab's permuted lakes never share results."""

    def __init__(self) -> None:
        self._by_lake: weakref.WeakKeyDictionary[Any, dict[str, Any]] = weakref.WeakKeyDictionary()

    def get(self, lake: Any, day: Any, compute: Callable[[], Any]) -> Any:
        try:
            slot = self._by_lake.setdefault(lake, {})
        except TypeError:  # a lake that can't be weakly referenced
            return compute()
        if "days" not in slot:
            slot["days"] = DayMemo()
        return slot["days"].get(day, compute)

    def universe(self, lake: Any, compute: Callable[[], list[str]]) -> list[str]:
        try:
            slot = self._by_lake.setdefault(lake, {})
        except TypeError:
            return compute()
        if "universe" not in slot:
            slot["universe"] = compute()
        return slot["universe"]


def orders_from_constructor(
    constructor: PortfolioConstructor,
    inp: ConstructionInput,
    *,
    strategy_id: str,
    buffer_fraction: float = 0.0,
    allow_short: bool = False,
    only: Collection[str] | None = None,
) -> list[Order]:
    """Size ``inp`` with ``constructor`` and diff the target book into
    orders (sells first; buys never spend more than cash plus proceeds).
    ``allow_short`` diffs signed targets (roadmap 16.3). ``only`` are the
    names that may be held (default: all of them): the others are sized with
    the rest and then left out, so their share stays in cash."""
    book = constructor.target_weights(inp)
    if book.meta.get("unfunded"):
        _log.info("strategy.unfunded", strategy_id=strategy_id, tickers=book.meta["unfunded"])
    return orders_from_targets(
        {t: w for t, w in book.weights.items() if only is None or t in only},
        inp.portfolio,
        inp.prices,
        buffer_fraction=buffer_fraction,
        as_of=inp.as_of,
        strategy_id=strategy_id,
        allow_short=allow_short,
    )


def equal_weight_orders(
    strategy_id: str,
    names: Iterable[str],
    portfolio: Portfolio,
    prices: Mapping[str, float],
    day: date,
) -> list[Order]:
    """Rebalance the book to an equal weight in each of ``names``."""
    signals = dict.fromkeys(names, 1.0)
    inp = ConstructionInput(
        signals={strategy_id: signals}, portfolio=portfolio, prices=prices, as_of=day
    )
    constructor = get_constructor("equal_weight_top_n", n=max(1, len(signals)))
    return orders_from_constructor(constructor, inp, strategy_id=strategy_id)


def universe_spec(empty: str = "the lake's") -> ParameterSpec:
    return ParameterSpec(
        name="universe",
        kind="categorical",
        default="",
        bounds=None,
        tunable=False,
        description=f"Comma-separated tickers ranked together; empty = {empty}.",
    )


def rebalance_months_spec(
    default: str = EVERY_MONTH,
    choices: Sequence[str] = REBALANCE_MONTHS,
    description: str = "Months whose last session rebalances the book.",
) -> ParameterSpec:
    return ParameterSpec(
        name="rebalance_months",
        kind="categorical",
        default=default,
        bounds=list(choices),
        tunable=False,
        description=description,
    )


def bars_since_anchor(months: str) -> int:
    """The most daily bars between a rebalance session of ``months`` and a
    decision that still holds its ranking. The ranking needs its history
    before that session, so a test needs this many bars more before it starts."""
    due = sorted({int(m) for m in months.split(",")})
    gaps = [b - a for a, b in zip(due, [*due[1:], due[0] + 12], strict=True)]
    return MOST_SESSIONS_PER_MONTH * max(gaps)


class _CrossSectionStrategy(BaseStrategy):
    """A strategy that ranks its ``universe`` param or the lake's names."""

    def __init__(self, params: Any) -> None:
        super().__init__(params)
        self._bar_caches = LakeBarCaches()
        self._memo = CrossSectionMemo()

    def _universe(self, lake: Any) -> list[str]:
        explicit = parse_universe(str(self.params["universe"]))
        return explicit or self._memo.universe(lake, lambda: self._lake_names(lake))

    def _lake_names(self, lake: Any) -> list[str]:
        """The names ranked when the ``universe`` param is empty."""
        return lake_universe(lake, self.applicable_asset_classes)


class _MonthEndStrategy(_CrossSectionStrategy):
    """A cross section ranked on the last session of each month in
    ``rebalance_months`` and held until the next one (module doc).

    A subclass gives :meth:`score_universe`, and :meth:`_rebalance` when its
    book is not an equal weight in every pick."""

    @property
    def months(self) -> frozenset[int]:
        return frozenset(int(m) for m in str(self.params["rebalance_months"]).split(","))

    def _history_from(self, bars: int) -> int:
        """``required_history_bars`` of a ranking that reads ``bars``."""
        return bars + bars_since_anchor(str(self.params["rebalance_months"]))

    def anchor(self, as_of: Any, lake: Any = None) -> date:
        """The rebalance session the answer at ``as_of`` was ranked on. Never
        after a point-in-time ``lake``'s own decision, so a later ``as_of``
        asked by mistake reads no future."""
        day, _ = session_cutoff(as_of)
        if isinstance(lake, PointInTimeLake):
            day = min(day, lake.as_of.date())
        return last_month_end(day, self.months)

    def _at_anchor(self, as_of: Any, lake: Any, compute: Callable[[Any, Any], Any]) -> Any:
        """``compute(as_of, lake)`` as a daily decision on the anchor sees it,
        worked out once per anchor. During the anchor session itself its bar
        is not complete yet: the answer is then the one of ``as_of``, so the
        rebalance never trades the ranking of the period before."""
        anchor = self.anchor(as_of, lake)
        seen = visible_cutoff(as_of, Interval.DAY_1)
        if isinstance(lake, PointInTimeLake):
            seen = min(seen, lake.bar_cutoff(Interval.DAY_1))
        scope = memo_scope(lake)
        if seen.date() < anchor:
            return self._memo.get(scope, (anchor, False), lambda: compute(as_of, lake))

        def closed() -> Any:
            at, view = datetime.combine(anchor, time()), lake
            if isinstance(lake, PointInTimeLake):
                view = lake.pit_session.at(
                    at,
                    decision_interval=Interval.DAY_1,
                    listed=lake.listed,
                    traded=lake.traded,
                )
            with decision_interval(Interval.DAY_1):
                return compute(at, view)

        return self._memo.get(scope, (anchor, True), closed)

    def score_universe(self, tickers: Sequence[str], as_of: Any, lake: Any) -> dict[str, float]:
        """``{ticker: score}`` of the names held from ``tickers``, ranked at
        ``as_of``."""
        raise NotImplementedError

    def _scores(self, as_of: Any, lake: Any) -> Mapping[str, float]:
        """The scores of the names held at ``as_of``, ranked at its anchor."""
        return self._at_anchor(
            as_of, lake, lambda at, view: self.score_universe(self._universe(view), at, view)
        )

    def estimate_return(self, ticker: str, as_of: Any, lake: Any) -> float | None:
        if lake is None:
            return None
        score = self._scores(as_of, lake).get(ticker)
        # a name may stop trading between two rebalances (REQ-STRAT-CAT-21)
        if score is None or not is_fresh(self._bar_caches.for_lake(lake), ticker, as_of):
            return None
        return score

    def decide(
        self,
        my_picks: Sequence[tuple[float, str]],
        portfolio: Portfolio,
        prices: Mapping[str, float],
        as_of: Any,
    ) -> list[Order]:
        day, _ = session_cutoff(as_of)
        if not is_month_end_due(day, self.months, portfolio.last_decided):
            return []
        return self._rebalance(my_picks, portfolio, prices, day)

    def _rebalance(
        self,
        my_picks: Sequence[tuple[float, str]],
        portfolio: Portfolio,
        prices: Mapping[str, float],
        day: date,
    ) -> list[Order]:
        names = [t for r, t in my_picks if r > 0]
        return equal_weight_orders(self.id, names, portfolio, prices, day)
