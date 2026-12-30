"""RuleStrategy — a strategy defined entirely by a declarative JSON spec.

``params = {"spec": <RuleSpec JSON>}``. The spec (see
:mod:`stonks.strategies.rules.spec`) names indicators from a closed
registry, entry / exit conditions as boolean trees over them, a ranking
indicator, sizing and optional percentage stops. The spec is validated on
construction and stored in its normalized form in ``params``, so the
registry's JSON save / load round-trips it unchanged.

Per bar:

- ``estimate_return(ticker)`` reads the last bars with ``timestamp <=
  as_of`` (through the shared, look-ahead-safe :class:`BarCache`),
  evaluates entry and exit, and returns a positive, rank-preserving score
  when entry holds and exit doesn't (``None`` otherwise). A run reads the
  rule from its whole series (:mod:`stonks.strategies.rules.series`), worked
  out once per ticker. The replay of a held position, and a rule with an
  indicator that has no whole series, read an
  :class:`~stonks.strategies.rules.memo.IndicatorMemo`, which works out many
  bars' windows at once. Both answer bit for bit what working out this
  bar's window alone would.
- ``decide`` first sells held tickers whose exit condition was true on
  this bar, that no longer pass entry (when ``exit_when_entry_false``) or
  that hit a stop-loss / take-profit, then buys the best-ranked picks into
  free slots, equal weight, never spending more than the cash on hand. Rules
  with sizes of their own answer :meth:`RuleStrategy.sizes` instead, once per
  portfolio (:mod:`stonks.core.sizes`). In a portfolio that follows other
  strategies too they buy equal parts, because the portfolio sets the sizes.

Stop-loss / take-profit compare the latest close with the price the book
paid. The trailing stops (vol or ATR multiple) sit below the highest close
since that buy and never move down; their width comes from the bars each
decision could read.

Company figures (value and quality, REQ-STRAT-STUDIO-22) come from the
lake the engine or the tick hands over, a ``PointInTimeLake``: a report
counts from the day after its filing and a restatement once Stonks saw it
(P12). The market cap uses the bar's own close.

Both numbers come from outside this instance, so a run that loads a new one
every day (the production tick) and a backtest that keeps one trade the same
(REQ-FLOW-BLOCK-18):

- **The entry** is ``Portfolio.entries``: the average price of the book's own
  open lots and the moment they opened, from its fills (``core.entries``). A
  partial sale leaves it alone, a second buy averages it, a split divides it
  and a dividend does not touch it.
- **The high since the entry** and the trailing stop are read back from the
  stored bars since that moment. What is kept in memory only saves reading
  the same bars twice.

Prices are compared in the lake's own unit (``PositionEntry.unit``), split
adjusted and never dividend adjusted.

When the book holds a ticker its fills do not explain (a position that came
from elsewhere), ``decide`` logs ``rule_strategy.entry_unknown`` and falls
back on the signal: it replays entry true, exit false over the last
:data:`REPLAY_BARS` bars before this one and takes the close where the latest
signal run started as the entry. That is a guess: the replay cannot see
sizing, so a buy that waited for a free slot was later than its start. With
no run in the window the position has no price stop and is held.

A caller that keeps no fills (``Portfolio.entries`` is ``None``) gets the
price this instance saw when it decided the buy, and the same replay for a
position it did not buy.

The exit *condition* is only known for tickers this instance evaluated on the
same ``as_of``; production ticks evaluate the whole universe first, so held
universe tickers are covered.
"""

from __future__ import annotations

import contextlib
import json
import math
import weakref
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from typing import Any, ClassVar

import numpy as np

from stonks.core.corporate_actions import Split
from stonks.core.entries import PositionEntry
from stonks.core.interval import Interval
from stonks.core.params import ParameterSpec, Params, ParamSpace
from stonks.core.sizes import (
    Enter,
    Exit,
    Keep,
    SizeAnswer,
    SizeAsk,
    book_terms,
    equity_of,
    orders_of,
)
from stonks.core.types import AssetClass, Order, Portfolio
from stonks.features.regime_conditions import ConditionContext, build_condition
from stonks.features.volatility import periods_per_year
from stonks.logging import get_logger
from stonks.store.corporate_actions import LakeCorporateActions
from stonks.store.pit import PointInTimeLake
from stonks.strategies._common import (
    LakeBarCaches,
    as_datetime,
    current_decision_interval,
    is_recent,
    iso,
    memo_scope,
)
from stonks.strategies._fundamentals import (
    FUNDAMENTAL_TABLES,
    FundamentalsReader,
)
from stonks.strategies.base import BaseStrategy
from stonks.strategies.rules.company import CompanyFigures, CompanyReports
from stonks.strategies.rules.gate import showing
from stonks.strategies.rules.interpreter import (
    FundamentalLookup,
    bar_values,
    evaluate,
    figure_values,
    read_indicators,
    snapshot,
    stop_distance,
    stop_width,
    window_size,
    with_scores,
    yearly_volatility,
)
from stonks.strategies.rules.memo import MISSING, IndicatorMemo
from stonks.strategies.rules.rhythm import decides_on
from stonks.strategies.rules.score import score_day
from stonks.strategies.rules.series import NameBars, RuleSeries, has_whole_series, rule_series
from stonks.strategies.rules.sizing import LEAST_WEIGHT, own_weights
from stonks.strategies.rules.spec import (
    ForecastIndicator,
    NotCondition,
    RuleSpec,
    ScoreIndicator,
    ScoreSizing,
    StopSizing,
    VolatilitySizing,
    apply_tunables,
    read_path,
    validate_spec,
)
from stonks.strategies.rules.templates.sma_trend_following import TEMPLATE as RIDE_THE_TREND
from stonks.strategies.soft_fail import PRICE_EXIT

_log = get_logger("stonks.strategies.rule_based")

RULE_STRATEGY_CLASS_PATH = "stonks.strategies.rule_based:RuleStrategy"

_ALL_ASSET_CLASSES: tuple[AssetClass, ...] = ("equity", "crypto", "commodity", "bond")

#: Bars replayed to rebuild a held position's entry and trailing stop.
REPLAY_BARS = 252
#: Days of a stored universe's members one instance remembers.
_MEMBER_DAYS_KEPT = 512

#: Regime conditions that read prices; any other kind reads macro data.
_PRICE_REGIME_KINDS = frozenset({"price_trend", "realized_vol", "higher_timeframe"})


@dataclass(frozen=True)
class _Evaluation:
    entry: bool
    exit: bool
    #: Trailing-stop distance below the high-water mark on this bar.
    stop_width: float | None = None
    #: What the rules' own size of a buy on this bar rests on: the yearly
    #: volatility, the distance to the stop or the score (``None``: unknown).
    measure: float | None = None


@dataclass(frozen=True)
class _Followed:
    """The book entry a held ticker's stop follows."""

    #: The price paid, in the lake's unit, and when the position opened.
    price: float
    opened_at: datetime
    #: Bars already in the trail (``None``: none read yet).
    seen: int | None = None


#: The top of a rule strategy's score (P32, REQ-FLOW-BLOCK-7). A rule
#: forecasts no return: its score only says which names it prefers. Kept
#: under 1%, the low end of a forecasting strategy's expected return, a raw
#: price, volume or ratio can never take a shared ``single_winner`` book by
#: its size alone.
RULE_SCORE_CAP = 0.01


def _invested(ask: SizeAsk, answers: Mapping[str, SizeAnswer]) -> float:
    """What the kept positions are worth, long or short."""
    return sum(
        abs(ask.portfolio.positions[t]) * float(ask.prices.get(t) or 0.0)
        for t, a in answers.items()
        if isinstance(a, Keep)
    )


def _tunable_params(spec: Any) -> list[ParameterSpec]:
    """The lab parameters of a spec's tunables (none for an invalid spec)."""
    try:
        parsed = validate_spec(spec)
    except ValueError:
        return []
    data = parsed.model_dump(mode="json")
    out: list[ParameterSpec] = []
    for tunable in parsed.tunables:
        value = read_path(data, tunable.path)
        whole = isinstance(value, int)
        out.append(
            ParameterSpec(
                name=tunable.param_name,
                kind="int" if whole else "float",
                default=value,
                bounds=(int(tunable.low), int(tunable.high))
                if whole
                else (float(tunable.low), float(tunable.high)),
                description=f"Tuned value of {tunable.path} in the rules.",
            )
        )
    return out


def _rank_score(value: float, order: str) -> float:
    """Map any real ranking value into ``(0, RULE_SCORE_CAP)``, strictly
    increasing in the preferred direction: ``asinh`` first, so even a volume
    in the billions keeps its order in floating point, then ``atan`` to
    bound it."""
    x = value if order == "desc" else -value
    return RULE_SCORE_CAP * (0.5 + math.atan(math.asinh(x)) / math.pi)


def asks_to_short(params: Mapping[str, Any]) -> bool:
    """Whether the rules in ``params``, bare or inside a wrapper, may open a
    short: only a pair says so."""
    inner = params.get("inner_params")
    if isinstance(inner, Mapping):
        return asks_to_short(inner)
    spec = params.get("spec")
    pair = spec.get("pair") if isinstance(spec, Mapping) else None
    return isinstance(pair, Mapping) and pair.get("short") is True


class RuleStrategy(BaseStrategy):
    """A declarative rule strategy (indicators, entry / exit conditions,
    ranking, sizing) defined by a validated JSON spec."""

    id = "rule_based"
    title = "Studio rules"
    summary = "Buy and sell rules you build in the Studio, without code."
    # The instance narrows this to the spec's asset classes (the Ranker
    # reads it off the instance).
    applicable_asset_classes: ClassVar[tuple[AssetClass, ...]] = _ALL_ASSET_CLASSES
    #: Spec used when ``params`` has none; :meth:`bind` overrides it.
    default_spec: ClassVar[Mapping[str, Any]] = RIDE_THE_TREND.spec
    #: Read indicators from their whole-series forms, worked out once per
    #: ticker and run (REQ-FLOW-SPEED-3). They equal the bar by bar values
    #: bit for bit (``tests/unit/test_rule_series.py``), so this only changes
    #: speed. Off: the windows come from the indicator memo.
    use_whole_series: ClassVar[bool] = True

    @classmethod
    def parameter_spec(cls) -> ParamSpace:
        default = json.loads(json.dumps(cls.default_spec))
        return [
            ParameterSpec(
                name="spec",
                kind="categorical",
                default=default,
                bounds=None,
                tunable=False,
                description="Rule spec (JSON object, version 1): indicators, entry / exit "
                "conditions, ranking, sizing and risk exits.",
            ),
            *_tunable_params(default),
        ]

    def __init__(self, params: Params) -> None:
        # REQ-STRAT-STUDIO-20: a value the lab tuned is written into the spec,
        # so the instance (and the registry, which saves ``spec``) holds the
        # tuned rules and a plain RuleStrategy reloads them unchanged.
        params = dict(params)
        raw = params.get("spec")
        names = {p.name for p in _tunable_params(raw if raw is not None else self.default_spec)}
        tuned = {name: params.pop(name) for name in list(params) if name in names}
        if tuned:
            params["spec"] = apply_tunables(raw if raw is not None else self.default_spec, tuned)
        super().__init__(params)
        for name in names:
            self.params.pop(name, None)
        self.spec: RuleSpec = validate_spec(self.params["spec"])
        self.params["spec"] = self.spec.model_dump(mode="json")
        self.hypothesis = self.spec.hypothesis.strip()  # type: ignore[misc]
        self.applicable_asset_classes = tuple(self.spec.universe.asset_classes)  # type: ignore[misc]
        self._interval = Interval.parse(self.spec.interval)
        self._window = window_size(self.spec)
        #: Rules that trade a pair may sell one of the two short.
        self.supports_short = self.spec.pair is not None and self.spec.pair.short
        self._tickers = set(self.spec.universe.tickers or ())
        self._bar_caches = LakeBarCaches()
        #: The price indicators of each window, worked out once per run
        #: (``None``: work every window out on its own, as ``snapshot`` does).
        self._memo: IndicatorMemo | None = (
            IndicatorMemo(self.spec, self._window) if IndicatorMemo.fits(self.spec) else None
        )
        #: The scores the rules use, and the day's scores of every name:
        #: one decision at a time (REQ-FLOW-BLOCK-3).
        read = read_indicators(self.spec)
        self._scored = [s for s in self.spec.scores if s.id in read]
        self._day_scores: weakref.WeakKeyDictionary[
            Any, tuple[str, dict[str, dict[str, tuple[float, float]]]]
        ] = weakref.WeakKeyDictionary()
        #: The decision and what each name said to the share of names that
        #: must say yes (``None``: it could not say).
        self._votes: tuple[str, dict[str, bool]] = ("", {})
        #: Members of the stored universe on the days asked for.
        self._member_days: dict[date, frozenset[str]] = {}
        self._fundamentals = FundamentalsReader(bar_caches=self._bar_caches)
        self.data_tables = self.data_tables_for(self.params)  # type: ignore[misc]
        self._classes: weakref.WeakKeyDictionary[Any, dict[str, str | None]] = (
            weakref.WeakKeyDictionary()
        )
        self._evals_as_of: str | None = None
        self._evals: dict[str, _Evaluation] = {}
        self._entry_refs: dict[str, float] = {}
        #: ticker -> [high-water mark since entry, trailing stop level]
        self._trails: dict[str, list[float]] = {}
        #: ticker -> the day the entry reference and trail are priced in
        self._ref_days: dict[str, date] = {}
        #: ticker -> the book entry behind its reference and trail
        self._followed: dict[str, _Followed] = {}
        #: Held tickers already logged as having no known entry or high.
        self._unexplained: set[str] = set()
        #: The last lake ``estimate_return`` read (``decide`` gets none).
        self._last_lake: weakref.ref | None = None
        self._whole_series = self.use_whole_series and all(
            has_whole_series(ind)
            for ind in self.spec.indicators
            if not isinstance(ind, ScoreIndicator)
        )
        #: bar cache of a run -> ticker -> the rule at every bar from the
        #: run's second decision on it, or the bar of its first decision
        self._series: weakref.WeakKeyDictionary[Any, dict[str, RuleSeries | int]] = (
            weakref.WeakKeyDictionary()
        )
        #: REQ-STRAT-STUDIO-21: the regime gate's signs, from the registry
        #: the regime wrappers use.
        self._regime = (
            [build_condition(c) for c in self.spec.regime.conditions] if self.spec.regime else []
        )
        self._regime_ctx: weakref.WeakKeyDictionary[Any, ConditionContext] = (
            weakref.WeakKeyDictionary()
        )

    def param_metadata(self) -> dict[str, int]:
        """The bars the rules need before they can act: the longest
        indicator window (REQ-STRAT-CAT-16), so the lab preflight and the
        Studio warn on a window with too little history."""
        return {"required_history_bars": window_size(validate_spec(self.params["spec"]))}

    @classmethod
    def bind(cls, spec: Any) -> type[RuleStrategy]:
        """A subclass whose default ``spec`` is ``spec``: lets class-based
        tooling (the lab's tuner) build instances of *this* rule set. It
        saves and registers as plain :class:`RuleStrategy` with the spec in
        its params: the subclass keeps the ``RuleStrategy`` name and module,
        so even ``module:Class`` derived from ``type(instance)`` (what the
        registry stores) resolves to the plain class."""
        normalized = validate_spec(spec).model_dump(mode="json")
        return type(
            cls.__name__,
            (cls,),
            {"default_spec": normalized, "__module__": cls.__module__, "__doc__": cls.__doc__},
        )

    @classmethod
    def forecast_models(cls, params: Mapping[str, Any]) -> tuple[str, ...]:
        """The forecasting models the rules ask. The lab's preflight refuses
        years such a model may have learned from (REQ-FLOW-BLOCK-10)."""
        spec = validate_spec(params.get("spec") or cls.default_spec)
        read = read_indicators(spec)
        asked = (i for i in spec.indicators if isinstance(i, ForecastIndicator) and i.id in read)
        return tuple(dict.fromkeys(i.model for i in asked))

    @classmethod
    def data_tables_for(cls, params: Mapping[str, Any]) -> tuple[str, ...]:
        """The statement tables when the spec reads company figures, and
        the macro table when its regime gate reads macro data."""
        spec = validate_spec(params.get("spec") or cls.default_spec)
        tables = FUNDAMENTAL_TABLES if spec.uses_fundamentals else ()
        if spec.regime and any(
            c.get("kind") not in _PRICE_REGIME_KINDS for c in spec.regime.conditions
        ):
            tables = (*tables, "macro_indicators")
        return tables

    def data_tickers(self) -> tuple[str, ...]:
        """Tickers the regime gate reads (any field ending in ``ticker``)."""
        return tuple(
            dict.fromkeys(
                value
                for cond in self._regime
                for name, value in cond.spec().items()
                if name.endswith("ticker") and isinstance(value, str) and value
            )
        )

    def regime_shut(self, as_of: Any) -> bool:
        """True when the regime gate holds back new buys on ``as_of``: at
        least ``k`` of its signs triggered. A sign that cannot be judged (no
        data, too little history) does not count, so the gate stays open. The
        share of names that say yes is asked too, among the names scored on
        this decision."""
        if self._breadth_shut(as_of):
            return True
        if not self._regime or self.spec.regime is None:
            return False
        lake = self._last_lake() if self._last_lake is not None else None
        if lake is None:
            return False
        try:
            ctx = self._regime_ctx.get(lake)
            if ctx is None:
                ctx = ConditionContext(lake, bars=self._bar_caches.for_lake(lake))
                self._regime_ctx[lake] = ctx
        except TypeError:
            ctx = ConditionContext(lake, bars=self._bar_caches.for_lake(lake))
        # one answer per lake and day, kept with the lake it was read from
        key = ("regime_shut", self._key(as_of))
        if key not in ctx.memo:
            ctx.memo[key] = len(showing(self._regime, as_of, ctx)) >= self.spec.regime.k
        return ctx.memo[key]

    def _breadth_shut(self, as_of: Any) -> bool:
        gate = self.spec.breadth
        if gate is None:
            return False
        day, votes = self._votes
        if day != self._key(as_of) or not votes:
            return False
        return sum(votes.values()) < gate.at_least * len(votes)

    def own_universe(self) -> str | None:
        """The stored universe the rules choose from, whose members on the
        day the trading run scores instead of the daily list
        (REQ-FLOW-BLOCK-20). ``None``: the daily list."""
        return self.spec.universe.universe_id

    @classmethod
    def _class_path(cls) -> str:
        return RULE_STRATEGY_CLASS_PATH

    # ---- Strategy Protocol -------------------------------------------------

    def estimate_return(self, ticker: str, as_of: Any, lake: Any) -> float | None:
        # Forget any earlier evaluation of this ticker first, so decide()
        # never acts on one from another lake or run.
        self._remember(as_of, ticker, None)
        if lake is None:
            return None
        try:
            self._last_lake = weakref.ref(lake)
        except TypeError:
            self._last_lake = None
        if not self._in_universe(ticker, lake):
            return None
        members = self._members(as_of, lake)
        if members is not None and ticker not in members:
            return None
        cache = self._bar_caches.for_lake(lake)
        if self._whole_series:
            found = self._series_at(cache, ticker, as_of, lake)
            if found is not None:
                return self._estimate_from_series(ticker, as_of, lake, cache, *found)
        # A rule with a whole series reads a window here only for a name's
        # first decision or a day the series does not cover, so the memo,
        # which works the next windows out as well, would do it for nothing.
        prices = (
            MISSING
            if self._memo is None or self._whole_series
            else self._memo.values(cache, lake, ticker, self._interval, as_of)
        )
        bars: Any = None
        if (
            prices is MISSING
            or self.spec.risk.has_trailing_stop
            or self.spec.uses_fundamentals
            or self._sizes_by_price
        ):
            bars = cache.last_n_bars(ticker, self._interval, as_of, self._window)
        width = self._stop_width(ticker, lake, bars)
        if isinstance(prices, dict):
            figures = self._figures(ticker, as_of, lake, bars)
            values = {**prices, **figure_values(self.spec, self._window, figures)}
        elif prices is None:
            values = None
        else:
            scores = self._scores_of(ticker, as_of, lake)
            values = snapshot(self.spec, bars, self._figures(ticker, as_of, lake, bars), scores)
        if values is None:
            if width is not None:
                self._remember(as_of, ticker, _Evaluation(False, False, width))
            return None
        measure = self._size_measure(ticker, lake, bars, width)
        return self._estimate_from_values(ticker, as_of, values, width, measure)

    def _estimate_from_values(
        self,
        ticker: str,
        as_of: Any,
        values: Mapping[str, tuple[float, float]],
        width: float | None,
        measure: float | None = None,
    ) -> float | None:
        own = self.spec.sizing.own
        if isinstance(own, ScoreSizing):
            measure = values[own.by][1]
        ev = _Evaluation(
            entry=evaluate(self.spec.entry, values),
            exit=self.spec.exit is not None and evaluate(self.spec.exit, values),
            stop_width=width,
            measure=measure,
        )
        self._remember(as_of, ticker, ev)
        if self.spec.breadth is not None:
            condition = self.spec.breadth.condition
            if evaluate(condition, values):
                self._vote(as_of, ticker, True)
            elif evaluate(NotCondition(type="not", condition=condition), values):
                self._vote(as_of, ticker, False)
        rank = values[self.spec.rank.by][1]
        if not ev.entry or ev.exit or math.isnan(rank):
            return None
        return _rank_score(rank, self.spec.rank.order)

    def _vote(self, as_of: Any, ticker: str, yes: bool) -> None:
        """What ``ticker`` says to the share of names that must say yes. A
        name that stopped trading keeps its last price for good and says
        nothing."""
        lake = self._lake()
        if lake is not None:
            last = self._bar_caches.for_lake(lake).last_close(ticker, self._interval, as_of)
            if last is None or not self._still_trades(last[0], as_of):
                return
        key = self._key(as_of)
        if self._votes[0] != key:
            self._votes = (key, {})
        self._votes[1][ticker] = yes

    # ---- scores across names (REQ-FLOW-BLOCK-3) --------------------------------

    def _scores_of(self, ticker: str, as_of: Any, lake: Any) -> dict[str, tuple[float, float]]:
        """The scores of ``ticker`` on the decision, worked out for every
        name at the first ask."""
        if not self._scored:
            return {}
        key = self._key(as_of)
        try:
            kept = self._day_scores.get(memo_scope(lake))
        except TypeError:
            kept = None
        if kept is None or kept[0] != key:
            kept = (key, self._score_all(as_of, lake))
            with contextlib.suppress(TypeError):  # a lake that cannot be a key is not kept
                self._day_scores[memo_scope(lake)] = kept
        return {i: found[ticker] for i, found in kept[1].items() if ticker in found}

    def _score_all(self, as_of: Any, lake: Any) -> dict[str, dict[str, tuple[float, float]]]:
        cache = self._bar_caches.for_lake(lake)
        pairs = {}
        for name in self._names_scored(as_of, lake):
            found = self._own_values(name, as_of, lake, cache)
            if found is not None:
                pairs[name] = found
        out: dict[str, dict[str, tuple[float, float]]] = {}
        for ind in self._scored:
            before = score_day({t: v[ind.of][0] for t, v in pairs.items()}, ind.how)
            now = score_day({t: v[ind.of][1] for t, v in pairs.items()}, ind.how)
            out[ind.id] = {
                t: (before.get(t, math.nan), now.get(t, math.nan)) for t in {*before, *now}
            }
        return out

    def _names_scored(self, as_of: Any, lake: Any) -> list[str]:
        """The names a score compares: every name the rules may choose from
        on the decision."""
        traded = getattr(lake, "traded", None)
        if self.spec.universe.tickers:
            names = [t for t in self.spec.universe.tickers if traded is None or t in traded]
        elif traded is not None:
            names = list(traded)
        else:
            from stonks.strategies.examples._cross_section import lake_universe

            own = set(self.data_tickers())
            names = [t for t in lake_universe(lake, self.applicable_asset_classes) if t not in own]
        members = self._members(as_of, lake)
        if members is not None:
            names = [t for t in names if t in members]
        return [t for t in dict.fromkeys(names) if self._in_universe(t, lake)]

    def _members(self, day: Any, lake: Any) -> frozenset[str] | None:
        """The members of the stored universe the rules choose from on
        ``day``. ``None``: they name none, or it has no members then, which
        says nothing about a name."""
        universe_id = self.spec.universe.universe_id
        reader: Any = getattr(lake, "members_as_of", None)
        if universe_id is None or not callable(reader):
            return None
        at = as_datetime(day).date()
        if at not in self._member_days:
            if len(self._member_days) >= _MEMBER_DAYS_KEPT:
                self._member_days.clear()
            names: list[str] = reader(universe_id, at)  # type: ignore[assignment]
            self._member_days[at] = frozenset(names)
        return self._member_days[at] or None

    def _left(self, ticker: str, entry: PositionEntry | None, as_of: Any) -> bool:
        """Whether ``ticker`` was a member of the stored universe when it was
        bought and is none now: a test sells it then, and so does the trading
        run. A name another strategy of the book bought is left alone."""
        lake = self._lake()
        if lake is None or entry is None or entry.opened_at is None:
            return False
        now = self._members(as_of, lake)
        if now is None or ticker in now:
            return False
        return ticker in (self._members(entry.opened_at, lake) or ())

    def _own_values(
        self, ticker: str, as_of: Any, lake: Any, cache: Any
    ) -> Mapping[str, tuple[float, float]] | None:
        """What the rules read from ``ticker``'s own bars and reports, or
        ``None`` when its last bar is too old to be a value of the day."""
        if self._whole_series:
            found = self._series_at(cache, ticker, as_of, lake)
            if found is not None:
                series, i = found
                stamp = cache.unclamped.history(ticker, self._interval)[0]["timestamp"]
                if not self._still_trades(stamp.iloc[series.start + i], as_of):
                    return None
                return self._pairs_at(series, i)
        bars = cache.last_n_bars(ticker, self._interval, as_of, self._window)
        if bars is None or bars.empty:
            return None
        if not self._still_trades(bars["timestamp"].iloc[-1], as_of):
            return None
        return bar_values(self.spec, bars, self._figures(ticker, as_of, lake, bars))

    def _still_trades(self, last: Any, as_of: Any) -> bool:
        """Whether a last bar stamped ``last`` is a value of the day. A
        candle longer than a day is stamped at its start, so it stays one
        until the next is whole."""
        longer = max(self._interval.to_timedelta() - timedelta(days=1), timedelta(0))
        return is_recent(as_datetime(last) + longer, as_of)

    def _pairs_at(self, series: RuleSeries, i: int) -> dict[str, tuple[float, float]]:
        read = read_indicators(self.spec)
        return {
            ind.id: (
                float(series.values[ind.id].previous[i]),
                float(series.values[ind.id].current[i]),
            )
            for ind in self.spec.indicators
            if ind.id in read and not isinstance(ind, ScoreIndicator)
        }

    def decide(
        self,
        my_picks: Sequence[tuple[float, str]],
        portfolio: Portfolio,
        prices: Mapping[str, float],
        as_of: Any,
    ) -> list[Order]:
        terms = book_terms()
        if self.has_own_sizes and terms.alone:
            ask = SizeAsk(my_picks, portfolio, prices, as_of, terms.may_short)
            return orders_of(self.sizes(ask), ask, strategy_id=self.id)
        return self._equal_parts(my_picks, portfolio, prices, as_of)

    @property
    def has_own_sizes(self) -> bool:
        """Whether the rules pick the size of each buy themselves."""
        return self.spec.sizing.own is not None or self.spec.pair is not None

    def sizes(self, ask: SizeAsk) -> dict[str, SizeAnswer]:
        """What to do with each name in one portfolio (REQ-FLOW-BLOCK-8). A
        name whose size is not known is not bought and takes no place."""
        portfolio, prices = ask.portfolio, ask.prices
        exits = self._due_exits(ask.picks, portfolio, prices, ask.as_of)
        answers: dict[str, SizeAnswer] = {
            t: Exit(price_stop=exits[t]) if t in exits else Keep()
            for t, q in portfolio.positions.items()
            if q
        }
        for ticker in exits:
            self._forget(ticker)
        if self.spec.pair is not None:
            entering = self._pair_sizes(ask, answers)
        else:
            entering = self._own_weights(ask, answers)
        for ticker, answer in entering.items():
            answers[ticker] = answer
            self._remember_buy(ticker, float(prices[ticker]), ask.as_of)
        return answers

    def _own_weights(
        self, ask: SizeAsk, answers: Mapping[str, SizeAnswer]
    ) -> dict[str, SizeAnswer]:
        """The weight of each new buy, the best names first."""
        equity = equity_of(ask.portfolio, ask.prices)
        if equity <= 0:
            return {}
        kept = sum(isinstance(a, Keep) for a in answers.values())
        slots = self._free_places(kept, ask.as_of)
        evals = self._evals if self._evals_as_of == self._key(ask.as_of) else {}
        chosen: list[tuple[str, float]] = []
        for ticker in self._buyable(ask):
            if len(chosen) >= slots:
                break
            measure = evals[ticker].measure if ticker in evals else None
            if measure is not None and math.isfinite(measure):
                chosen.append((ticker, measure))
        invested = _invested(ask, answers) / equity
        weights = own_weights(self.spec, chosen, invested, ask.portfolio.cash / equity)
        return {t: Enter(w) for t, w in weights.items()}

    def _pair_sizes(self, ask: SizeAsk, answers: dict[str, SizeAnswer]) -> dict[str, SizeAnswer]:
        """Half the money in the cheap name and, where shorts are allowed,
        half in the expensive one sold short. Both close together, and a
        short whose bought half is gone closes too."""
        pair = self.spec.universe.tickers or []
        held = {t: q for t in pair if (q := ask.portfolio.positions.get(t))}
        if not any(q > 0 and isinstance(answers[t], Keep) for t, q in held.items()):
            for ticker, quantity in held.items():
                if quantity < 0:
                    answers[ticker] = Exit()
        if held or not self._free_places(0, ask.as_of):
            return {}  # an old pair closes first, the next one waits for its money
        equity = equity_of(ask.portfolio, ask.prices)
        if equity <= 0:
            return {}
        room = self.spec.sizing.allocation - _invested(ask, answers) / equity
        half = min(room, ask.portfolio.cash / equity) / 2.0
        if half <= LEAST_WEIGHT:
            return {}
        for ticker in self._buyable(ask):
            other = next(t for t in pair if t != ticker)
            out: dict[str, SizeAnswer] = {ticker: Enter(half)}
            if ask.may_short and float(ask.prices.get(other) or 0.0) > 0:
                out[other] = Enter(-half, partner=ticker)
            return out
        return {}

    def _buyable(self, ask: SizeAsk) -> list[str]:
        """The names that say buy and can be bought now, the best first."""
        return [
            t
            for _, t in sorted(ask.picks, key=lambda p: p[0], reverse=True)
            if not ask.portfolio.positions.get(t)
            and float(ask.prices.get(t) or 0.0) > 0
            and self._decides_now(t, ask.as_of)
        ]

    def _free_places(self, kept: int, as_of: Any) -> int:
        sizing = self.spec.sizing
        slots = max(0, sizing.max_positions - kept)
        if self.regime_shut(as_of):
            slots = 0  # the regime gate holds back new buys, sells pass
        return slots if sizing.top_k is None else min(slots, sizing.top_k)

    def _remember_buy(self, ticker: str, price: float, as_of: Any) -> None:
        self._entry_refs[ticker] = price
        self._trails[ticker] = [price, -math.inf]
        self._ref_days[ticker] = as_datetime(as_of).date()

    def _due_exits(
        self,
        my_picks: Sequence[tuple[float, str]],
        portfolio: Portfolio,
        prices: Mapping[str, float],
        as_of: Any,
    ) -> dict[str, bool]:
        """The held names to sell, and whether a price stop sells each."""
        evals = self._evals if self._evals_as_of == self._key(as_of) else {}
        picked = {t for _, t in my_picks}
        held = {t: q for t, q in portfolio.positions.items() if q > 0}
        for ticker in {*self._entry_refs, *self._trails, *self._ref_days, *self._followed}:
            if ticker not in held:
                self._forget(ticker)

        entries = portfolio.entries
        if self.spec.risk.has_price_exit:
            if entries is None:
                self._follow_splits(as_of)
                for ticker in held:
                    if ticker not in self._entry_refs:
                        self._restore_entry(ticker, as_of)
            else:
                for ticker in held:
                    if self._could_buy(ticker):
                        self._take_entry(ticker, entries.get(ticker), as_of)

        out: dict[str, bool] = {}
        for ticker in held:
            price = prices.get(ticker)
            entry = entries.get(ticker) if entries is not None else None
            if price and entry is not None:
                price = float(price) / entry.unit
            ev = evals.get(ticker)
            stopped = self._price_exit(ticker, price, ev)
            left = self._left(ticker, entry, as_of)
            due = stopped or left or self._decides_now(ticker, as_of)
            if stopped or left or (due and self._signal_exit(ticker, ev, picked)):
                out[ticker] = stopped
        return out

    def _equal_parts(
        self,
        my_picks: Sequence[tuple[float, str]],
        portfolio: Portfolio,
        prices: Mapping[str, float],
        as_of: Any,
    ) -> list[Order]:
        """Version 1 sizes: the same money for each place."""
        exits = self._due_exits(my_picks, portfolio, prices, as_of)
        held = {t: q for t, q in portfolio.positions.items() if q > 0}
        orders: list[Order] = []
        for ticker, stopped in exits.items():
            order = self._order("sell", ticker, held[ticker], as_of)
            orders.append(replace(order, decision_context=PRICE_EXIT) if stopped else order)
            self._forget(ticker)
        if self.spec.pair is not None and not held.keys() - exits.keys():
            # opened while the portfolio followed this pair alone
            for ticker in self.spec.universe.tickers or []:
                short = float(portfolio.positions.get(ticker) or 0.0)
                if short < 0:
                    order = self._order("buy", ticker, -short, as_of)
                    orders.append(replace(order, position_effect="close"))
        places = len(held) - len(exits)

        sizing = self.spec.sizing
        slots = self._free_places(places, as_of)
        equity = portfolio.cash + sum(q * float(prices.get(t) or 0.0) for t, q in held.items())
        budget = sizing.allocation * equity / sizing.max_positions
        cash = float(portfolio.cash)
        for _, ticker in sorted(my_picks, key=lambda p: p[0], reverse=True):
            if slots <= 0 or cash <= 0:
                break
            price = prices.get(ticker)
            if ticker in held or not price or price <= 0:
                continue
            if not self._decides_now(ticker, as_of):
                continue
            spend = min(budget, cash)
            if spend <= 0:
                break
            orders.append(self._order("buy", ticker, spend / price, as_of))
            self._remember_buy(ticker, float(price), as_of)
            cash -= spend
            slots -= 1
        return orders

    # ---- internals ---------------------------------------------------------

    def _decides_now(self, ticker: str, as_of: Any) -> bool:
        """Whether the rules may buy or sell ``ticker`` on this bar
        (REQ-FLOW-BLOCK-6)."""
        if self.spec.schedule is None:
            return True
        lake = self._lake()
        known = self._asset_class(ticker, lake) if lake is not None else None
        interval = current_decision_interval() or self._interval
        return decides_on(self.spec.schedule, ticker, known, as_datetime(as_of), interval)

    @property
    def _sizes_by_price(self) -> bool:
        return isinstance(self.spec.sizing.own, VolatilitySizing | StopSizing)

    def _size_measure(self, ticker: str, lake: Any, bars: Any, width: float | None) -> float | None:
        """What the rules' own size of a buy on this bar rests on."""
        own = self.spec.sizing.own
        if bars is None or bars.empty:
            return None
        if isinstance(own, VolatilitySizing):
            per_year = periods_per_year(self._asset_class(ticker, lake), self._interval)  # type: ignore[arg-type]
            return yearly_volatility(bars, own.period, per_year)
        if isinstance(own, StopSizing):
            return stop_distance(self.spec.risk, width, float(bars["close"].iloc[-1]))
        return None

    def _stop_width(self, ticker: str, lake: Any, bars: Any) -> float | None:
        if not self.spec.risk.has_trailing_stop:
            return None
        per_year = periods_per_year(self._asset_class(ticker, lake), self._interval)  # type: ignore[arg-type]
        return stop_width(self.spec.risk, bars, per_year)

    def _estimate_from_series(
        self, ticker: str, as_of: Any, lake: Any, cache: Any, series: RuleSeries, i: int
    ) -> float | None:
        """:meth:`estimate_return` read from the whole-series form at its
        position ``i``: the same values, worked out once per ticker and run."""
        width = measure = None
        if self.spec.risk.has_trailing_stop or self._sizes_by_price:
            bars = cache.last_n_bars(ticker, self._interval, as_of, self._window)
            width = self._stop_width(ticker, lake, bars)
            measure = self._size_measure(ticker, lake, bars, width)
        if not series.ready[i]:
            if width is not None:
                self._remember(as_of, ticker, _Evaluation(False, False, width))
            return None
        if self._scored:
            scores = self._scores_of(ticker, as_of, lake)
            values = with_scores(self.spec, self._pairs_at(series, i), scores)
            return self._estimate_from_values(ticker, as_of, values, width, measure)
        if series.vote is not None and not math.isnan(series.vote[i]):
            self._vote(as_of, ticker, bool(series.vote[i] == 1.0))
        ev = _Evaluation(
            entry=bool(series.entry[i] == 1.0),
            exit=series.exit is not None and bool(series.exit[i] == 1.0),
            stop_width=width,
            measure=measure,
        )
        self._remember(as_of, ticker, ev)
        rank = float(series.values[self.spec.rank.by].current[i])
        if not ev.entry or ev.exit or math.isnan(rank):
            return None
        return _rank_score(rank, self.spec.rank.order)

    def _series_at(
        self, cache: Any, ticker: str, as_of: Any, lake: Any
    ) -> tuple[RuleSeries, int] | None:
        """The whole series of ``ticker`` and the position of the last bar a
        decision on ``as_of`` reads, or ``None`` to read the window instead.

        The first decision on a name in a run reads its window: the trading
        run decides once per name, and working out every bar for one would
        cost hundreds of times more. The second builds the series from the
        first decision's bar to the end of the history, so a backtest never
        works out the bars before it starts. A day before that bar reads
        its window too. Both ways give the same values bit for bit.

        Company figures need the reports as known at each decision, so a
        rule that reads them asks a point-in-time view, and only on a bar of
        its own: on a day without one the reports may be newer than the bar."""
        n = cache.bar_count(ticker, self._interval, as_of)
        if n == 0:
            return None
        figures = self.spec.uses_fundamentals
        if figures:
            stamp = cache.unclamped.history(ticker, self._interval)[0]["timestamp"].iloc[n - 1]
            if not isinstance(lake, PointInTimeLake) or as_datetime(stamp) != as_datetime(as_of):
                return None
        root = cache.unclamped
        try:
            memo = self._series.setdefault(root, {})
        except TypeError:
            return None
        found = memo.get(ticker)
        if found is None:
            memo[ticker] = n - 1
            return None
        if found == n - 1:
            return None  # still the first decision: a score asked before
        if isinstance(found, int):
            frame, adjustment = root.history(ticker, self._interval)
            bars = NameBars.of_parts(ticker, frame, adjustment)
            company = None
            if figures:
                reports = CompanyReports.read(lake.pit_session.lake, ticker)
                company = CompanyFigures(reports, lake.decision_interval)
            found = rule_series(self.spec, bars, start=min(found, n - 1), company=company)
            memo[ticker] = found
        i = n - 1 - found.start
        if i < 0 or i >= len(found.ready):
            return None
        return found, i

    @staticmethod
    def _key(as_of: Any) -> str:
        return iso(as_datetime(as_of))

    def _remember(self, as_of: Any, ticker: str, ev: _Evaluation | None) -> None:
        key = self._key(as_of)
        if key != self._evals_as_of:
            self._evals_as_of, self._evals = key, {}
        if ev is None:
            self._evals.pop(ticker, None)
        else:
            self._evals[ticker] = ev

    def _signal_exit(self, ticker: str, ev: _Evaluation | None, picked: set[str]) -> bool:
        if ev is not None and ev.exit:
            return True
        return self.spec.exit_when_entry_false and ticker not in picked

    def _price_exit(self, ticker: str, price: float | None, ev: _Evaluation | None) -> bool:
        """Whether the stop-loss, the trailing stop or the take-profit sells
        it: from the price and what was paid, with no score."""
        ref = self._entry_refs.get(ticker)
        if ref is None or not price or price <= 0:
            return False
        risk = self.spec.risk
        if risk.stop_loss_pct is not None and price <= ref * (1.0 - risk.stop_loss_pct):
            return True
        if self._trailing_stop_hit(ticker, float(price), ev):
            return True
        return risk.take_profit_pct is not None and price >= ref * (1.0 + risk.take_profit_pct)

    def _forget(self, ticker: str) -> None:
        for kept in (self._entry_refs, self._trails, self._ref_days, self._followed):
            kept.pop(ticker, None)

    def _lake(self) -> Any:
        return self._last_lake() if self._last_lake is not None else None

    def _could_buy(self, ticker: str) -> bool:
        """Whether this rule could have bought ``ticker``. In a book that
        strategies share, its price stops leave alone what another one
        bought outside its universe. Without a lake nobody can tell the
        asset class, and the stop stays on."""
        if self._tickers and ticker not in self._tickers:
            return False
        lake = self._lake()
        return lake is None or self._in_universe(ticker, lake)

    def _say_once(self, event: str, ticker: str, as_of: Any, **facts: Any) -> None:
        if ticker not in self._unexplained:
            self._unexplained.add(ticker)
            _log.warning(event, ticker=ticker, as_of=iso(as_of), **facts)

    def _take_entry(self, ticker: str, entry: PositionEntry | None, as_of: Any) -> None:
        """Count ``ticker``'s stops from the price its book paid, and raise
        its trail by the bars since (see the module doc)."""
        if entry is None or entry.price is None or entry.opened_at is None:
            # the same guess every time, whatever this instance remembers
            self._forget(ticker)
            self._restore_entry(ticker, as_of)
            fallback = "signal" if ticker in self._entry_refs else "no price stop"
            self._say_once("rule_strategy.entry_unknown", ticker, as_of, fallback=fallback)
            return
        paid = entry.price / entry.unit
        followed = self._followed.get(ticker)
        if (
            followed is None
            or followed.price != paid
            or followed.opened_at != entry.opened_at
            or ticker not in self._trails
        ):
            followed = _Followed(paid, entry.opened_at)
            self._entry_refs[ticker] = paid
            self._trails[ticker] = [paid, -math.inf]
        self._followed[ticker] = followed
        if self.spec.risk.has_trailing_stop:
            self._catch_up(ticker, followed, as_of)

    def _catch_up(self, ticker: str, followed: _Followed, as_of: Any) -> None:
        """Raise the trail by every decision bar that closed since the buy
        and is not in it yet: the high-water mark by its close, the stop by
        the width a decision on that bar read. All of it in today's shares."""
        lake = self._lake()
        if lake is None:
            # nothing to read the bars from: the trail starts at this close
            self._say_once("rule_strategy.high_unknown", ticker, as_of)
            return
        cache = self._bar_caches.for_lake(lake)
        step = current_decision_interval() or self._interval
        count = cache.bar_count(ticker, step, as_of)
        unread = count - (followed.seen or 0)
        if unread <= 0:
            return
        stamps, columns = cache.last_n_arrays(ticker, step, as_of, unread, ("close",), basis="raw")
        # the bar the buy filled in closed after it, so it counts
        opened = np.datetime64(followed.opened_at - step.to_timedelta(), "us")
        first = 0 if followed.seen else int(np.searchsorted(stamps, opened, side="right"))
        shares = self._later_splits(lake, ticker, stamps)
        per_year = periods_per_year(self._asset_class(ticker, lake), self._interval)  # type: ignore[arg-type]
        trail = self._trails[ticker]
        for i in range(first, len(stamps)):
            trail[0] = max(trail[0], float(columns["close"][i]) / shares[i])
            seen_then = cache.last_n_bars(ticker, self._interval, stamps[i].item(), self._window)
            width = stop_width(self.spec.risk, seen_then, per_year)
            if width is not None:
                trail[1] = max(trail[1], trail[0] - width / shares[i])
        self._followed[ticker] = replace(followed, seen=count)

    @staticmethod
    def _later_splits(lake: Any, ticker: str, stamps: np.ndarray) -> np.ndarray:
        """For each bar of ``stamps`` the shares one of its shares became by
        the last one, so a raw price over it is in the last bar's shares."""
        out = np.ones(len(stamps), dtype=float)
        if len(stamps) < 2:
            return out  # nothing comes before the last bar
        days = stamps.astype("datetime64[D]")
        for event in LakeCorporateActions(lake).load([ticker]).for_ticker(ticker):
            ex_date = np.datetime64(event.ex_date, "D")
            if isinstance(event, Split) and ex_date <= days[-1]:
                out[days < ex_date] *= event.ratio
        return out

    def _follow_splits(self, as_of: Any) -> None:
        """Re-express each entry reference and trail in the shares of
        ``as_of``: ``decide`` gets raw prices, so a split since the
        reference was taken would read as a crash (or a jump)."""
        lake = self._lake()
        if lake is None or not self._ref_days:
            return
        today = as_datetime(as_of).date()
        actions = LakeCorporateActions(lake).load(sorted(self._ref_days))
        for ticker, since in list(self._ref_days.items()):
            factor = 1.0
            for event in actions.for_ticker(ticker):
                if isinstance(event, Split) and since < event.ex_date <= today:
                    factor *= event.ratio
            if factor != 1.0:
                if ticker in self._entry_refs:
                    self._entry_refs[ticker] /= factor
                trail = self._trails.get(ticker)
                if trail is not None:
                    self._trails[ticker] = [v / factor for v in trail]
            self._ref_days[ticker] = today

    def _trailing_stop_hit(self, ticker: str, price: float, ev: _Evaluation | None) -> bool:
        """Raise the high-water mark and the (never lowered) stop level,
        then test the close against it."""
        trail = self._trails.get(ticker)
        if trail is None:
            return False
        trail[0] = max(trail[0], price)
        if ev is not None and ev.stop_width is not None:
            trail[1] = max(trail[1], trail[0] - ev.stop_width)
        return price <= trail[1]

    def _restore_entry(self, ticker: str, as_of: Any) -> None:
        """Rebuild a held ticker's entry price, high-water mark and trailing
        stop from the bars before ``as_of`` (see the module doc)."""
        lake = self._lake()
        if lake is None or not self._in_universe(ticker, lake):
            return
        cache = self._bar_caches.for_lake(lake)
        bars = cache.last_n_bars(ticker, self._interval, as_of, REPLAY_BARS + self._window)
        n = len(bars)
        if n < 2:
            return
        first = max(0, n - 1 - REPLAY_BARS)
        memo = self._replay_prices(cache, lake, ticker, as_of, n, first)

        def window(i: int) -> Any:
            return bars.iloc[max(0, i + 1 - self._window) : i + 1]

        def on(i: int) -> bool:
            prices = memo.get(i, MISSING)
            if prices is None:
                return False
            rows = window(i)
            figures = self._figures(ticker, rows["timestamp"].iloc[-1], lake, rows, as_of)
            if isinstance(prices, dict):
                values = {**prices, **figure_values(self.spec, len(rows), figures)}
            else:
                values = snapshot(self.spec, rows, figures)
            if values is None or math.isnan(values[self.spec.rank.by][1]):
                return False
            if not evaluate(self.spec.entry, values):
                return False
            return self.spec.exit is None or not evaluate(self.spec.exit, values)

        # the latest signal run that started before this bar
        j = n - 2
        while j >= first and not on(j):
            j -= 1
        if j < first:
            return
        start = j
        while start > first and on(start - 1):
            start -= 1
        # the price a buyer paid follows splits, never dividends
        stamps, raw = cache.last_n_arrays(ticker, self._interval, as_of, n, ("close",), basis="raw")
        closes = raw["close"] / self._later_splits(lake, ticker, stamps)
        self._entry_refs[ticker] = float(closes[start])
        trail = [float(closes[start]), -math.inf]
        per_year = None
        if self.spec.risk.has_trailing_stop:
            per_year = periods_per_year(self._asset_class(ticker, lake), self._interval)  # type: ignore[arg-type]
        for k in range(start + 1, n - 1):
            trail[0] = max(trail[0], float(closes[k]))
            if per_year is not None:
                width = stop_width(self.spec.risk, window(k), per_year)
                if width is not None:
                    trail[1] = max(trail[1], trail[0] - width)
        self._trails[ticker] = trail
        # the bars are adjusted as of their last one: priced in today's shares
        self._ref_days[ticker] = as_datetime(as_of).date()

    def _replay_prices(
        self, cache: Any, lake: Any, ticker: str, as_of: Any, n: int, first: int
    ) -> dict[int, Any]:
        """The memo's price indicators for the replay's full windows, by row
        of the ``n`` bars read at ``as_of`` (all adjusted as of its last)."""
        full = [i for i in range(first, n - 1) if i + 1 >= self._window]
        if self._memo is None or not full:
            return {}
        end = cache.bar_count(ticker, self._interval, as_of)
        ends = [end - n + i + 1 for i in full]
        found = self._memo.windows(cache, lake, ticker, self._interval, ends, anchor=end - 1)
        return dict(zip(full, found, strict=True))

    def _figures(
        self, ticker: str, as_of: Any, lake: Any, bars: Any, adjusted_to: Any = None
    ) -> FundamentalLookup | None:
        """The company's figures at the bars of a window: the last bar as
        known at ``as_of``, an earlier one as known on that bar. The closes
        are in the shares of ``adjusted_to`` (default ``as_of``)."""
        if not self.spec.uses_fundamentals:
            return None
        priced_on = as_datetime(adjusted_to if adjusted_to is not None else as_of).date()
        known: dict[int, Mapping[str, float | None]] = {}

        def at(position: int) -> Mapping[str, float | None]:
            stamp = as_datetime(bars["timestamp"].iloc[position])
            when = as_datetime(as_of) if position == -1 else stamp
            if not is_recent(stamp, when):
                return {}
            close = float(bars["close"].iloc[position])
            return self._fundamentals.metrics(ticker, when, lake, price=close, priced_on=priced_on)

        def lookup(kind: str, position: int) -> float:
            if position not in known:
                known[position] = at(position)
            value = known[position].get(kind)
            return math.nan if value is None else float(value)

        return lookup

    def _in_universe(self, ticker: str, lake: Any) -> bool:
        if self._tickers and ticker not in self._tickers:
            return False
        return self._asset_class(ticker, lake) in self.applicable_asset_classes

    def _asset_class(self, ticker: str, lake: Any) -> str:
        """The ticker's asset class; ``equity`` (the default class) when the
        lake has no instrument profile for it. Read once a run: every
        decision has its own view of the lake, and all of them share the
        run's session (REQ-FLOW-SPEED-1)."""
        try:
            cache = self._classes.setdefault(memo_scope(lake), {})
        except TypeError:
            cache = {}
        if ticker not in cache:
            lookup = getattr(lake, "get_asset_classes", None)
            cache[ticker] = lookup([ticker]).get(ticker) if callable(lookup) else None
        return cache[ticker] or "equity"

    def _order(self, side: str, ticker: str, qty: float, as_of: Any) -> Order:
        return Order(
            client_id=f"{self.id}:{side}:{ticker}:{iso(as_of)}",
            ticker=ticker,
            side=side,  # type: ignore[arg-type]
            quantity=float(qty),
            order_type="market",
            strategy_id=self.id,
        )
