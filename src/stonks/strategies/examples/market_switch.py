"""MarketSwitch: one yes or no about the whole market picks one of two sets of
names (REQ-LEAD-DRAW-1).

1. **The question** is any registered market condition
   (:mod:`stonks.features.regime_conditions`): is the market above its
   average, did bonds rise more than cash, does the market swing more than
   usual. The condition says "risk off" or "calm", and calm is a yes.
2. **The answer** is taken at each decision of ``rhythm`` and holds until the
   next one. Yes holds ``hold_when_yes``, no holds ``hold_when_no``. With
   ``strongest`` only that many names of the yes set are held, the ones that
   rose most over ``strongest_days``.
3. **A changed answer** sells the other set and buys this one at the next
   decision. While the answer and its names stay the same nothing trades, so
   winners are not trimmed every day. A name that could not be bought yet is
   bought from the spare cash.
4. **No answer changes nothing.** The question is unknown when its data is
   missing, too short or more than ten days old. The strategy then orders
   nothing. A portfolio that sizes by its own rules sees the last known
   answer (up to :data:`LOOK_BACK` decisions back), so it does not read
   silence as "sell everything".
5. **How much** of the money each name of the set gets
   (REQ-LEAD-DRAW-3): ``equal`` parts, ``calmer`` (less for names that swing
   more, one over their volatility) or ``bigger`` (more for bigger companies,
   by market value). Volatility and size are those known at the decision
   (P12). A name without the figure gets an equal part. Names that may be
   quoted in different currencies are not compared by size and get equal
   parts, which includes every London line (they quote in pence, pounds or
   dollars).

``estimate_return`` reads the market and ``decide`` acts on that reading, on
the same instance and bar, so the backtest and the trading run send the same
orders.
"""

from __future__ import annotations

import math
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from itertools import islice
from typing import Any, Literal

import numpy as np

from stonks.core.interval import Interval
from stonks.core.params import ParameterSpec
from stonks.core.types import Order, Portfolio
from stonks.features.regime_conditions import (
    ConditionContext,
    RegimeCondition,
    build_condition,
    condition_kinds,
)
from stonks.features.rhythm import RHYTHMS, decision_days
from stonks.portfolio.mix import fill_in, share_out
from stonks.portfolio.orders import orders_from_targets
from stonks.strategies._common import (
    BarCache,
    LakeBarCaches,
    as_datetime,
    current_decision_interval,
    known_day,
)
from stonks.strategies._fundamentals import FundamentalsReader
from stonks.strategies.base import BaseStrategy
from stonks.strategies.examples._cross_section import (
    MAX_STALENESS_DAYS,
    CrossSectionMemo,
    parse_universe,
    session_cutoff,
)

Side = Literal["yes", "no"]

#: How many decisions back the last known answer is looked for.
LOOK_BACK = 30
#: Daily returns behind the volatility of ``calmer``.
VOLATILITY_BARS = 60
#: Sessions between two decisions of a rhythm, at most.
_SESSIONS = {"daily": 1, "weekly": 5, "monthly": 23, "quarterly": 66, "yearly": 262}


@dataclass(frozen=True)
class Reading:
    """What the market said at one decision."""

    #: The set to hold, ``None`` when the question never had an answer.
    side: Side | None = None
    #: The share of each name of that set.
    shares: Mapping[str, float] = field(default_factory=dict[str, float])
    #: The question has an answer now. ``False`` keeps the last known one.
    known: bool = False


class MarketSwitch(BaseStrategy):
    id = "market_switch"
    title = "Market switch"
    summary = (
        "Holds one set of names while a question about the market says yes, and another set "
        "while it says no."
    )
    hypothesis = (
        "Deep market falls cluster in downtrends and nervous markets, so holding stocks "
        "only while a simple market question says yes, and bonds otherwise, should cut "
        "the worst falls (Faber 2007, Antonacci 2014). Fails in quick turns, where the "
        "switch is late both ways, and when bonds fall together with stocks."
    )
    alpha_family = "trend"
    premise = "trend"
    label_horizon_bars = 21
    sizes_itself = True
    required_history_bars = 201
    applicable_asset_classes = ("equity", "bond", "commodity", "crypto")

    def __init__(self, params: Any) -> None:
        super().__init__(params)
        self._sets: dict[Side, tuple[str, ...]] = {
            "yes": self._names("hold_when_yes"),
            "no": self._names("hold_when_no"),
        }
        if set(self._sets["yes"]) == set(self._sets["no"]):
            raise ValueError("hold_when_yes and hold_when_no hold the same names")
        if int(self.params["strongest"]) > len(self._sets["yes"]):
            raise ValueError("strongest is more than the names of hold_when_yes")
        self.question = self._build_question()
        self._bar_caches = LakeBarCaches()
        self._figures = FundamentalsReader(bar_caches=self._bar_caches)
        self._memo = CrossSectionMemo()
        #: The reading of the bar being decided, for :meth:`decide`.
        self._last: tuple[datetime, Reading] | None = None

    @classmethod
    def parameter_spec(cls):
        return [
            ParameterSpec(
                name="question",
                kind="categorical",
                default="price_trend",
                bounds=None,
                tunable=False,
                description="The market question: " + ", ".join(condition_kinds()) + ". Or a "
                "condition with its own settings.",
                group="Question",
            ),
            ParameterSpec(
                name="watch",
                kind="categorical",
                default="SPY.US",
                bounds=None,
                tunable=False,
                description="The name the question is about.",
                group="Question",
            ),
            ParameterSpec(
                name="compare_with",
                kind="categorical",
                default="BIL.US",
                bounds=None,
                tunable=False,
                description="The name rose_more compares it with.",
                group="Question",
            ),
            ParameterSpec(
                name="days",
                kind="int",
                default=200,
                bounds=(20, 300),
                description="The length of the average, or of the rise that is compared.",
                group="Question",
                unit="sessions",
            ),
            ParameterSpec(
                name="hold_when_yes",
                kind="categorical",
                default="SPY.US",
                bounds=None,
                tunable=False,
                description="Names to hold while the answer is yes, with commas between them.",
                group="Holdings",
            ),
            ParameterSpec(
                name="hold_when_no",
                kind="categorical",
                default="IEF.US",
                bounds=None,
                tunable=False,
                description="Names to hold while the answer is no, with commas between them.",
                group="Holdings",
            ),
            ParameterSpec(
                name="strongest",
                kind="int",
                default=0,
                bounds=(0, 50),
                tunable=False,
                description="Hold only this many names of the yes set, those that rose most. "
                "0 holds them all.",
                group="Holdings",
            ),
            ParameterSpec(
                name="strongest_days",
                kind="int",
                default=90,
                bounds=(5, 300),
                tunable=False,
                description="The days over which the strongest names are picked.",
                group="Holdings",
                unit="sessions",
            ),
            ParameterSpec(
                name="how_much",
                kind="categorical",
                default="equal",
                bounds=["equal", "calmer", "bigger"],
                tunable=False,
                description="The share of each name: equal parts, less for names that swing "
                "more, or more for bigger companies.",
                group="Holdings",
            ),
            ParameterSpec(
                name="rhythm",
                kind="categorical",
                default="daily",
                bounds=list(RHYTHMS),
                tunable=False,
                description="How often the question is asked, at the end of the period.",
                group="Question",
            ),
        ]

    def param_metadata(self) -> dict[str, int]:
        p = self.params
        bars = max(
            _question_bars(self._build_question()),
            int(p["strongest_days"]) if int(p["strongest"]) else 0,
            VOLATILITY_BARS if p["how_much"] == "calmer" else 0,
        )
        return {"required_history_bars": bars + _SESSIONS.get(str(p["rhythm"]), 1)}

    def traded_tickers(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys([*self._sets["yes"], *self._sets["no"]]))

    def data_tickers(self) -> tuple[str, ...]:
        """The names the question reads (any field that ends in ``ticker``)."""
        return tuple(
            dict.fromkeys(
                value
                for name, value in self.question.spec().items()
                if name.endswith("ticker") and isinstance(value, str) and value
            )
        )

    # ---- signals -----------------------------------------------------------------

    def read(self, as_of: Any, lake: Any) -> Reading:
        """What the market says at a decision on ``as_of``."""
        at = as_datetime(as_of)
        return self._memo.get(lake, at, lambda: self._read(as_of, lake))

    def estimate_return(self, ticker: str, as_of: Any, lake: Any) -> float | None:
        if lake is None:
            return None
        reading = self.read(as_of, lake)
        self._last = (as_datetime(as_of), reading)
        return reading.shares.get(ticker)

    def decide(
        self,
        my_picks: Sequence[tuple[float, str]],
        portfolio: Portfolio,
        prices: Mapping[str, float],
        as_of: Any,
    ) -> list[Order]:
        if self._last is None or self._last[0] != as_datetime(as_of):
            return []  # the market was not read on this bar
        reading = self._last[1]
        if not reading.known:
            return []
        held = {t for t, q in portfolio.positions.items() if q and _priced(prices, t)}
        # A name of the other set is sold. Without one, only what is missing is bought.
        other = held - set(reading.shares)
        targets = reading.shares if other else fill_in(reading.shares, portfolio, prices)
        if targets is None:
            return []
        day, _ = session_cutoff(as_of)
        return orders_from_targets(
            targets,
            portfolio,
            prices,
            buffer_fraction=0.0,
            as_of=day,
            strategy_id=self.id,
        )

    # ---- internals ---------------------------------------------------------------

    def _names(self, param: str) -> tuple[str, ...]:
        value = self.params[param]
        parts = parse_universe(value) if isinstance(value, str) else list(value)
        names = tuple(dict.fromkeys(str(t).strip().upper() for t in parts if str(t).strip()))
        if not names:
            raise ValueError(f"{param} needs at least one name")
        return names

    def _build_question(self) -> RegimeCondition:
        """The condition of ``question``. ``watch``, ``compare_with`` and
        ``days`` fill the fields its own settings leave out."""
        raw = self.params["question"]
        spec = {"kind": raw} if isinstance(raw, str) else dict(raw)
        cls = condition_kinds().get(str(spec.get("kind")))
        fields = {
            "ticker": self.params["watch"],
            "than_ticker": self.params["compare_with"],
            "days": self.params["days"],
            "sma": self.params["days"],
        }
        for name, value in fields.items():
            if cls is not None and name in cls.model_fields:
                spec.setdefault(name, value)
        return build_condition(spec)

    def _read(self, as_of: Any, lake: Any) -> Reading:
        cache = self._bar_caches.for_lake(lake)
        ctx = ConditionContext(lake, bars=cache)
        for back, at in enumerate(islice(self._decisions(as_of), LOOK_BACK)):
            side = self._ask(at, ctx, cache)
            shares = self._shares(side, at, lake, cache) if side is not None else {}
            if shares:
                return Reading(side, shares, known=back == 0)
        return Reading()

    def _decisions(self, as_of: Any) -> Iterator[Any]:
        """The decisions of the rhythm on or before ``as_of``, newest first."""
        today = as_datetime(as_of).date()
        daily = self.params["rhythm"] == "daily"
        days = decision_days(today if daily else known_day(as_of), self.params["rhythm"])
        for day in days:
            yield as_of if day == today else _after(day)

    def _ask(self, at: Any, ctx: ConditionContext, cache: BarCache) -> Side | None:
        moment = as_datetime(at)
        for ticker in self.data_tickers():
            last = cache.last_close(ticker, Interval.DAY_1, at)
            if last is not None and moment - last[0] > timedelta(days=MAX_STALENESS_DAYS + 1):
                return None  # its bars stopped: an old price is not an answer
        off = self.question.triggered(at, ctx)
        if off is None:
            return None
        return "no" if off else "yes"

    def _shares(self, side: Side, at: Any, lake: Any, cache: BarCache) -> dict[str, float]:
        """The share of each name of ``side``, empty when it cannot be told."""
        names, part = self._sets[side], 1.0
        strongest = int(self.params["strongest"])
        if side == "yes" and strongest:
            rises = {t: _rise(cache, t, at, int(self.params["strongest_days"])) for t in names}
            ranked = sorted((-r, names.index(t), t) for t, r in rises.items() if r is not None)
            names = tuple(t for _, _, t in ranked[:strongest])
            part = len(names) / strongest  # a missing name leaves its money in cash
        amounts: dict[str, float | None] = dict.fromkeys(names)
        if self.params["how_much"] == "calmer":
            amounts = {t: _calm(cache, t, at) for t in names}
        elif self.params["how_much"] == "bigger" and _one_currency(names):
            amounts = {t: self._figures.metrics(t, at, lake).get("market_cap") for t in names}
        return {t: s * part for t, s in share_out(amounts).items()}


def _after(day: date) -> datetime:
    """A decision that has seen ``day``'s own daily bar: the bar itself for
    daily decisions, the last bar of the day for shorter ones."""
    start = datetime(day.year, day.month, day.day)
    interval = current_decision_interval()
    if interval is None or not interval.is_intraday:
        return start
    return start + timedelta(days=1) - interval.to_timedelta()


def _priced(prices: Mapping[str, float], ticker: str) -> bool:
    price = prices.get(ticker)
    return price is not None and math.isfinite(price) and price > 0


def _rise(cache: BarCache, ticker: str, at: Any, days: int) -> float | None:
    closes = cache.last_n_closes(ticker, Interval.DAY_1, at, days + 1)
    if len(closes) <= days or not closes[0] > 0:
        return None
    return float(closes[-1] / closes[0] - 1.0)


def _calm(cache: BarCache, ticker: str, at: Any) -> float | None:
    """One over the volatility of the last daily returns, ``None`` when it
    cannot be measured (too few bars, or a price that never moves)."""
    closes = cache.last_n_closes(ticker, Interval.DAY_1, at, VOLATILITY_BARS + 1)
    if len(closes) <= VOLATILITY_BARS or not np.all(closes > 0):
        return None
    swing = float(np.std(np.diff(np.log(closes)), ddof=1))
    return 1.0 / swing if swing > 1e-9 else None


def _one_currency(names: Sequence[str]) -> bool:
    """Whether every name is surely quoted in one currency, read from its
    exchange. Market values in different currencies do not compare."""
    from stonks.ingest.minimal_profile import minimal_profile

    units = {minimal_profile(t).currency for t in names}
    return len(units) == 1 and None not in units


def _question_bars(question: RegimeCondition) -> int:
    """Daily bars the question needs before it has an answer."""
    fields = question.model_dump()
    if "window" in fields:  # a year of volatilities to compare with
        return 252 + int(fields["window"])
    if "ema" in fields:
        return 5 * int(fields["ema"])
    return int(fields.get("sma") or fields.get("days") or 1)
