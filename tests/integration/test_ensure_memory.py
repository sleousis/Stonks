"""An ensure lets go of a ticker's bars once they are stored
(REQ-DATA-ENS-12), logs the same ranges as when it kept every bar, and finds
the hole an update that failed part way left (REQ-DATA-ENS-14). No network."""

from __future__ import annotations

import weakref
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

import pandas as pd
import pytest

from stonks.core.interval import Interval
from stonks.ingest.ensure import DataEnsurer, EnsureSettings
from stonks.ingest.pipeline import IngestPipeline
from stonks.ingest.schemas import FinancialStatementsBundle, IntradayBar, RawPriceBar
from stonks.ingest.sessions import open_sessions
from stonks.ingest.sources.base import DataSource, DataSourceError

DAILY, HOURLY = Interval.DAY_1, Interval.parse("1h")
START, END = date(2024, 3, 1), date(2025, 6, 30)
#: In the middle of the last session: it is asked for again later.
NOW = datetime(2025, 6, 30, 16, 30, tzinfo=UTC)

#: First and last day with bars, and days without any in between.
SERIES: dict[str, tuple[date, date, set[date]]] = {
    "FULL.US": (date(2020, 1, 1), END, set()),
    "LATE.US": (date(2024, 9, 16), END, set()),
    "GONE.US": (date(2020, 1, 1), date(2024, 11, 8), set()),
    "QUIET.US": (
        date(2020, 1, 1),
        END,
        {date(2024, 8, 5) + timedelta(days=i) for i in range(30)},
    ),
    # its last bar is older than the days that are asked for again
    "STOPPED.US": (date(2020, 1, 1), date(2025, 6, 10), set()),
    "HELD.US": (date(2020, 1, 1), END, set()),
    "BTC-USD.CC": (date(2020, 1, 1), END, set()),
}
DEAD, BAD = "DEAD.US", "BAD.US"
TICKERS = [*SERIES, DEAD, BAD]
HOLIDAYS = {date(2024, 7, 4), date(2024, 12, 25), date(2025, 1, 1), date(2025, 4, 18)}


class _Vendor(DataSource):
    source_id = "fake"

    def __init__(self, failing: tuple[str, ...] = (BAD,), span: int | None = 200) -> None:
        self.failing = failing
        self.span = span
        self.asked: list[tuple[str, date, date]] = []

    def list_tickers(self, exchange: str) -> list[str]:
        return []

    def fetch_fundamentals(self, ticker: str) -> FinancialStatementsBundle:
        return FinancialStatementsBundle()

    def intraday_span_days(self, interval: Interval) -> int | None:
        return self.span

    def _days(self, ticker: str, since: date, until: date) -> list[date]:
        self.asked.append((ticker, since, until))
        if ticker in self.failing:
            raise DataSourceError(f"no data for {ticker}")
        if ticker not in SERIES:
            return []
        first, last, without = SERIES[ticker]
        days = [since + timedelta(days=i) for i in range((until - since).days + 1)]
        always = ticker.endswith(".CC")
        return [
            d
            for d in days
            if first <= d <= last
            and d not in without
            and (always or (d.weekday() < 5 and d not in HOLIDAYS))
        ]

    def fetch_prices(self, ticker, since=None, until=None):
        return [
            RawPriceBar(ticker=ticker, date=d, open=10, high=10.1, low=9.9, close=10,
                        adj_close=10, volume=5)
            for d in self._days(ticker, since, until)
        ]  # fmt: skip

    def fetch_intraday_bars(self, ticker, interval, since=None, until=None):
        return [
            IntradayBar(ticker=ticker, timestamp=datetime.combine(d, time(hour)), open=10,
                        high=10.1, low=9.9, close=10, adj_close=10, volume=5)
            for d in self._days(ticker, since, until)
            for hour in range(14, 20)
        ]  # fmt: skip


def _ensurer(lake, source, *, stop_after: int | None = None, **settings: Any) -> DataEnsurer:
    """``stop_after``: a restart is asked for once that many tickers ended."""
    asked = [0]

    def stop() -> bool:
        asked[0] += 1
        return stop_after is not None and asked[0] >= stop_after

    return DataEnsurer(
        lake,
        source,
        EnsureSettings(plans={"fake": "all_in_one"}, max_workers=2, **settings),
        pipeline_factory=lambda src, lk: IngestPipeline(
            src, lk, stop=stop, clock=lambda: NOW, adjustment_tolerance=5e-4
        ),
        clock=lambda: NOW,
    )


def _logged(lake) -> list[tuple]:
    return lake.con.execute(
        "SELECT ticker, interval, range_start, range_end, source, rows"
        " FROM bar_fetch_ranges ORDER BY ALL"
    ).fetchall()


def _ranges_from_every_bar(
    ensurer: DataEnsurer, gaps: dict, rows_of: dict[str, list[Any]], interval: Interval
) -> list[tuple]:
    """The log as it was worked out when every bar was kept to the end."""
    cutoff = ensurer.today - timedelta(days=ensurer._settings.settle_days)
    classes = ensurer._lake.get_asset_classes(list(rows_of))
    out = []
    for ticker, rows in rows_of.items():
        days = [pd.Timestamp(getattr(r, "date", None) or r.timestamp).date() for r in rows]
        for since, until in gaps.get(ticker, []):
            end = until
            still_open = open_sessions(
                ensurer._sessions, ticker, since, until, ensurer.now(), classes.get(ticker)
            )
            if still_open:
                until = end = min(end, still_open[0] - timedelta(days=1))
            if until > cutoff:
                last = max((d for d in days if since <= d <= until), default=None)
                end = max(cutoff, last) if last is not None else cutoff
                end = min(end, until)
            if end < since:
                continue
            n = sum(1 for d in days if since <= d <= until)
            out.append((ticker, str(interval), since, end, "fake", n))
    return sorted(out)


def _with_old_rule(ensurer: DataEnsurer, interval: Interval) -> dict[str, Any]:
    """Keep every bar the ensurer hands to the writer, as it once did."""
    kept: dict[str, Any] = {"rows": {}, "gaps": {}}
    fetch, plan = ensurer._fetch_ticker, ensurer._plan

    def keep(ticker, *args):
        rows = fetch(ticker, *args)
        kept["rows"][ticker] = rows
        return rows

    def planned(*args):
        out = plan(*args)
        kept["gaps"] = out.gaps
        return out

    ensurer._fetch_ticker = keep  # type: ignore[method-assign]
    ensurer._plan = planned  # type: ignore[method-assign]
    return kept


def _seed(lake) -> None:
    """HELD.US has bars in the middle of the window: a gap on both sides."""
    source = _Vendor()
    middle = (date(2024, 6, 3), date(2024, 10, 31))
    pipeline = IngestPipeline(source, lake, clock=lambda: NOW)
    pipeline.run_prices(["HELD.US"], since=middle[0], until=middle[1])
    pipeline.run_intraday_bars(["HELD.US"], HOURLY, since=middle[0], until=middle[1])


@pytest.mark.parametrize("interval", [DAILY, HOURLY], ids=str)
@pytest.mark.parametrize("stop_after", [None, 3], ids=["whole", "parked"])
def test_the_logged_ranges_are_those_of_every_bar_kept(lake, interval, stop_after):
    _seed(lake)
    ensurer = _ensurer(lake, _Vendor(), stop_after=stop_after)
    kept = _with_old_rule(ensurer, interval)
    report = ensurer.ensure(TICKERS, START, END, interval)
    left = set(ensurer.left)
    assert bool(left) == (stop_after is not None)
    done = {t: rows for t, rows in kept["rows"].items() if t not in {*report.failed, *left}}
    expected = _ranges_from_every_bar(ensurer, kept["gaps"], done, interval)
    if left:  # the job goes on after the restart with the tickers left
        again = _ensurer(lake, _Vendor())
        kept = _with_old_rule(again, interval)
        report = report.plus(again.ensure(ensurer.left, report.start, report.end, interval))
        done = {t: rows for t, rows in kept["rows"].items() if t not in report.failed}
        expected += _ranges_from_every_bar(again, kept["gaps"], done, interval)
    assert (report.tickers_fetched, report.failed) == (len(TICKERS) - 1, [BAD])
    logged = _logged(lake)
    assert logged == sorted(expected)
    # the cases are really in there: two gaps, no bars at all, an open day
    assert len([r for r in logged if r[0] == "HELD.US"]) >= 2
    assert {r[5] for r in logged if r[0] == DEAD} == {0}
    assert BAD not in {r[0] for r in logged}
    assert max(r[3] for r in logged) == date(2025, 6, 29)


def test_a_tickers_bars_are_let_go_once_stored(lake, monkeypatch):
    many = [f"M{i:02d}.US" for i in range(12)]
    monkeypatch.setattr("tests.integration.test_ensure_memory.SERIES", SERIES | dict.fromkeys(
        many, SERIES["FULL.US"]
    ))  # fmt: skip
    source = _Vendor()
    bars: dict[str, list[weakref.ref]] = {}
    fetch = source.fetch_intraday_bars

    def fetched(ticker, *args, **kwargs):
        rows = fetch(ticker, *args, **kwargs)
        bars.setdefault(ticker, []).extend(weakref.ref(r) for r in rows)
        return rows

    monkeypatch.setattr(source, "fetch_intraday_bars", fetched)
    stored: list[str] = []
    ahead: list[int] = []
    upsert = lake.upsert_bars

    def spy(frame, **kwargs):
        ticker = frame["ticker"].iloc[0]
        kept = [t for t in stored if any(ref() is not None for ref in bars[t])]
        assert kept == [], "bars of stored tickers are still in memory"
        ahead.append(len(set(bars) - {*stored, ticker}))
        stored.append(ticker)
        return upsert(frame, **kwargs)

    monkeypatch.setattr(lake, "upsert_bars", spy)
    # one ticker is about 2,800 bars: two of them may wait for the writer
    ensurer = _ensurer(lake, source, prefetch_bars=6_000)
    report = ensurer.ensure(many, START, END, HOURLY)
    assert report.tickers_fetched == len(many) and stored == many
    assert max(ahead) <= 2


def test_a_hole_left_by_an_update_that_failed_part_way_is_found(lake):
    """The newest bars were there already, then the update of the years
    before them stopped in the middle."""
    one, window = ["FULL.US"], (START, date(2025, 5, 30))
    pipeline = IngestPipeline(_Vendor(), lake, clock=lambda: NOW)
    pipeline.run_intraday_bars(one, HOURLY, since=date(2025, 5, 1), until=window[1])

    class Stops(_Vendor):
        def fetch_intraday_bars(self, ticker, interval, since=None, until=None):
            if since > START:
                raise DataSourceError("the vendor failed")
            return super().fetch_intraday_bars(ticker, interval, since, until)

    broken = IngestPipeline(Stops(), lake, clock=lambda: NOW)
    result = broken.run_intraday_bars(one, HOURLY, since=START, until=date(2025, 4, 30))
    assert result.tickers_failed == 1

    source = _Vendor()
    report = _ensurer(lake, source).ensure(one, *window, HOURLY)
    assert report.tickers_fetched == 1
    first = START + timedelta(days=200)
    # the first request's last day with bars is the Monday before
    assert source.asked[0][1] == first and source.asked[-1][2] == date(2025, 4, 30)
    stored = lake.get_bars("FULL.US", HOURLY, datetime(2024, 3, 1), datetime(2025, 5, 31))
    days = {ts.date() for ts in stored["timestamp"]}
    assert days == set(_Vendor()._days("FULL.US", *window))


def test_quiet_weeks_are_asked_for_once_and_in_one_range(lake, monkeypatch):
    quiet = {date(2024, m, 1) + timedelta(days=i) for m in (5, 8, 11) for i in range(14)}
    series = SERIES | {"QUIET.US": (date(2020, 1, 1), END, quiet)}
    monkeypatch.setattr("tests.integration.test_ensure_memory.SERIES", series)
    window = (["QUIET.US"], START, date(2025, 5, 30), HOURLY)
    IngestPipeline(_Vendor(), lake, clock=lambda: NOW).run_intraday_bars(
        window[0], HOURLY, since=window[1], until=window[2]
    )
    source = _Vendor(span=None)
    report = _ensurer(lake, source).ensure(*window)
    assert (report.gaps, len(source.asked)) == (1, 1)
    assert source.asked[0][1:] == (date(2024, 5, 1), date(2024, 11, 14))
    assert _ensurer(lake, source).ensure(*window).tickers_up_to_date == 1
    assert len(source.asked) == 1


def test_long_weekends_are_no_holes(lake):
    window = (["FULL.US"], START, date(2025, 5, 30), HOURLY)
    IngestPipeline(_Vendor(), lake, clock=lambda: NOW).run_intraday_bars(
        window[0], HOURLY, since=window[1], until=window[2]
    )
    source = _Vendor()
    assert _ensurer(lake, source).ensure(*window).tickers_up_to_date == 1
    assert source.asked == []
