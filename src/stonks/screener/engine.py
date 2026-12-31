"""Run a screen on the lake as it was on a date.

1. The candidates are what the universe rule keeps on the date
   (:func:`stonks.lab.universe.resolve`, sectors as known on the date),
   narrowed to a stored universe's members when the spec names one. With a
   base currency the rule's ``min_price`` and ``min_adv`` are checked in
   it (REQ-UNIV-SCR-9). More than ``max_candidates`` stops the screen with
   :class:`TooManyCandidates` before any metric is read.
2. Each metric the spec uses is computed once
   (:class:`~stonks.screener.data.ScreenData`), with a progress step each.
3. Filters drop tickers outside their bounds or without a value, then the
   rows are sorted and cut to ``limit``. The result counts what each filter
   removed on its own (REQ-UNIV-SCR-25), the range of each filter's metric
   over the candidates (REQ-UNIV-SCR-20) and how fresh the data it read was
   (REQ-UNIV-SCR-14).
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import UTC, date, datetime, time, timedelta
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel

from stonks.core.clock import SYSTEM_CLOCK
from stonks.core.interval import Interval
from stonks.ingest.data_dependencies import DataUpdate
from stonks.lab.universe import resolve
from stonks.screener.data import ScreenData
from stonks.screener.spec import ScreenSpec
from stonks.store.bars import bars_relation

if TYPE_CHECKING:  # pragma: no cover
    from stonks.store.lake import DuckDBLake


#: ``progress(fraction, message)``: 0 to 1 as a screen runs. It may raise to
#: stop the screen (a cancelled job).
Progress = Callable[[float, str], None]


class TooManyCandidates(ValueError):
    """The rule kept more candidates than the cap allows."""

    def __init__(self, count: int, cap: int) -> None:
        self.count = count
        self.cap = cap
        super().__init__(
            f"the screen has {count:,} candidates, more than the cap of {cap:,}. "
            "Narrow it with sectors, exchanges, asset_classes, min_price, min_adv "
            "or a universe_id, or raise [screener] max_candidates"
        )


class ScreenRow(BaseModel):
    ticker: str
    name: str | None = None
    sector: str | None = None
    exchange: str | None = None
    #: ISO 4217 code of the instrument's prices (``None``: not stored).
    currency: str | None = None
    #: The value of each shown metric (``None``: no value on the date).
    values: dict[str, float | None]


#: The newest statement a screen read may be this many days older than the
#: screen date before the result warns: a quarter plus the longest usual
#: filing delay, with room (REQ-UNIV-SCR-14).
STATEMENT_STALE_DAYS = 200
#: Calendar days of bars the base-currency price and dollar volume rule reads.
MONEY_RULE_LOOKBACK_DAYS = 400


class FilterDrop(BaseModel):
    """How many candidates one metric filter removes on its own."""

    metric: str
    removed: int


class MetricRange(BaseModel):
    """The lowest and highest value of one metric among the candidates,
    before any metric filter (REQ-UNIV-SCR-20)."""

    metric: str
    #: ``None`` when no candidate has a value.
    min: float | None = None
    max: float | None = None
    #: Candidates with a value.
    count: int


class MetricRanges(BaseModel):
    as_of: date
    candidates: int
    #: The currency money metrics are in; ``None``: each instrument's own.
    base_currency: str | None = None
    ranges: list[MetricRange]


class ScreenResult(BaseModel):
    as_of: date
    #: Tickers the rule (and the universe) kept before the metric filters.
    candidates: int
    #: Tickers that passed every filter, before ``limit``.
    matched: int
    #: ``limit`` cut the matches.
    truncated: bool
    metrics: list[str]
    rows: list[ScreenRow]
    #: The currency money metrics are in; ``None``: each row's own currency.
    base_currency: str | None = None
    #: Tickers left out of a money metric because no FX rate converts
    #: their currency on the date.
    fx_missing: list[str] = []
    #: Served from the short result cache (same spec and date).
    cached: bool = False
    #: REQ-DATA-LOSS-7: when the fundamentals and index membership the
    #: screen reads last updated (empty when it reads neither).
    data_updates: list[DataUpdate] = []
    #: Each metric filter and the candidates it removes on its own, the most
    #: first (ties in filter order): why a screen matched nothing
    #: (REQ-UNIV-SCR-25).
    filter_drops: list[FilterDrop] = []
    #: The range of each filtered metric among the candidates.
    metric_ranges: list[MetricRange] = []
    #: The newest daily bar the screen read (``None``: it read no prices).
    last_bar_date: date | None = None
    #: The newest statement period it read (``None``: it read none).
    last_statement_date: date | None = None
    #: The last session closed by the end of the screen date, which the
    #: bars are compared with (``None``: no known calendar).
    last_session: date | None = None
    #: What is older than it should be: ``bars`` before
    #: :attr:`last_session`, ``statements`` more than
    #: :data:`STATEMENT_STALE_DAYS` before the screen date (REQ-UNIV-SCR-14).
    stale: list[Literal["bars", "statements"]] = []
    #: The same in plain sentences, for the API and the assistant.
    warnings: list[str] = []


def candidates(
    lake: DuckDBLake, spec: ScreenSpec, as_of: date, *, fx_missing: set[str] | None = None
) -> list[str]:
    """What the rule (and the stored universe) keep on ``as_of``, before
    the metric filters. With a base currency the rule's ``min_price`` and
    ``min_adv`` compare in it (REQ-UNIV-SCR-9). A name whose currency has
    no FX rate on the date fails them and goes into ``fx_missing``."""
    in_base = spec.base_currency is not None and (
        spec.min_price is not None or spec.min_adv is not None
    )
    tickers = resolve(lake, spec.rule(money=not in_base), as_of)
    if spec.universe_id is not None:
        members = set(resolve(lake, spec.universe_id, as_of))
        tickers = [t for t in tickers if t in members]
    if in_base and tickers:
        tickers = _money_rule(lake, spec, as_of, tickers, fx_missing)
    return tickers


def _money_rule(
    lake: DuckDBLake,
    spec: ScreenSpec,
    as_of: date,
    tickers: list[str],
    fx_missing: set[str] | None,
) -> list[str]:
    """``tickers`` whose last close and mean dollar volume over
    ``adv_window_bars``, in the base currency, meet the rule's bounds. The
    same reads as :func:`stonks.lab.universe.resolve`, converted at the
    rate known on the date (minor units scaled first). Bars older than
    :data:`MONEY_RULE_LOOKBACK_DAYS` (or the ADV window, when longer) are
    not read, so a wide rule stays one bounded scan."""
    day_after = datetime.combine(as_of + timedelta(days=1), time())
    days = max(MONEY_RULE_LOOKBACK_DAYS, 2 * spec.adv_window_bars)
    since = datetime.combine(as_of - timedelta(days=days), time())
    rows = lake.con.execute(
        f"""SELECT ticker, arg_max(close, timestamp) AS last_close,
                   avg(close * volume) FILTER (WHERE rn <= ?) AS adv
              FROM (SELECT ticker, timestamp, close, volume,
                           row_number() OVER (PARTITION BY ticker ORDER BY timestamp DESC) AS rn
                      FROM {bars_relation(lake, tickers, Interval.DAY_1)}
                     WHERE interval = ? AND ticker = ANY(?) AND timestamp >= ?
                       AND timestamp < ?)
             GROUP BY ticker""",
        [spec.adv_window_bars, str(Interval.DAY_1), tickers, since, day_after],
    ).fetchall()
    data = ScreenData(lake, tickers, as_of, base_currency=spec.base_currency)
    last = data.to_base({str(r[0]): r[1] for r in rows if r[1] is not None})
    adv = data.to_base({str(r[0]): r[2] for r in rows if r[2] is not None})
    if fx_missing is not None:
        fx_missing.update(data.fx_missing)
    kept = []
    for t in tickers:
        if spec.min_price is not None and not (t in last and last[t] >= spec.min_price):
            continue
        if spec.min_adv is not None and not (t in adv and adv[t] >= spec.min_adv):
            continue
        kept.append(t)
    return kept


def _passes(values: dict[str, float], low: float | None, high: float | None, t: str) -> bool:
    return t in values and (low is None or values[t] >= low) and (high is None or values[t] <= high)


def filter_drops(spec: ScreenSpec, data: ScreenData, tickers: list[str]) -> list[FilterDrop]:
    """Each filter and the candidates it removes on its own, the most first."""
    drops = [
        FilterDrop(
            metric=f.metric,
            removed=sum(not _passes(data.metric(f.metric), f.min, f.max, t) for t in tickers),
        )
        for f in spec.filters
    ]
    return sorted(drops, key=lambda d: -d.removed)


def metric_range(data: ScreenData, metric: str) -> MetricRange:
    """The lowest and highest value of ``metric`` over ``data``'s tickers."""
    values = data.metric(metric).values()
    return MetricRange(
        metric=metric,
        min=min(values, default=None),
        max=max(values, default=None),
        count=len(values),
    )


def metric_ranges(
    lake: DuckDBLake,
    spec: ScreenSpec,
    metrics: Sequence[str],
    as_of: date,
    *,
    max_candidates: int | None = None,
) -> MetricRanges:
    """The range of each metric among the candidates of ``spec`` (its metric
    filters are not applied), for the hints next to the filter fields.
    Raises as :func:`run_screen`."""
    tickers = candidates(lake, spec, as_of)
    if max_candidates is not None and len(tickers) > max_candidates:
        raise TooManyCandidates(len(tickers), max_candidates)
    data = _data(lake, spec, tickers, as_of)
    return MetricRanges(
        as_of=as_of,
        candidates=len(tickers),
        base_currency=spec.base_currency,
        ranges=[metric_range(data, m) for m in dict.fromkeys(metrics)],
    )


def _matches(spec: ScreenSpec, data: ScreenData, tickers: list[str]) -> list[str]:
    kept = tickers
    for f in spec.filters:
        values = data.metric(f.metric)
        kept = [t for t in kept if _passes(values, f.min, f.max, t)]
    if spec.sort_by is not None:
        values = data.metric(spec.sort_by)
        sign = -1.0 if spec.descending else 1.0
        # tickers without a value last, whatever the direction
        kept = sorted(kept, key=lambda t: (t not in values, sign * values.get(t, 0.0), t))
    return kept


def screen_tickers(lake: DuckDBLake, spec: ScreenSpec, as_of: date) -> list[str]:
    """The tickers a screen keeps on ``as_of``, in its order."""
    tickers = candidates(lake, spec, as_of)
    if not spec.filters and spec.sort_by is None and spec.limit is None:
        return tickers
    data = _data(lake, spec, tickers, as_of)
    kept = _matches(spec, data, tickers)
    return kept[: spec.limit] if spec.limit is not None else kept


def run_screen(
    lake: DuckDBLake,
    spec: ScreenSpec,
    as_of: date,
    *,
    max_candidates: int | None = None,
    progress: Progress | None = None,
    now: datetime | None = None,
) -> ScreenResult:
    """The screen's rows on ``as_of`` with the value of each shown metric.
    ``KeyError`` when ``spec.universe_id`` names no stored universe,
    :class:`TooManyCandidates` when the rule keeps more than
    ``max_candidates``. ``now`` (default the clock) dates the last closed
    session the freshness warning compares with."""
    report = progress or _silent
    rule_fx_missing: set[str] = set()
    tickers = candidates(lake, spec, as_of, fx_missing=rule_fx_missing)
    if max_candidates is not None and len(tickers) > max_candidates:
        raise TooManyCandidates(len(tickers), max_candidates)
    report(0.1, f"{len(tickers):,} candidates")
    data = _data(lake, spec, tickers, as_of)
    shown = spec.shown_metrics()
    values: dict[str, dict[str, float]] = {}
    for i, metric in enumerate(shown, start=1):
        values[metric] = data.metric(metric)
        report(0.1 + 0.8 * i / len(shown), f"metric {metric} ({i} of {len(shown)})")
    kept = _matches(spec, data, tickers)
    rows = kept[: spec.limit] if spec.limit is not None else kept
    info = _instrument_info(lake, rows, as_of)
    last_bar, last_statement = data.last_bar_date, data.last_statement_date
    session = _last_closed_session(lake, rows or tickers, as_of, now)
    stale, warnings = _freshness(as_of, last_bar, last_statement, session)
    result = ScreenResult(
        as_of=as_of,
        candidates=len(tickers),
        matched=len(kept),
        truncated=len(rows) < len(kept),
        metrics=shown,
        base_currency=spec.base_currency,
        fx_missing=sorted(data.fx_missing | rule_fx_missing),
        filter_drops=filter_drops(spec, data, tickers),
        metric_ranges=[
            metric_range(data, m) for m in dict.fromkeys(f.metric for f in spec.filters)
        ],
        last_bar_date=last_bar,
        last_statement_date=last_statement,
        last_session=session,
        stale=stale,
        warnings=warnings,
        rows=[
            ScreenRow(
                ticker=t,
                **info.get(t, {}),
                values={m: values[m].get(t) for m in shown},
            )
            for t in rows
        ],
    )
    report(1.0, f"{len(kept):,} matched")
    return result


def _silent(fraction: float, message: str) -> None:
    return None


def _data(lake: DuckDBLake, spec: ScreenSpec, tickers: list[str], as_of: date) -> ScreenData:
    return ScreenData(
        lake,
        tickers,
        as_of,
        base_currency=spec.base_currency,
        beta_benchmark=spec.beta_benchmark,
        rankings=spec.rankings,
        metrics=spec.shown_metrics(),
    )


def _freshness(
    as_of: date,
    last_bar: date | None,
    last_statement: date | None,
    session: date | None,
) -> tuple[list[Literal["bars", "statements"]], list[str]]:
    """What is older than it should be, and the same in plain sentences."""
    stale: list[Literal["bars", "statements"]] = []
    out: list[str] = []
    if last_bar is not None and session is not None and last_bar < session:
        stale.append("bars")
        out.append(
            f"The newest price read is from {last_bar.isoformat()}, older than the "
            f"last closed session on {session.isoformat()}. Update prices for "
            "current values."
        )
    if last_statement is not None and (as_of - last_statement).days > STATEMENT_STALE_DAYS:
        stale.append("statements")
        out.append(
            f"The newest company figures read are for the period that ended "
            f"{last_statement.isoformat()}, more than {STATEMENT_STALE_DAYS} days "
            "before the screen date. Update company figures for current values."
        )
    return stale, out


def _last_closed_session(
    lake: DuckDBLake, tickers: list[str], as_of: date, now: datetime | None
) -> date | None:
    """The last session closed by the end of ``as_of`` (or by now, when
    that is earlier), on the calendar of the first candidate that has one.
    ``None`` when none has a known calendar."""
    from stonks.scheduling.calendar import last_closed_session

    clock = now or SYSTEM_CLOCK.now()
    at = min(clock, datetime.combine(as_of, time(23, 59, 59), tzinfo=UTC))
    classes = (
        dict(
            lake.con.execute(
                "SELECT id, asset_class FROM instruments WHERE id = ANY(?)", [tickers[:50]]
            ).fetchall()
        )
        if tickers
        else {}
    )
    for ticker in tickers[:50]:
        found = last_closed_session(ticker, classes.get(ticker), at)
        if found is not None:
            return found
    return None


def _instrument_info(
    lake: DuckDBLake, tickers: list[str], as_of: date
) -> dict[str, dict[str, str | None]]:
    """Name, exchange and currency of each row, with the sector known on
    ``as_of`` (REQ-UNIV-SCR-4)."""
    if not tickers:
        return {}
    rows = lake.con.execute(
        "SELECT id, name, exchange, currency FROM instruments WHERE id = ANY(?)",
        [tickers],
    ).fetchall()
    from stonks.factors.groups import sectors_on

    sectors = sectors_on(lake, tickers, as_of)
    return {
        r[0]: {"name": r[1], "sector": sectors.get(r[0]), "exchange": r[2], "currency": r[3]}
        for r in rows
    }
