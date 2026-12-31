"""The signal phase of a tick (BL-12, W2.1).

``Ranker`` scores the strategies of one registry status (``active`` by
default, ``shadow`` for the model books) over the universe, once per tick.
:meth:`Ranker.score` returns a :class:`SignalSet`: one raw
``ticker -> expected return`` map per strategy (above the threshold, in
registry then universe order) plus the strategy instances that computed
them. :meth:`Ranker.rank` keeps the flat list sorted descending by expected
return, for callers that want the old view.

:class:`StrategyPool` hands those instances to whatever decides next (each
portfolio's construction, the model books). The instance that scored is the
one that decides, so per-day state a strategy computes in
``estimate_return`` (StocksOnTheMove's ATRs and index filter, a rule
strategy's evaluations) reaches its ``decide``. When several consumers
decide with one strategy, each later one gets a copy taken before the first
decided, so state a ``decide`` keeps (entry prices, ...) never leaks from
one portfolio into another.

Point in time (BL-49): strategies score through a
``stonks.store.pit.PointInTimeLake`` of the tick date, never the lake
itself, and :attr:`SignalSet.views` keeps each strategy's view alive for the
``decide`` calls that follow. A view lists the names the run was asked for
and the tickers its strategy declares, as in the lab, so a strategy that
ranks never ranks the rest of the lake (REQ-PORT-TICK-25). With
``universe_id`` (the tick trades a stored universe) a ticker that is not a
member on the tick date is not scored.

A failed score is never "no opinion", which would sell what the strategy
holds. Every strategy is scored through the shared
:class:`~stonks.strategies.soft_fail.TickerScorer`, in this process and in
worker processes alike. A strategy that could not be scored at all (it did
not load, its sandbox worker stopped, it raised on every ticker) is left out
of ``scores`` and named in :attr:`SignalSet.unscored`, and one that raised on
some tickers is in both, so whoever decides holds those positions
(:mod:`stonks.portfolio.unscored`). The same holds when the prices of every
name a strategy chooses from stopped: that is a price update that failed, not
a market where every name stopped trading, so it is not scored on it.

Shorts (roadmap 16.3): with ``allow_short`` the ranker also keeps the
negative scores (``score < -threshold``) of strategies that support shorts,
in :attr:`SignalSet.shorts`, apart from ``scores``. Long-only books read
``scores`` exactly as before; a book that may short reads
:meth:`SignalSet.for_book`. Strategies that may short are scored serially.
"""

from __future__ import annotations

import copy
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from functools import partial
from typing import Any, Literal

import pandas as pd

from stonks.backtest.costs import CostModelSettings
from stonks.core.interval import Interval
from stonks.core.protocols import Strategy
from stonks.logging import get_logger
from stonks.production.own_lists import OwnList
from stonks.registry.store import StrategyRegistry
from stonks.store.bars import prices_relation, read_without_damaged
from stonks.store.lake import DuckDBLake
from stonks.store.pit import PitSession, PointInTimeLake
from stonks.strategies._common import is_recent, strategy_view
from stonks.strategies.costs import bind_costs
from stonks.strategies.soft_fail import ScoreFailure, TickerScorer, score_tickers

_log = get_logger("stonks.production.ranker")

RankedPick = tuple[float, str, str]


@dataclass(frozen=True)
class Pick:
    expected_return: float
    strategy_id: str
    ticker: str


@dataclass(frozen=True)
class SignalSet:
    """What the signal phase produced for one ``as_of``.

    - ``scores``: ``strategy_id -> ticker -> raw expected return`` for every
      strategy that was scored, in registry order; tickers in universe order.
      An empty map means the strategy was scored and has no opinion today.
    - ``unscored``: ``strategy_id -> what could not be scored``. A strategy
      that failed as a whole is here and not in ``scores``.
    - ``instances``: the strategy objects that computed ``scores``.
    - ``shorts``: ``strategy_id -> ticker -> negative score`` of strategies
      that support shorts, only when the ranker ran with ``allow_short``.
    """

    as_of: date
    scores: Mapping[str, Mapping[str, float]] = field(default_factory=dict)
    instances: Mapping[str, Strategy] = field(default_factory=dict)
    shorts: Mapping[str, Mapping[str, float]] = field(default_factory=dict)
    unscored: Mapping[str, ScoreFailure] = field(default_factory=dict)
    #: The universe the scores are ordered by (merges keep this order).
    universe: tuple[str, ...] = ()
    #: The point-in-time view (BL-49) that lists the run's names and nothing
    #: a single strategy declares.
    lake_view: Any = field(default=None, compare=False, repr=False)
    #: ``strategy_id -> the view it scored through``: ``lake_view``, or one
    #: that lists the tickers the strategy declares too.
    views: Mapping[str, Any] = field(default_factory=dict, compare=False, repr=False)

    @property
    def strategy_ids(self) -> list[str]:
        """Every strategy the ranker was asked to score, the ones it could
        not score last."""
        return list(dict.fromkeys((*self.scores, *self.unscored)))

    def for_book(self, allow_short: bool) -> dict[str, dict[str, float]]:
        """The scores a book reads: ``scores`` for a long-only book, plus
        ``shorts`` in universe order for a book that may short."""
        if not allow_short or not self.shorts:
            return {sid: dict(s) for sid, s in self.scores.items()}
        rank = {t: i for i, t in enumerate(self.universe)}
        out: dict[str, dict[str, float]] = {}
        for sid, longs in self.scores.items():
            merged = {**longs, **self.shorts.get(sid, {})}
            out[sid] = dict(sorted(merged.items(), key=lambda kv: rank.get(kv[0], len(rank))))
        return out

    def ranked(self, strategy_ids: Sequence[str] | None = None) -> list[RankedPick]:
        """``(expected_return, strategy_id, ticker)`` sorted descending (a
        stable sort, so ties keep registry then universe order), optionally
        only for ``strategy_ids``."""
        wanted = None if strategy_ids is None else set(strategy_ids)
        picks = [
            (r, sid, ticker)
            for sid, scores in self.scores.items()
            if wanted is None or sid in wanted
            for ticker, r in scores.items()
        ]
        picks.sort(key=lambda p: p[0], reverse=True)
        return picks

    def merged(self, other: SignalSet) -> SignalSet:
        return SignalSet(
            as_of=self.as_of,
            scores={**self.scores, **other.scores},
            instances={**self.instances, **other.instances},
            shorts={**self.shorts, **other.shorts},
            unscored={**self.unscored, **other.unscored},
            universe=tuple(dict.fromkeys((*self.universe, *other.universe))),
            lake_view=self.lake_view,
            views={**self.views, **other.views},
        )


def _no_check() -> None:
    """No time limit."""


class Ranker:
    def __init__(
        self,
        registry: StrategyRegistry,
        lake: DuckDBLake,
        universe: Sequence[str],
        threshold: float = 0.0,
        status: Literal["active", "shadow"] = "active",
        workers: int = 1,
        min_parallel_estimates: int = 2000,
        allow_short: bool = False,
        universe_id: str | None = None,
        loaders: Mapping[str, Callable[[], Strategy]] | None = None,
        costs: CostModelSettings | None = None,
        check: Callable[[], None] | None = None,
        session: PitSession | None = None,
        own: Mapping[str, OwnList] | None = None,
    ) -> None:
        """``universe_id``: the stored universe the tick trades; names that
        are not members on the tick date are not scored. ``workers`` > 1 scores the strategies that opt in with
        ``parallel_scoring`` in worker processes (``production.scoring``),
        once they need at least ``min_parallel_estimates`` estimates in all
        (below that a pool costs more than it saves). ``allow_short`` keeps
        the short scores of strategies that support shorts (module doc).
        ``loaders`` scores these ``id -> loader`` instead of the registry's
        strategies of ``status`` (the model version books, roadmap 22.6).
        ``costs`` is bound to every strategy loaded (22.10,
        :mod:`stonks.strategies.costs`). ``check`` runs before every
        strategy and estimate and raises to stop the whole ranking (the
        tick's time limit): a failed estimate only drops its ticker, a
        stopped ranking must never read as "no opinion". ``session`` is the
        tick's point-in-time session: rankers that share it share one bar
        cache, so a ticker is read once per tick (performance plan row 1).
        It lists the names a strategy that ranks sees, besides the tickers
        that strategy declares (REQ-PORT-TICK-25). ``None`` opens one per
        :meth:`rank`, which lists the universe. ``own``: the strategies that
        choose from a stored universe of their own (REQ-FLOW-BLOCK-20). Each
        is scored over that list and nothing else, and one whose list is
        empty is not scored, so what it holds stays."""
        self._own = dict(own or {})
        self._session = session
        self._check = check or _no_check
        self._loaders = None if loaders is None else dict(loaders)
        self._costs = costs
        self._allow_short = allow_short
        self._workers = workers
        self._min_parallel = min_parallel_estimates
        self._registry = registry
        self._status = status
        self._lake = lake
        self._universe = list(universe)
        self._universe_id = universe_id
        self._threshold = threshold
        #: The last :meth:`rank`'s per-strategy view.
        self.signals: SignalSet | None = None

    def score(self, as_of: date) -> SignalSet:
        """Score every strategy of this status once; see :class:`SignalSet`."""
        self.rank(as_of=as_of)
        assert self.signals is not None
        return self.signals

    def rank(self, as_of: date) -> list[RankedPick]:
        session = self._session
        if session is None:
            session = PitSession(self._lake, listed=self._universe, traded=self._universe)
        view = session.at(as_of, decision_interval=Interval.DAY_1)
        by_names: dict[tuple[str, ...] | None, PointInTimeLake] = {view.listed: view}
        views: dict[str, PointInTimeLake] = {}
        universe = self._members(view, as_of)
        sources: list[tuple[str, Callable[[], Strategy], str]]
        if self._loaders is not None:
            sources = [(sid, load, sid) for sid, load in self._loaders.items()]
        else:
            sources = [
                (h.id, partial(self._registry.load, h.id), h.class_path)
                for h in self._registry.list_all(status=self._status)
            ]
        # Resolve asset classes once per tick. Tickers without an
        # ``instruments`` row are treated as "asset class unknown" and
        # skipped with a single warning per tick — defaulting to equity
        # would route non-equity tickers (whose profile fetch may have
        # failed) to equity-only strategies, masking real ingestion
        # problems. To re-enable an unknown ticker, run
        # ``stonks ingest metadata`` for it.
        everyone = list(
            dict.fromkeys(
                [
                    *universe,
                    *(t for sid, *_ in sources if (o := self._own.get(sid)) for t in o.asked),
                ]
            )
        )
        asset_classes = self._lake.get_asset_classes(everyone)
        unknown_universe = [t for t in everyone if t not in asset_classes]
        if unknown_universe:
            _log.warning(
                "ranker.unknown_asset_class.skipped",
                tickers=unknown_universe,
                count=len(unknown_universe),
                hint="run `stonks ingest metadata` to populate instrument profiles",
            )
        scores: dict[str, dict[str, float]] = {}
        shorts: dict[str, dict[str, float]] = {}
        instances: dict[str, Strategy] = {}
        unscored: dict[str, ScoreFailure] = {}
        for sid, load, class_path in sources:
            self._check()
            mine = self._own.get(sid)
            if mine is not None and not mine.names:
                unscored[sid] = ScoreFailure("the list it chooses from has no names on this day")
                continue
            # One broken strategy (renamed class path, corrupt artifact, …)
            # must not take down the whole tick; name it and keep ranking.
            try:
                strategy = load()
                own = strategy_view(
                    session,
                    strategy,
                    as_of,
                    decision_interval=Interval.DAY_1,
                    names=None if mine is None else mine.names,
                )
            except Exception as exc:
                _log.warning(
                    "ranker.strategy_load.failed",
                    strategy_id=sid,
                    class_path=class_path,
                    error=str(exc),
                )
                unscored[sid] = ScoreFailure.of(exc)
                continue
            views[sid] = own if mine is not None else by_names.setdefault(own.listed, own)
            instances[sid] = bind_costs(strategy, self._costs)
        outages: dict[tuple[str, ...], ScoreFailure | None] = {}
        for sid in list(instances):
            names = tuple(self._names(sid, universe))
            if names not in outages:
                outages[names] = self._prices_stopped(names, as_of)
            if (outage := outages[names]) is not None:
                unscored[sid] = outage
                del instances[sid]
        parallel = self._score_parallel(instances, as_of, asset_classes, universe, views)
        for sid, strategy in instances.items():
            short: dict[str, float] = {}
            if sid in parallel:
                longs, failure = parallel[sid]
            else:
                longs, short, failure = self._score_one(
                    sid, strategy, as_of, asset_classes, self._names(sid, universe), views[sid]
                )
            if failure is not None:
                unscored[sid] = failure
                if failure.whole:
                    continue
            scores[sid] = longs
            if short:
                shorts[sid] = short
        self._check()  # the last estimates may have been cut short
        self.signals = SignalSet(
            as_of=as_of,
            scores=scores,
            instances=instances,
            shorts=shorts,
            unscored=unscored,
            universe=tuple(everyone),
            lake_view=view,
            views=views,
        )
        return self.signals.ranked()

    def _prices_stopped(self, universe: Sequence[str], as_of: date) -> ScoreFailure | None:
        """The failure of a strategy that chooses from ``universe`` when
        several of its names have daily bars and none has a recent one.
        ``None`` while one of them still trades. One name alone may well have
        stopped trading, so it is scored, and what it held can still be
        sold."""
        if len(universe) < 2:
            return None
        rows, _ = read_without_damaged(
            self._lake,
            universe,
            "1d",
            lambda names: self._lake.sql(
                "SELECT count(DISTINCT ticker) AS names, max(date) AS last"
                f" FROM {prices_relation(self._lake, names)}"
                " WHERE ticker = ANY(?) AND date <= ?",
                [names, as_of],
            ),
        )
        last = rows["last"].iloc[0]
        if int(rows["names"].iloc[0]) < 2 or is_recent(pd.Timestamp(last), as_of):
            return None
        day = pd.Timestamp(last).date().isoformat()
        _log.warning("ranker.prices_stopped", last_bar=day, as_of=as_of.isoformat())
        return ScoreFailure(error=f"no daily price of any name since {day}")

    def _members(self, view: Any, as_of: date) -> list[str]:
        """The universe, less names that are not members of ``universe_id``
        on ``as_of`` (read point in time)."""
        if self._universe_id is None:
            return list(self._universe)
        try:
            members = set(view.members_as_of(self._universe_id, as_of))
        except AttributeError:
            _log.warning("ranker.membership_unavailable", universe_id=self._universe_id)
            return list(self._universe)
        dropped = [t for t in self._universe if t not in members]
        if dropped:
            _log.info("ranker.not_members.skipped", universe_id=self._universe_id, tickers=dropped)
        return [t for t in self._universe if t in members]

    def _names(self, strategy_id: str, universe: Sequence[str]) -> Sequence[str]:
        """The names ``strategy_id`` is scored on: its own list, or the run's."""
        mine = self._own.get(strategy_id)
        return universe if mine is None else mine.asked

    def _tickers_for(
        self, strategy: Strategy, asset_classes: Mapping[str, str], universe: Sequence[str]
    ) -> list[str]:
        allowed = set(getattr(strategy, "applicable_asset_classes", ("equity",)))
        return [t for t in universe if asset_classes.get(t) in allowed]

    def _score_parallel(
        self,
        instances: Mapping[str, Strategy],
        as_of: date,
        asset_classes: Mapping[str, str],
        universe: Sequence[str],
        views: Mapping[str, PointInTimeLake],
    ) -> dict[str, tuple[dict[str, float], ScoreFailure | None]]:
        """Scores and failures of the opted-in strategies from worker
        processes, or ``{}`` when the pool isn't worth it (or fails: then
        the serial path scores them)."""
        from stonks.production.scoring import parallel_safe, score_in_workers

        if self._workers <= 1:
            return {}
        safe = {
            sid: s for sid, s in instances.items() if parallel_safe(s) and not self._shorts_for(s)
        }
        tickers = {
            sid: self._tickers_for(s, asset_classes, self._names(sid, universe))
            for sid, s in safe.items()
        }
        if not safe or sum(len(t) for t in tickers.values()) < self._min_parallel:
            return {}
        try:
            return score_in_workers(
                self._lake, safe, tickers, as_of=as_of, threshold=self._threshold,
                workers=self._workers, check=self._check,
                listed={sid: views[sid].listed for sid in safe},
            )  # fmt: skip
        except Exception as exc:
            self._check()
            _log.warning("ranker.parallel_scoring.failed", error=str(exc),
                         error_type=type(exc).__name__)  # fmt: skip
            return {}

    def _score_one(
        self,
        strategy_id: str,
        strategy: Strategy,
        as_of: date,
        asset_classes: Mapping[str, str],
        universe: Sequence[str],
        lake: Any,
    ) -> tuple[dict[str, float], dict[str, float], ScoreFailure | None]:
        """``(scores above the threshold, short scores below -threshold,
        what could not be scored)``; the second is empty unless this
        strategy may short here."""
        tickers = self._tickers_for(strategy, asset_classes, universe)
        scorer = TickerScorer(strategy, strategy_id=strategy_id)
        estimates, failure = score_tickers(scorer, tickers, as_of, lake, check=self._check)
        out = {t: r for t, r in estimates.items() if r > self._threshold}
        shorts: dict[str, float] = {}
        if self._shorts_for(strategy):
            shorts = {t: r for t, r in estimates.items() if r < -self._threshold and t not in out}
        return out, shorts, None if failure is None else failure.over(tickers)

    def _shorts_for(self, strategy: Strategy) -> bool:
        return self._allow_short and bool(getattr(strategy, "supports_short", False))


class StrategyPool:
    """The strategy instances of one tick, handed to each consumer that
    decides with them (see the module doc).

    ``expect(sid, n)`` declares how many consumers will decide with ``sid``.
    The first :meth:`checkout` returns the scoring instance itself; when more
    consumers are expected, a copy is taken first and every later checkout
    gets its own copy of it. A strategy the signal phase didn't score (e.g.
    the owner of holdings in an exit-only decision) is loaded from the
    registry, and a load error propagates to the caller.
    """

    def __init__(
        self, registry: StrategyRegistry, lake: Any, costs: CostModelSettings | None = None
    ) -> None:
        self._registry = registry
        self._lake = lake
        #: Bound to every strategy the pool loads itself (22.10).
        self._costs = costs
        self._instances: dict[str, Strategy] = {}
        self._pristine: dict[str, Strategy] = {}
        self._expected: Counter[str] = Counter()
        self._uses: Counter[str] = Counter()

    def add(self, signals: SignalSet) -> None:
        for sid, instance in signals.instances.items():
            self._instances.setdefault(sid, instance)

    def expect(self, strategy_id: str, consumers: int = 1) -> None:
        self._expected[strategy_id] += consumers

    def checkout(self, strategy_id: str) -> Strategy:
        instance = self._instances.get(strategy_id)
        if instance is None:
            instance = bind_costs(self._registry.load(strategy_id), self._costs)
            self._instances[strategy_id] = instance
        if self._uses[strategy_id] == 0:
            # counted after the copy: when that fails it fails for every
            # book, and none decides with an instance that forgot the scoring
            if self._expected[strategy_id] > 1:
                self._pristine[strategy_id] = self._fork(strategy_id, instance)
            self._uses[strategy_id] += 1
            return instance
        self._uses[strategy_id] += 1
        base = self._pristine.get(strategy_id)
        if base is None:
            # More consumers than declared: the scoring instance may already
            # carry a decision's state, so copy the registry's instead.
            _log.warning("strategy_pool.unexpected_consumer", strategy_id=strategy_id)
            base = bind_costs(self._registry.load(strategy_id), self._costs)
            self._pristine[strategy_id] = base
        return self._fork(strategy_id, base)

    def _fork(self, strategy_id: str, instance: Strategy) -> Strategy:
        """A deep copy that shares the lake (never copied)."""
        return copy.deepcopy(instance, {id(self._lake): self._lake})
