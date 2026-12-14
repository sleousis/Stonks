"""Get a lab dataset's universe and data ready before the preflight.

A :class:`~stonks.lab.dataset.LabDataset` with a ``universe_id`` and no
tickers gets the members of that universe on any day of its window,
delisted names included (principle P14). An explicit ticker list is kept;
the preflight then reports members missing from it.

With a :class:`~stonks.ingest.ensure.DataEnsurer` (opt in), the missing
bars of those tickers (and of the reference and benchmark tickers) are fetched for the
window plus the strategy's warm-up. The preflight then judges the data
the run will really read.

The spans of the universe whose key holds a later company's bars (a
reused ticker, ``universes.member_series``) are found once, after any
fetch, and kept on the dataset: the preflight reports them and every
backtest of the run drops them.

An intraday dataset is then split by whole sessions (roadmap 21.3.1, see
``lab.dataset``): its ``sessions`` are the days the universe has bars.
"""

from __future__ import annotations

import dataclasses
from datetime import timedelta
from typing import Any

from stonks.backtest.benchmark import normalize_spec
from stonks.lab.dataset import LabDataset, embargo_calendar_days
from stonks.lab.ensure_shortfall import EnsureShortfall
from stonks.lab.universe import resolve_window
from stonks.logging import get_logger
from stonks.strategies.base import strategy_data_tickers

_log = get_logger("stonks.lab.universe_data")


def prepare_dataset(
    dataset: LabDataset, *, ensurer: Any = None, strategy: Any = None
) -> tuple[LabDataset, Any]:
    """The dataset with its universe resolved, and the ensure report
    (``None`` without an ensurer). An unknown universe id is left for the
    preflight to report. A fetch that fails as a whole raises: see
    :func:`prepare_or_warn`."""
    universe_id = getattr(dataset, "universe_id", None)
    if universe_id and not dataset.universe and dataset.lake is not None:
        try:
            members = resolve_window(dataset.lake, universe_id, dataset.start, dataset.end)
        except KeyError as exc:
            _log.warning("lab.universe.unknown", universe_id=universe_id, error=str(exc))
        else:
            dataset = dataclasses.replace(dataset, universe=members)
            _log.info("lab.universe.resolved", universe_id=universe_id, members=len(members))
    if ensurer is None or not dataset.universe:
        return by_session(with_reused_members(dataset)), None
    # reference tickers are read but never traded: they need data too
    tickers = [*dataset.universe, *dataset.reference_tickers, *strategy_data_tickers(strategy)]
    spec = normalize_spec(getattr(dataset, "benchmark", None))
    if spec is not None and spec not in ("auto", "ew"):
        tickers.append(spec)
    warmup = int(getattr(strategy, "required_history_bars", 0) or 0)
    start = dataset.start - timedelta(days=embargo_calendar_days(warmup, dataset.interval))
    report = ensurer.ensure(list(dict.fromkeys(tickers)), start, dataset.end, dataset.interval)
    return by_session(with_reused_members(dataset)), report


def prepare_or_warn(
    dataset: LabDataset, *, ensurer: Any = None, strategy: Any = None
) -> tuple[LabDataset, Any, EnsureShortfall | None]:
    """:func:`prepare_dataset` for a run that goes on when the fetch fails
    (REQ-DATA-ENS-10): the dataset, the ensure report, and what the fetch
    could not get, for the preflight to name."""
    failure: EnsureShortfall | None = None

    class _Guarded:
        def ensure(self, *args: Any, **kwargs: Any) -> Any:
            nonlocal failure
            try:
                return ensurer.ensure(*args, **kwargs)
            except Exception as exc:
                _log.warning("lab.ensure.failed", error=str(exc), error_type=type(exc).__name__)
                failure = EnsureShortfall.of_error(exc)
                return None

    dataset, report = prepare_dataset(
        dataset, ensurer=_Guarded() if ensurer is not None else None, strategy=strategy
    )
    return dataset, report, failure or EnsureShortfall.of_report(report)


def with_reused_members(dataset: LabDataset) -> LabDataset:
    """``dataset`` with its ``reused_members`` found in the lake, when it
    names a universe and has not looked them up yet."""
    universe_id = getattr(dataset, "universe_id", None)
    lake = getattr(dataset, "lake", None)
    if (
        not universe_id
        or lake is None
        or not dataset.universe
        or getattr(dataset, "reused_members", ()) is not None
    ):
        return dataset
    from stonks.universes.member_series import find_reused

    reused = tuple(find_reused(lake, universe_id, list(dataset.universe), dataset.end))
    if reused:
        _log.warning(
            "lab.universe.reused_ticker",
            universe_id=universe_id,
            tickers=sorted({r.ticker for r in reused}),
        )
    return dataclasses.replace(dataset, reused_members=reused)


def by_session(dataset: LabDataset) -> LabDataset:
    """An intraday ``dataset`` split by the sessions its universe has bars
    on (see the module doc); any other dataset as it is. When the lake
    holds too few sessions the calendar split stays and a warning is
    logged (the preflight reports the missing data)."""
    interval = getattr(dataset, "interval", None)
    if (
        interval is None
        or not interval.is_intraday
        or getattr(dataset, "sessions", ())
        or getattr(dataset, "lake", None) is None
        or not dataset.universe
    ):
        return dataset
    try:
        out = dataset.with_sessions()
    except ValueError as exc:
        _log.warning("lab.sessions.unusable", error=str(exc))
        return dataset
    if out is not dataset:
        _log.info("lab.sessions.split", sessions=len(out.window_sessions))
    return out
