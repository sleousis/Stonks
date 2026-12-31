"""Look-ahead, repeat and warm-up check (REQ-LAB-SURV-18, principle P12).

Every preset runs it on a few sampled days, so every lab run is checked.

The engine hands a strategy a point-in-time view at every decision, so a
strategy cannot read the future through it. A strategy can still peek in
other ways: it can keep the raw lake from ``fit``, reach the lake behind
the view, or learn future prices while fitting. This test catches all of
them from the outside, without reading the strategy's code:

1. Pick ``n_cuts`` decision bars spread evenly over the scoring window
   (the validation window by default), from its first bar and without its
   last, which often has no later data to remove. When none of them has a
   signal, look through up to 500 bars of the window (:data:`_PROBE_BARS`)
   for days that have one, so a strategy that rarely acts is checked where
   it acts.
2. For each cut point ``t``, build a fresh copy of the strategy on the
   whole lake and score every universe ticker at ``t``.
3. Build another fresh copy on a lake that holds only what was known at
   ``t``: bars of every interval up to the last one visible at the
   decision, and dated rows (filings, versions, dividends, macro prints,
   news, ...) up to the decision. A figure's first version stays even
   when it was seen later, as the view shows it then too (statement,
   macro and sector versions). Score the same tickers at ``t``.
4. A signal is a ticker where either side gave a score. It is a mismatch
   when the two scores differ (beyond ``tolerance``, relative) or only one
   side has a score. An honest strategy cannot tell the two lakes apart,
   so any mismatch means it used data from after ``t``, or its results are
   random.

Strategies with a ``fit`` of their own are fitted on each lake, so look-ahead
learned while fitting shows up too. ``fitted_cuts`` caps their cut points,
because each one costs two fits. Their days always come after the training
data, also with ``window="full"``: a day inside it would change what the fit
sees, not only what comes later.

The repeat check: steps 2 and 3 make every decision twice, so random results
(an unseeded model, a coin flip) always show as mismatches. Only when there
are some does the test ask again on the whole lake, up to :data:`_REPEATS`
times. An answer that changes with nothing removed is random, and the report
says that instead of look-ahead. Random results always
fail, whatever ``max_mismatch_share`` allows for hidden data.

The warm-up check keeps only the last ``warmup_bars`` bars before each cut
point (more when the strategy's ``required_history_bars`` says so) and
scores again. A score that moves by more than ``warmup_tolerance`` means
the strategy's value depends on how far back the data starts (an average
anchored at the first bar, a recursive filter that has not settled). It is
reported for information, and fails the test only when
``max_warmup_share`` is set. ``warmup_bars=0`` turns it off.

The test never writes to the run's lake: it works on one in-memory copy of
the universe's data, cut from the latest point backwards. The copy first
leaves out what is large and rarely read: bars finer than the decision
interval and the :data:`_LARGE_TABLES` the strategy does not declare. When a
signal differs there, the test starts again on a full copy, so a strategy is
never accused because of a table left out.

The idea comes from Freqtrade's look-ahead and recursive analysis. No code
was taken from it (GPL): see docs/design/open-source-adopt-or-build.md.
"""

from __future__ import annotations

import dataclasses
import math
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, ClassVar

import numpy as np
import pandas as pd

from stonks.core.cancel import checkpoint
from stonks.core.interval import Interval
from stonks.core.protocols import Strategy, SurvivalReport
from stonks.core.timeutil import day_end
from stonks.lab.dataset import ScoringWindow, data_tickers, scoring_window
from stonks.lab.lake_copy import copy_universe_lake
from stonks.lab.manifest import strategy_data_tables
from stonks.lab.survival.permutation import has_nontrivial_fit
from stonks.lab.tuning.base import fitted_strategy
from stonks.logging import get_logger
from stonks.store.bars import bars_relation
from stonks.store.lake import DuckDBLake
from stonks.store.pit import PitSession
from stonks.store.statement_versions import STATEMENT_KEY
from stonks.strategies._common import decision_interval

_log = get_logger("stonks.lab.survival.lookahead")

#: Never cut: bar bookkeeping, settings and membership (an exit dated
#: later reads as still open at a decision, so the view needs the row).
_UNCUT_TABLES = frozenset(
    {
        "bars",
        "bar_series",
        "bar_series_writes",
        "bar_partitions",
        "bar_fetch_ranges",
        "stream_bars",
        "lake_settings",
        "lake_restores",
        "instruments",
        "instrument_ids",
        "universe_definitions",
        "universe_membership",
        "universe_refresh_failures",
        "index_constituent_changes",
        "index_constituent_snapshots",
        "schema_migrations",
        "ingest_runs",
    }
)

#: The column that says when a row became known, in order of preference,
#: and what it is compared with: ``reach`` (the close of the decision bar)
#: or ``day`` (the last day whose rows are known). Rows stamped later are
#: removed from the cut lake. The point-in-time view never shows such a
#: row, so an honest strategy reads the same data on both lakes.
_STAMP_COLUMNS: tuple[tuple[str, str], ...] = (
    ("known_at", "reach"),
    ("published_at", "reach"),
    ("event_time", "reach"),
    ("filing_date", "day"),
    ("report_date", "day"),
    ("ex_date", "day"),
    ("observation_date", "day"),
    ("snapshot_date", "day"),
    ("rating_date", "day"),
    ("transaction_date", "day"),
    ("date", "day"),
)

#: Version tables whose first version the point-in-time view shows even
#: when it was seen after the decision (it is the oldest value there is),
#: with the columns that name one figure. The cut keeps that first version
#: and drops only later versions seen after the decision.
_FIRST_VERSION_KEYS: dict[str, tuple[str, ...]] = {
    "income_statement_versions": STATEMENT_KEY,
    "balance_sheet_versions": STATEMENT_KEY,
    "cash_flow_statement_versions": STATEMENT_KEY,
    "macro_indicators_versions": ("country_iso", "indicator", "observation_date"),
    "instrument_sector_versions": ("ticker",),
}

#: Tables that can hold millions of rows and that hardly any strategy reads.
#: The first copy skips those the strategy does not declare.
_LARGE_TABLES = frozenset(
    {
        "economic_events",
        "fund_holdings",
        "fund_holdings_versions",
        "option_contracts",
        "option_quotes",
    }
)

#: Bars of the window searched for a signal, round by round, when the even
#: spread has none.
_PROBE_BARS = (20, 100, 500)
#: Times a decision with a mismatch is made again on the whole lake.
_REPEATS = 3

_ERROR = object()


class LookAheadTest:
    id = "lookahead"
    progress_label = "Look-ahead check"

    #: Plain words for each option, shown by the console's options editor.
    option_help: ClassVar[dict[str, str]] = {
        "n_cuts": "How many decision days to cut the data at and check.",
        "fitted_cuts": (
            "The same for a strategy that learns, where each day trains it twice. "
            "Empty uses the number above."
        ),
        "tolerance": "Largest relative difference between two scores that still counts as equal.",
        "max_mismatch_share": "Largest share of signals that may change when later data is removed.",
        "warmup_bars": "Bars of history kept for the warm-up check. 0 turns it off.",
        "warmup_tolerance": "Largest relative change with less history that still counts as equal.",
        "max_warmup_share": (
            "Largest share of signals that may change with less history. Empty reports only."
        ),
        "window": "Which data to test on: val is the held-out window, full is all of it.",
    }

    def __init__(
        self,
        n_cuts: int = 8,
        fitted_cuts: int | None = None,
        tolerance: float = 1e-9,
        max_mismatch_share: float = 0.0,
        warmup_bars: int = 250,
        warmup_tolerance: float = 0.001,
        max_warmup_share: float | None = None,
        window: ScoringWindow = "val",
    ) -> None:
        if n_cuts < 1:
            raise ValueError("n_cuts must be >= 1")
        if fitted_cuts is not None and fitted_cuts < 1:
            raise ValueError("fitted_cuts must be >= 1")
        if tolerance < 0:
            raise ValueError("tolerance must be >= 0")
        if not 0.0 <= max_mismatch_share <= 1.0:
            raise ValueError("max_mismatch_share must be between 0 and 1")
        if warmup_bars < 0:
            raise ValueError("warmup_bars must be >= 0")
        if warmup_tolerance < 0:
            raise ValueError("warmup_tolerance must be >= 0")
        if max_warmup_share is not None and not 0.0 <= max_warmup_share <= 1.0:
            raise ValueError("max_warmup_share must be between 0 and 1")
        if window not in ("val", "full"):
            raise ValueError(f"window must be 'val' or 'full', got {window!r}")
        self._n_cuts = n_cuts
        self._fitted_cuts = fitted_cuts
        self._tol = tolerance
        self._max_share = max_mismatch_share
        self._warmup = warmup_bars
        self._warm_tol = warmup_tolerance
        self._max_warmup = max_warmup_share
        self._window: ScoringWindow = window

    def run(self, strategy: Strategy, context: Any) -> SurvivalReport:
        window = scoring_window(context, strategy, self._window)
        interval: Interval = getattr(context, "interval", Interval.DAY_1)
        universe = [str(t) for t in context.universe]
        stamps = _decision_stamps(context.lake, universe, interval, window[1])
        first, n_cuts = window[0], self._n_cuts
        if has_nontrivial_fit(strategy):
            # a cut before the fit's data ends would train the two copies on
            # different data and accuse an honest model
            first = max(first, scoring_window(context, strategy, "val")[0])
            n_cuts = min(n_cuts, self._fitted_cuts or n_cuts)
        in_window = [s for s in stamps if s.date() >= first]
        _log.info("lookahead.start", cuts=n_cuts, window=[str(first), str(window[1])])

        build = _builder(strategy, context)

        def score_whole(cuts: Iterable[datetime]) -> dict[datetime, dict[str, Any]]:
            # one session: the whole lake's histories are read once for all days
            session = PitSession(context.lake, listed=universe)
            out: dict[datetime, dict[str, Any]] = {}
            for t in cuts:
                checkpoint()
                out[t] = _scores(build(context.lake), session, universe, t, interval)
            return out

        cuts = _spread(in_window, n_cuts)
        whole = score_whole(cuts)
        if cuts and not any(_has_signal(s) for s in whole.values()):
            found = _signal_days(
                build(context.lake), context.lake, universe, in_window, interval, n_cuts
            )
            if found:
                cuts = found
                whole = score_whole(cuts)

        job = _CutJob(
            source=context.lake,
            tickers=data_tickers(context),
            universe=universe,
            interval=interval,
            stamps=stamps,
            end=window[1],
            build=build,
            whole=whole,
            tolerance=self._tol,
            warmup=self._warmup_bars(strategy),
            warmup_tolerance=self._warm_tol,
        )
        declared = {*strategy_data_tables(strategy)}
        declared |= {f"{table}_versions" for table in declared}
        result = _compare(job, skip=_LARGE_TABLES - declared, finer_bars=False)
        random = 0
        if result.mismatches:
            days = sorted({t for t, _ in result.mismatches})
            for _ in range(_REPEATS):
                again = score_whole(days)
                random = sum(
                    not _same(whole[t][ticker], again[t][ticker], self._tol)
                    for t in days
                    for ticker in universe
                )
                if random:
                    break
            if not random:
                # the first copy left things out: judge on everything
                result = _compare(job, skip=frozenset(), finer_bars=True)

        checked, mismatches = result.checked, result.mismatches
        share = len(mismatches) / checked if checked else 0.0
        warm_share = result.warm_mismatches / result.warm_checked if result.warm_checked else 0.0
        passed = checked > 0 and not random and share <= self._max_share
        if self._max_warmup is not None and warm_share > self._max_warmup:
            passed = False
        metrics = {
            "cuts": float(len(cuts)),
            "signals_checked": float(checked),
            "lookahead_mismatches": float(len(mismatches)),
            "lookahead_share": share,
            "random_signals": float(random),
            "warmup_bars": float(job.warmup),
            "warmup_checked": float(result.warm_checked),
            "warmup_mismatches": float(result.warm_mismatches),
            "warmup_share": warm_share,
        }
        return SurvivalReport(
            test_id=self.id,
            passed=passed,
            metrics=metrics,
            notes=_notes(len(cuts), result, random, job.warmup),
        )

    def _warmup_bars(self, strategy: Strategy) -> int:
        """``warmup_bars``, or the history the strategy says it needs when
        that is longer. 0 stays off."""
        if self._warmup == 0:
            return 0
        return max(self._warmup, int(getattr(strategy, "required_history_bars", 0) or 0))


# ---- the comparison ---------------------------------------------------------


@dataclass(frozen=True)
class _CutJob:
    """What :func:`_compare` needs: the lake, the days and their scores."""

    source: DuckDBLake
    tickers: Sequence[str]
    universe: Sequence[str]
    interval: Interval
    stamps: Sequence[datetime]
    end: date
    build: Callable[[Any], Strategy]
    whole: dict[datetime, dict[str, Any]]
    tolerance: float
    warmup: int
    warmup_tolerance: float


@dataclass
class _Comparison:
    checked: int = 0
    mismatches: list[tuple[datetime, str]] = field(default_factory=list[tuple[datetime, str]])
    warm_checked: int = 0
    warm_mismatches: int = 0


def _compare(job: _CutJob, *, skip: frozenset[str], finer_bars: bool) -> _Comparison:
    """Score every day of ``job.whole`` again on a copy cut at that day, and
    once more with only the warm-up bars left. ``skip`` tables, and bars finer
    than the decision interval unless ``finer_bars``, are not copied."""
    out = _Comparison()
    bars = _bars_up_to(
        job.source, job.tickers, job.end, coarser_than=None if finer_bars else job.interval
    )
    with _lake_copy(job.source, job.tickers, bars, skip=skip) as lake:
        for t in sorted(job.whole, reverse=True):
            checkpoint()
            _cut(lake, t, job.interval)
            strategy = _build_or_none(job.build, lake)
            cut = _scores_on(strategy, lake, job, t)
            for ticker in job.universe:
                a, b = job.whole[t][ticker], cut[ticker]
                if _no_signal(a, b):
                    continue
                out.checked += 1
                if not _same(a, b, job.tolerance):
                    out.mismatches.append((t, ticker))
            i = job.stamps.index(t)
            if job.warmup <= 0 or i - job.warmup <= 0:
                continue  # off, or less history than the warm-up: nothing to drop
            with _without_bars_before(lake, job.stamps[i - job.warmup]):
                warm = _scores_on(strategy, lake, job, t)
            for ticker in job.universe:
                a, b = cut[ticker], warm[ticker]
                if _no_signal(a, b):
                    continue
                out.warm_checked += 1
                out.warm_mismatches += not _close(a, b, job.warmup_tolerance)
    return out


def _build_or_none(build: Callable[[Any], Strategy], lake: DuckDBLake) -> Strategy | None:
    """The strategy built on the cut lake, or ``None`` when its ``fit``
    raised there. It fitted on the whole lake, so it needed later data."""
    try:
        return build(lake)
    except Exception as exc:
        checkpoint()  # a cancel interrupts the fit's query
        _log.info("lookahead.fit_failed_on_cut", error=f"{type(exc).__name__}: {exc}")
        return None


def _scores_on(
    strategy: Strategy | None, lake: DuckDBLake, job: _CutJob, t: datetime
) -> dict[str, Any]:
    if strategy is None:
        return dict.fromkeys(job.universe, _ERROR)
    # a new session per call: the lake's bars change between calls
    session = PitSession(lake, listed=job.universe)
    return _scores(strategy, session, job.universe, t, job.interval)


def _signal_days(
    strategy: Strategy,
    lake: Any,
    universe: Sequence[str],
    stamps: Sequence[datetime],
    interval: Interval,
    n: int,
) -> list[datetime]:
    """Up to ``n`` days on which ``strategy`` gives a signal, oldest first.
    Tries a few days spread over ``stamps``, then more, so a signal that is
    not very rare is found quickly."""
    found: list[datetime] = []
    for tries in _PROBE_BARS:
        # one session per round: its days are asked oldest first, as in a run
        session = PitSession(lake, listed=universe)
        found = []
        for t in _spread(stamps, tries):
            checkpoint()
            if _has_signal(_scores(strategy, session, universe, t, interval)):
                found.append(t)
                if len(found) == n:
                    return found
        if tries >= len(stamps):
            break
    return found


# ---- the strategy -----------------------------------------------------------


def _builder(strategy: Strategy, context: Any) -> Callable[[Any], Strategy]:
    """A fresh copy of ``strategy`` (same class and params, the run's
    costs) fitted on the given lake. A strategy without a ``fit`` of its
    own fits in no time."""
    cls = type(strategy)
    params = dict(getattr(strategy, "params", {}) or {})
    costs = getattr(context, "costs", None)

    def build(lake: Any) -> Strategy:
        dataset = context if lake is context.lake else dataclasses.replace(context, lake=lake)
        return fitted_strategy(cls, params, dataset, costs=costs)

    return build


def _scores(
    strategy: Strategy,
    session: PitSession,
    universe: Sequence[str],
    as_of: datetime,
    interval: Interval,
) -> dict[str, Any]:
    """Each ticker's score at ``as_of`` through a point-in-time view of
    ``session``'s lake, as the engine asks for it: ``None`` for no signal, a
    float, or :data:`_ERROR` when the strategy raised."""
    # the engine hands strategies this view in place of the lake (BL-49)
    view: Any = session.at(as_of, decision_interval=interval)
    out: dict[str, Any] = {}
    with decision_interval(interval):
        for ticker in universe:
            try:
                value = strategy.estimate_return(ticker, as_of, view)
            except Exception as exc:  # a peeking strategy may run off the cut data
                _log.debug("lookahead.raised", ticker=ticker, as_of=str(as_of), error=str(exc))
                out[ticker] = _ERROR
                continue
            if value is None:
                out[ticker] = None
            else:
                v = float(value)
                out[ticker] = v if math.isfinite(v) else None
    return out


def _no_signal(a: Any, b: Any) -> bool:
    """Neither side gave a score (a strategy that raises both times too)."""
    return (a is None and b is None) or (a is _ERROR and b is _ERROR)


def _has_signal(scores: dict[str, Any]) -> bool:
    return any(v is not None and v is not _ERROR for v in scores.values())


def _close(a: Any, b: Any, tol: float) -> bool:
    """``a`` and ``b`` agree within ``tol`` of their own size (scores are
    often far below 1, so an absolute tolerance would hide real changes)."""
    if a is None or b is None or a is _ERROR or b is _ERROR:
        return a is b
    return abs(a - b) <= max(1e-12, tol * max(abs(a), abs(b)))


def _same(a: Any, b: Any, tol: float) -> bool:
    if a is None or b is None or a is _ERROR or b is _ERROR:
        return a is b
    return abs(a - b) <= tol * max(1.0, abs(a), abs(b))


# ---- the lakes --------------------------------------------------------------


def _decision_stamps(
    lake: DuckDBLake, universe: Sequence[str], interval: Interval, end: date
) -> list[datetime]:
    """Every bar stamp of the decision interval for the universe, up to
    the window end, oldest first (history before the window included)."""
    frame = lake.sql(
        f"""
        SELECT DISTINCT timestamp
          FROM {bars_relation(lake, list(universe), interval)}
         WHERE ticker = ANY(?) AND interval = ? AND timestamp <= ?
         ORDER BY timestamp
        """,
        [list(universe), interval.code, day_end(end)],
    )
    return [ts.to_pydatetime() for ts in pd.DatetimeIndex(frame["timestamp"])]


def _spread(stamps: Sequence[datetime], n: int) -> list[datetime]:
    """Up to ``n`` stamps spread evenly from the first on. The last one is
    in only when every stamp is: it often ends the data, and a day with
    nothing after it to remove proves nothing."""
    if not stamps:
        return []
    picks = np.linspace(0, len(stamps), min(n, len(stamps)), endpoint=False).astype(int)
    return [stamps[int(i)] for i in picks]


def _bars_up_to(
    lake: DuckDBLake, tickers: Sequence[str], end: date, *, coarser_than: Interval | None = None
) -> pd.DataFrame:
    """The bars of ``tickers`` up to the end of ``end``: every interval, or
    only ``coarser_than`` itself and the standard intervals above it (minute
    bars would dwarf the daily ones a daily strategy reads)."""
    if coarser_than is None:
        return _read_bars(lake, tickers, end, None)
    wanted = {coarser_than, *(i for i in Interval.STANDARD if i.seconds > coarser_than.seconds)}
    frames = [_read_bars(lake, tickers, end, i) for i in sorted(wanted, key=lambda i: i.seconds)]
    return pd.concat([f for f in frames if not f.empty] or frames[:1], ignore_index=True)


def _read_bars(
    lake: DuckDBLake, tickers: Sequence[str], end: date, interval: Interval | None
) -> pd.DataFrame:
    only = "" if interval is None else " AND interval = ?"
    return lake.sql(
        f"""
        SELECT ticker, timestamp, interval, open, high, low, close, adj_close, volume
          FROM {bars_relation(lake, list(tickers), interval)}
         WHERE ticker = ANY(?) AND timestamp <= ?{only}
         ORDER BY ticker, interval, timestamp
        """,
        [list(tickers), day_end(end), *([] if interval is None else [interval.code])],
    )


@contextmanager
def _lake_copy(
    source: DuckDBLake,
    tickers: Sequence[str],
    bars: pd.DataFrame,
    *,
    skip: Iterable[str] = (),
) -> Iterator[DuckDBLake]:
    """An in-memory copy of the universe's tables (without ``skip``) holding
    ``bars``, closed on exit."""
    lake = copy_universe_lake(source, tickers, skip_tables=("bars", *skip))
    try:
        for code, frame in bars.groupby("interval", sort=False):
            lake.upsert_bars(frame, interval=Interval.parse(str(code)))
        yield lake
    finally:
        lake.close()


def _cut(lake: DuckDBLake, as_of: datetime, interval: Interval) -> None:
    """Remove from ``lake`` everything not known at a decision on the bar
    starting ``as_of``: later bars of every interval and later dated rows."""
    view = PitSession(lake).at(as_of, decision_interval=interval)
    codes = [str(r[0]) for r in lake.con.execute("SELECT DISTINCT interval FROM bars").fetchall()]
    for code in codes:
        cutoff = view.bar_cutoff(Interval.parse(code))
        lake.con.execute("DELETE FROM bars WHERE interval = ? AND timestamp > ?", [code, cutoff])
    bounds = {"reach": view.reach, "day": view.known_through}
    for table, column, kind in _stamped_tables(lake):
        try:
            first_key = _FIRST_VERSION_KEYS.get(table) if column == "known_at" else None
            if first_key:
                _cut_later_versions(lake, table, first_key, bounds[kind])
                continue
            lake.con.execute(f'DELETE FROM "{table}" WHERE "{column}" > ?', [bounds[kind]])
        except Exception as exc:  # an odd column type: keep the rows, log it
            _log.warning("lookahead.cut_skipped", table=table, column=column, error=str(exc))


def _cut_later_versions(lake: DuckDBLake, table: str, key: Sequence[str], bound: datetime) -> None:
    """Drop the versions of ``table`` seen after ``bound``, except each
    figure's first version (the view shows it at every decision)."""
    partition = ", ".join(f'"{c}"' for c in key)
    lake.con.execute(
        f'DELETE FROM "{table}" WHERE rowid IN ('
        "SELECT rowid FROM (SELECT rowid, known_at,"
        f" MIN(known_at) OVER (PARTITION BY {partition}) AS first_seen"
        f' FROM "{table}") WHERE known_at > ? AND known_at > first_seen)',
        [bound],
    )


@contextmanager
def _without_bars_before(lake: DuckDBLake, first: datetime) -> Iterator[None]:
    """``lake`` without the bars stamped before ``first`` (the warm-up
    start). They are put back on exit, for the earlier cut points."""
    lake.con.execute(
        "CREATE OR REPLACE TEMP TABLE _older_bars AS SELECT * FROM bars WHERE timestamp < ?",
        [first],
    )
    lake.con.execute("DELETE FROM bars WHERE timestamp < ?", [first])
    try:
        yield
    finally:
        lake.con.execute("INSERT INTO bars SELECT * FROM _older_bars")
        lake.con.execute("DROP TABLE _older_bars")


def _stamped_tables(lake: DuckDBLake) -> list[tuple[str, str, str]]:
    """``(table, column, kind)`` for every base table with a known-time
    column (:data:`_STAMP_COLUMNS`), skipping :data:`_UNCUT_TABLES`."""
    rows = lake.con.execute(
        "SELECT c.table_name, c.column_name"
        "  FROM information_schema.columns c"
        "  JOIN information_schema.tables t"
        "    ON t.table_schema = c.table_schema AND t.table_name = c.table_name"
        " WHERE c.table_schema = 'main' AND t.table_type = 'BASE TABLE'"
    ).fetchall()
    columns: dict[str, set[str]] = {}
    for table, column in rows:
        columns.setdefault(str(table), set()).add(str(column))
    out: list[tuple[str, str, str]] = []
    for table in sorted(columns):
        if table in _UNCUT_TABLES:
            continue
        for column, kind in _STAMP_COLUMNS:
            if column in columns[table]:
                out.append((table, column, kind))
                break
    return out


# ---- the words --------------------------------------------------------------


def _notes(cuts: int, result: _Comparison, random: int, warmup: int) -> str:
    """The report in plain sentences. The part after ``;`` is the warm-up."""
    checked, mismatches = result.checked, result.mismatches
    if not checked:
        return (
            f"No signals on the {cuts} days checked, so look-ahead could not be checked. "
            "Try the full window or more cut points."
        )
    if random:
        when, ticker = min(mismatches)
        return (
            f"Random results: {len(mismatches)} of {checked} signals changed when the same "
            f"decision was made again on the same data. First: {ticker} on {when.date()}. "
            "Give the strategy a fixed seed, then test it again."
        )
    if mismatches:
        when, ticker = min(mismatches)
        head = (
            f"Look-ahead found: {len(mismatches)} of {checked} signals changed when the data "
            f"after the decision was removed. First: {ticker} on {when.date()}"
        )
    else:
        head = (
            f"No look-ahead: all {checked} signals on {cuts} days stayed the same "
            "with the data after each decision removed"
        )
    if warmup <= 0:
        return f"{head}."
    if not result.warm_checked:
        return f"{head}; warm-up not checked: less than {warmup} bars of history."
    if result.warm_mismatches:
        return (
            f"{head}; warm-up: {result.warm_mismatches} of {result.warm_checked} signals changed "
            f"with only {warmup} bars of history, so results depend on where the data starts."
        )
    return f"{head}; warm-up: {warmup} bars of history are enough."
