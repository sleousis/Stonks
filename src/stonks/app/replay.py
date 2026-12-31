"""The replay of recent sessions for the service layer (roadmap 23.15).

:func:`run_replay` replays strategies over the tick universe
(``[production].universe`` on the day). The live stage gate adds it as the
``recent_replay`` check of every promotion, and the subscription service
runs it before an approve or auto subscription starts or restarts.

A page that only shows the check goes through :class:`KeptReplays`: the
cards of one page share one replay. A switch that depends on it (a
promotion, a subscription) always replays again.
"""

from __future__ import annotations

import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Hashable, Sequence
from datetime import UTC, date, datetime

from stonks.app.context import AppContext
from stonks.app.last_known import SingleFlight
from stonks.lab.dataset import listed_tickers
from stonks.production.live.gates import GateCheck
from stonks.production.live.replay import ReplayReport, recent_sessions, replay_check
from stonks.store.state import SqliteState

#: How long a page may show a replay that already ran.
KEEP_SECONDS = 60.0
#: Books kept at once.
_MAX_KEPT = 32


class KeptReplays:
    """Replays for pages that show them: one run at a time for the same
    strategies, names, sessions and settings, and its report for
    :data:`KEEP_SECONDS`. A replay that ran out of time or failed is never
    kept."""

    def __init__(self, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._kept: OrderedDict[Hashable, tuple[float, ReplayReport]] = OrderedDict()
        self._flight: SingleFlight[ReplayReport] = SingleFlight(wait_seconds=0.0)

    def get(self, key: Hashable, run: Callable[[], ReplayReport]) -> ReplayReport:
        def once() -> ReplayReport:
            with self._lock:
                hit = self._kept.get(key)
            if hit is not None and self._clock() - hit[0] < KEEP_SECONDS:
                return hit[1]
            report = run()
            if not report.timed_out:
                with self._lock:
                    self._kept[key] = (self._clock(), report)
                    self._kept.move_to_end(key)
                    while len(self._kept) > _MAX_KEPT:
                        self._kept.popitem(last=False)
            return report

        # the run has its own time limit, so whoever joins it needs none
        return self._flight.run(key, once, what="the replay", poll=lambda: None)


def run_replay(
    context: AppContext,
    state: SqliteState,
    strategy_ids: Sequence[str],
    *,
    as_of: date | None = None,
    kept: KeptReplays | None = None,
) -> ReplayReport:
    """Replay ``strategy_ids`` now. With ``kept`` (a page that only shows
    the result) one that just ran for the same inputs will do."""
    from stonks.production.own_lists import names_of, own_lists
    from stonks.production.universe import EmptyUniverseError, production_tickers

    settings = context.settings
    day = as_of or datetime.now(UTC).date()
    with context.lake() as lake:
        try:
            universe = production_tickers(lake, settings.production.universe, day)
        except EmptyUniverseError:
            universe = []
        registry = context.registry_on(state)
        # a rule strategy reads only its own list among these names
        own = names_of(own_lists(registry, lake, day), set(strategy_ids))
        universe = list(dict.fromkeys([*universe, *own]))
        listed = listed_tickers(universe, settings.lab.benchmark)
        replay = settings.production.live.replay

        def run() -> ReplayReport:
            return replay_check(
                lake, registry, list(strategy_ids), universe, day, replay, listed=listed
            )

        if kept is None or not (replay.enabled and universe):
            return run()
        # a new parameter, model, name, session or setting is another replay
        strategies = [repr(h) for h in registry.list_all() if h.id in set(strategy_ids)]
        key = (
            tuple(strategy_ids),
            tuple(strategies),
            tuple(universe),
            tuple(listed),
            day,
            tuple(recent_sessions(lake, universe, day, replay.sessions)),
            replay.model_dump_json(),
        )
        return kept.get(key, run)


def replay_gate_check(report: ReplayReport) -> GateCheck:
    """The replay as a gate check (``None`` passed: shown, not blocking)."""
    detail = report.detail if report.passed is not None else f"unavailable: {report.detail}"
    return GateCheck("recent_replay", report.passed, detail, value=report.as_dict())


def book_strategies(state: SqliteState, portfolio_id: str) -> list[str]:
    """The strategies a portfolio's book trades (enabled paper, approve and
    auto subscriptions)."""
    rows = state.sql(
        "SELECT strategy_id FROM subscriptions WHERE portfolio_id = ? AND enabled = 1"
        " AND mode IN ('paper', 'approve', 'auto') ORDER BY strategy_id",
        [portfolio_id],
    )
    return [r["strategy_id"] for r in rows]
