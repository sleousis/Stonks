"""FactorStrategy: trade any factor (roadmap 22.2).

The ``factor`` param names a library factor (``mom_12_1``, ``low_vol_60``,
``piotroski_f``, ...; see ``stonks factors list``) or holds a formula in the
expression language (``$close / Ref($close, 20) - 1``). It may also name a
saved ranking system (``rks_...``): the app writes the system's version out
whole when a test starts (:mod:`stonks.factors.ranking_ref`), so the strategy
keeps the factors and weights it was tested with (REQ-LEAD-RANK-6). On each
decision:

1. **Score.** The factor's value for every universe name, known at the
   decision (:meth:`~stonks.factors.base.Factor.values_at`: a daily decision
   sees its own bar, an intraday one only closed days, fundamentals from the
   day after their filing).
2. **Orient.** Multiply by the factor's ``direction``, so higher is better
   (a ``-1`` factor such as ``low_vol_60`` holds its lowest values).
3. **Top slice.** Keep the best ``top_pct`` of the scored names (at least
   one). Each kept name's ``estimate_return`` is its percentile rank in
   ``(0, 1]``; the rest get ``None``. With ``max_per_sector`` set, a sector
   holds at most that many names, by the sector known on the day, and the
   free places go to the next best names of other sectors
   (:mod:`stonks.factors.selection`, REQ-LEAD-RANK-14).
4. **Rebalance** equal weight on the last session of each month in
   ``rebalance_months`` (every month by default), holding in between.

**Separate sell rank** (REQ-LEAD-RANK-12). With ``sell_pct`` above
``top_pct`` the strategy still buys only names in the top ``top_pct``, but
:meth:`decide` keeps a held name until it falls out of the wider top
``sell_pct``. Names near the edge then stop being sold and bought back every
month. Only the top slice has an ``estimate_return``. A book that sizes from
the scores (several strategies in one portfolio) asks :meth:`band_scores`
for the names this strategy already holds there, so it keeps them too and
never buys one from the band. ``0`` (the default) sells a name as soon as
it leaves the top slice. A lab run with a gap shows turnover, cost and
return with and without it and counts both as trials
(:mod:`stonks.lab.survival.rank_gap`). ``stonks factors rank-gap`` is the
quick look from the shell.

It is a ranking strategy (``ranks_names``): ``explain`` gives each name's
rank among all scored names that day (``universe_rank`` of
``universe_size``, 1 is the best), so a follower without a broker gets
each rebalance as one alert with the rank of every name to buy and to sell
(REQ-LEAD-RANK-16).

A formula has no stated hypothesis of its own: write one in the lab trial
before you trust it (P1).

A named strategy that always holds one library factor (``low_vol_defensive``,
``seasonality``) subclasses this one and sets ``fixed_factor``: the ``factor``
param then leaves its spec and everything else is shared.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any, ClassVar

from stonks.core.params import ParameterSpec
from stonks.core.types import Order, Portfolio
from stonks.factors.base import Factor
from stonks.factors.expression import ExpressionError
from stonks.factors.groups import day_index, sector_labels
from stonks.factors.registry import resolve_factor
from stonks.factors.selection import select_top_capped
from stonks.features.momentum import is_quarter_rebalance_day
from stonks.portfolio.base import ConstructionInput, get_constructor
from stonks.strategies.base import BaseStrategy
from stonks.strategies.examples._cross_section import (
    CrossSectionMemo,
    lake_universe,
    orders_from_constructor,
    parse_universe,
    session_cutoff,
)

_MONTHLY = ",".join(str(m) for m in range(1, 13))
_REBALANCE_MONTHS = [_MONTHLY, "3,6,9,12", "2,5,8,11", "1,4,7,10", "6,12", "12"]
_EPS = 1e-9
#: Days of full rankings kept for ``explain``.
_RANK_DAYS_KEPT = 4


def select_top(values: Mapping[str, float], direction: int, top_pct: float) -> dict[str, float]:
    """The best ``top_pct`` of ``values`` (at least one) after orienting by
    ``direction``, each mapped to its percentile rank in ``(0, 1]`` among
    all scored names. Ties break by ticker."""
    if not values:
        return {}
    ordered = sorted(values, key=lambda t: (-direction * values[t], t))
    n = len(ordered)
    keep = max(1, math.ceil(top_pct * n - _EPS))
    return {t: (n - i) / n for i, t in enumerate(ordered[:keep])}


class FactorStrategy(BaseStrategy):
    id = "factor"
    title = "Factor portfolio"
    summary = "Holds the top slice of names ranked by a factor you pick, rebalanced each month."
    hypothesis = (
        "The chosen factor ranks next-month returns across the universe, for the "
        "reason its own hypothesis states (see stonks factors show). The top slice, "
        "rebalanced monthly, earns that premium net of costs. Fails when the "
        "factor's premium is arbitraged away or its regime turns."
    )
    alpha_family = "data_driven"
    premise = "none"
    label_horizon_bars = 21
    required_history_bars = 253
    applicable_asset_classes = ("equity", "crypto", "commodity", "bond")
    #: A library factor id a named subclass always holds; ``None`` reads the
    #: ``factor`` param.
    fixed_factor: ClassVar[str | None] = None
    #: Followers get each rebalance as one alert with ranks (REQ-LEAD-RANK-16).
    ranks_names: ClassVar[bool] = True
    #: Its runs are ranking backtests (up to 5,000 names on daily bars).
    ranks_universe: ClassVar[bool] = True

    def __init__(self, params: Any) -> None:
        super().__init__(params)
        name = self._factor_name()
        try:
            self._factor: Factor = resolve_factor(name)
        except (ExpressionError, ValueError) as exc:
            shown = name if len(name) <= 120 else f"{name[:120]}..."
            raise ValueError(f"factor {shown!r}: {exc}") from None
        if not 0.0 < float(self.params["top_pct"]) <= 1.0:
            raise ValueError("top_pct must be in (0, 1]")
        if not 0.0 <= float(self.params["sell_pct"]) <= 1.0:
            raise ValueError("sell_pct must be in [0, 1]")
        #: The names inside the sell band on the latest scored day, each
        #: with its percentile rank.
        self._band_names: tuple[Any, dict[str, float]] | None = None
        if int(self.params["max_per_sector"]) < 0:
            raise ValueError("max_per_sector must be 0 (no cap) or more")
        self.applicable_asset_classes = tuple(self._factor.asset_classes)  # type: ignore[assignment]
        self._memo = CrossSectionMemo()
        #: ``{day: {ticker: rank}}`` of every scored name, 1 the best.
        self._ranks: dict[Any, dict[str, int]] = {}

    def param_metadata(self) -> dict[str, int]:
        try:
            factor = resolve_factor(self._factor_name())
        except (ExpressionError, ValueError):
            return {}  # __init__ reports the bad factor
        return {"required_history_bars": factor.lookback_bars + 1}

    def _factor_name(self) -> str:
        return self.fixed_factor or str(self.params["factor"])

    @classmethod
    def parameter_spec(cls):
        specs = [
            ParameterSpec(
                name="factor",
                kind="categorical",
                default="mom_12_1",
                bounds=None,
                tunable=False,
                description="A library factor id, a formula in the expression language or one of "
                "your ranking systems (rks_...).",
            ),
            ParameterSpec(
                name="top_pct",
                kind="float",
                default=0.2,
                bounds=(0.05, 0.5),
                description="Fraction of the scored universe held.",
            ),
            ParameterSpec(
                name="sell_pct",
                kind="float",
                default=0.0,
                bounds=(0.0, 0.8),
                description="A held name is sold only once it falls out of this top fraction "
                "(the sell rank). 0 or a value under top_pct sells it as soon as it leaves "
                "the top slice.",
            ),
            ParameterSpec(
                name="max_per_sector",
                kind="int",
                default=0,
                bounds=(0, 100),
                tunable=False,
                description=(
                    "Most names held from one sector; the next best names of other "
                    "sectors fill the free places. 0 = no cap."
                ),
            ),
            ParameterSpec(
                name="rebalance_months",
                kind="categorical",
                default=_MONTHLY,
                bounds=_REBALANCE_MONTHS,
                tunable=False,
                description="Months whose last session rebalances the book.",
            ),
            ParameterSpec(
                name="universe",
                kind="categorical",
                default="",
                bounds=None,
                tunable=False,
                description="Comma-separated tickers ranked together; empty = the lake's.",
            ),
        ]
        if cls.fixed_factor:
            return [s for s in specs if s.name != "factor"]
        return specs

    @property
    def factor(self) -> Factor:
        return self._factor

    def without_rank_gap(self) -> FactorStrategy | None:
        """The same strategy that sells at its buy rank, ``None`` when it
        has no separate sell rank."""
        if self._band() <= float(self.params["top_pct"]):
            return None
        return type(self)({**dict(self.params), "sell_pct": 0.0})

    def band_scores(self, as_of: Any) -> dict[str, float]:
        """The percentile rank of each name inside the sell band on the day
        :meth:`estimate_return` last scored, empty for any other day."""
        day, _ = session_cutoff(as_of)
        if self._band_names is None or self._band_names[0] != day:
            return {}
        return dict(self._band_names[1])

    # ---- signals -----------------------------------------------------------------

    def _band(self) -> float:
        """The fraction a held name may fall to before it is sold."""
        return max(float(self.params["top_pct"]), float(self.params["sell_pct"]))

    def score_universe(self, tickers: Sequence[str], as_of: Any, lake: Any) -> dict[str, float]:
        """``{ticker: percentile}`` for the names held from ``tickers``. Also
        notes the names inside the sell band for :meth:`decide`."""
        names = list(dict.fromkeys(tickers))
        values = self._factor.values_at(lake, names, as_of)
        self._remember_ranks(as_of, values)
        top_pct = float(self.params["top_pct"])
        if self._band() > top_pct:
            day, _ = session_cutoff(as_of)
            band = select_top(values, self._factor.direction, self._band())
            self._band_names = (day, band)
        cap = int(self.params["max_per_sector"])
        if cap <= 0:
            return select_top(values, self._factor.direction, top_pct)
        day, _ = session_cutoff(as_of)
        labels = sector_labels(lake, list(values), day_index([day]))
        sectors = (
            {str(t): s for t, s in labels.iloc[0].items() if isinstance(s, str) and s}
            if not labels.empty
            else {}
        )
        return select_top_capped(values, self._factor.direction, top_pct, sectors, cap)

    def estimate_return(self, ticker: str, as_of: Any, lake: Any) -> float | None:
        if lake is None:
            return None
        day, _ = session_cutoff(as_of)

        def rank() -> tuple[dict[str, float], Any, dict[str, int]]:
            held = self.score_universe(self._universe(lake), as_of, lake)
            return held, self._band_names, self._ranks[day]

        # the band and the ranks go with the day asked about, also when a
        # wrapper asked about older days in between
        held, self._band_names, ranks = self._memo.get(lake, day, rank)
        if day not in self._ranks:
            self._keep_ranks(day, ranks)
        return held.get(ticker)

    def explain(self, ticker: str, as_of: Any, lake: Any) -> dict[str, Any]:
        """``universe_rank`` (1 is the best, ``None`` for a name with no
        value that day) and ``universe_size``, the names ranked."""
        day, _ = session_cutoff(as_of)
        if day not in self._ranks and lake is not None:
            self.estimate_return(ticker, as_of, lake)
        ranks = self._ranks.get(day, {})
        return {"universe_rank": ranks.get(ticker), "universe_size": len(ranks)}

    def _remember_ranks(self, as_of: Any, values: Mapping[str, float]) -> None:
        day, _ = session_cutoff(as_of)
        direction = self._factor.direction
        ordered = sorted(values, key=lambda t: (-direction * values[t], t))
        self._keep_ranks(day, {t: i + 1 for i, t in enumerate(ordered)})

    def _keep_ranks(self, day: Any, ranks: dict[str, int]) -> None:
        if len(self._ranks) >= _RANK_DAYS_KEPT:
            self._ranks.pop(next(iter(self._ranks)))
        self._ranks[day] = ranks

    def decide(
        self,
        my_picks: Sequence[tuple[float, str]],
        portfolio: Portfolio,
        prices: Mapping[str, float],
        as_of: Any,
    ) -> list[Order]:
        day, _ = session_cutoff(as_of)
        months = [int(m) for m in str(self.params["rebalance_months"]).split(",")]
        if not is_quarter_rebalance_day(day, months, portfolio.last_decided):
            return []
        signals = {t: 1.0 for _, t in self._kept(my_picks, portfolio, day)}
        inp = ConstructionInput(
            signals={self.id: signals}, portfolio=portfolio, prices=prices, as_of=day
        )
        constructor = get_constructor("equal_weight_top_n", n=max(1, len(signals)))
        return orders_from_constructor(constructor, inp, strategy_id=self.id)

    # ---- internals ---------------------------------------------------------------

    def _kept(
        self, my_picks: Sequence[tuple[float, str]], portfolio: Portfolio, day: Any
    ) -> list[tuple[float, str]]:
        """The picks, plus each held name still inside the sell band."""
        kept = [(r, t) for r, t in my_picks if r > 0]
        band = self.band_scores(day)
        picked = {t for _, t in kept}
        held = sorted(t for t, q in portfolio.positions.items() if q > 0)
        return kept + [(0.0, t) for t in held if t in band and t not in picked]

    def _universe(self, lake: Any) -> list[str]:
        explicit = parse_universe(str(self.params["universe"]))
        if explicit:
            return explicit
        return self._memo.universe(lake, lambda: lake_universe(lake, self.applicable_asset_classes))
