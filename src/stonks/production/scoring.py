"""Parallel scoring for the signal phase (roadmap 15.5, S5; design section 5).

The signal phase scores every strategy once per tick for everyone, so on a
large catalog and universe it is the tick's CPU-bound part. Strategies that
opt in with ``parallel_scoring = True`` (their ``estimate_return`` keeps no
per-day state that ``decide`` reads) are scored in worker processes through
the one process pool, :func:`stonks.lab.parallel.run_tasks`:

- one task per strategy and chunk of up to :data:`CHUNK` tickers;
- workers read a read-only :class:`~stonks.lab.parallel.LakeSnapshot` built
  for the tick (the universe plus each strategy's ``reference_tickers``, up
  to ``as_of``), so the lake keeps its one writer and nothing changes under
  the run;
- results are merged back in universe order, so the scores equal the
  serial path's, and so does what could not be scored: a worker scores
  through the same :func:`~stonks.strategies.soft_fail.score_tickers`.

Strategies that don't opt in are scored in the tick's process, by the very
instance that later decides (``StrategyPool``).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from datetime import date
from typing import Any

from stonks.core.interval import Interval
from stonks.core.protocols import Strategy
from stonks.logging import get_logger
from stonks.store.lake import DuckDBLake
from stonks.store.pit import PitSession
from stonks.strategies.soft_fail import ScoreFailure, TickerScorer, score_tickers

_log = get_logger("stonks.production.scoring")

#: Tickers per worker task.
CHUNK = 250


def parallel_safe(strategy: Strategy) -> bool:
    return bool(getattr(strategy, "parallel_scoring", False))


def score_in_workers(
    lake: DuckDBLake,
    strategies: Mapping[str, Strategy],
    tickers: Mapping[str, Sequence[str]],
    *,
    as_of: date,
    threshold: float,
    workers: int,
    check: Callable[[], None] | None = None,
) -> dict[str, tuple[dict[str, float], ScoreFailure | None]]:
    """Per strategy, ``ticker -> expected return`` (above ``threshold``)
    over its ``tickers`` and what could not be scored, from ``workers``
    processes. Raises what building the snapshot or the pool raises.
    ``check`` raises to stop the run (the tick's time limit)."""
    from stonks.lab.parallel import LakeSnapshot, PortableStrategy, run_tasks

    universe = list(dict.fromkeys(t for ts in tickers.values() for t in ts))
    extra = [t for s in strategies.values() for t in getattr(s, "reference_tickers", ()) or ()]
    tasks: list[tuple[str, Any, list[str], float, date]] = []
    for sid, strategy in strategies.items():
        portable = PortableStrategy(strategy)
        names = list(tickers.get(sid, ()))
        for start in range(0, len(names), CHUNK):
            tasks.append((sid, portable, names[start : start + CHUNK], threshold, as_of))
    found: dict[str, dict[str, float]] = {sid: {} for sid in strategies}
    failed: dict[str, list[ScoreFailure]] = {sid: [] for sid in strategies}
    if not tasks:
        return {sid: ({}, None) for sid in strategies}
    with LakeSnapshot.build(lake, [*universe, *extra], end=as_of) as snapshot:
        results = run_tasks(
            _score_chunk, tasks, setup=_open_snapshot, payload=str(snapshot.path),
            max_workers=workers, checkpoint=check,
        )  # fmt: skip
    for sid, scores, failure in results:
        found[sid].update(scores)
        if failure is not None:
            failed[sid].append(failure)
    out: dict[str, tuple[dict[str, float], ScoreFailure | None]] = {}
    for sid, scores in found.items():  # universe order, like the serial path
        asked = tickers.get(sid, ())
        order = {t: i for i, t in enumerate(asked)}
        ordered = dict(sorted(scores.items(), key=lambda kv: order[kv[0]]))
        out[sid] = ordered, ScoreFailure.join(failed[sid], asked)
    _log.info("scoring.parallel", strategies=len(strategies), tasks=len(tasks), workers=workers)
    return out


def _open_snapshot(path: str) -> DuckDBLake:
    return DuckDBLake(path, read_only=True)


def _score_chunk(
    lake: DuckDBLake, task: tuple[str, Any, list[str], float, date]
) -> tuple[str, dict[str, float], ScoreFailure | None]:
    from stonks.strategies._common import decision_interval

    sid, portable, names, threshold, as_of = task
    # the same point-in-time view the serial path scores through (BL-49)
    view = PitSession(lake).at(as_of, decision_interval=Interval.DAY_1)
    scorer = TickerScorer(portable.strategy, strategy_id=sid)
    with decision_interval(Interval.DAY_1):
        estimates, failure = score_tickers(scorer, names, as_of, view)
    return sid, {t: r for t, r in estimates.items() if r > threshold}, failure
