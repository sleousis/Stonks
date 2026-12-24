"""The vendor's final minutes replace the streamed ones after the close
(REQ-LEAD-LIVE-11)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pandas as pd
import pytest

from stonks.config import Settings
from stonks.core.interval import Interval
from stonks.core.stream import StreamBar
from stonks.scheduling.config import default_jobs
from stonks.scheduling.jobs import JobSpec, RunContext, stream_final_body
from stonks.scheduling.triggers import DailyTrigger, Fire
from stonks.streaming.final_bars import finalize, waiting
from stonks.streaming.writer import BarWriter

DAY = date(2026, 9, 28)
OPEN = datetime(2026, 9, 28, 13, 30, tzinfo=UTC)
ONE = timedelta(minutes=1)
#: 04:15 UTC on the next day, when the job runs.
NIGHT = datetime(2026, 9, 29, 4, 15, tzinfo=UTC)


def streamed(lake, minutes, ticker="A.US", day=0):
    w = BarWriter(lake.bar_store)
    start = OPEN + timedelta(days=day)
    w.add(
        [
            StreamBar(
                ticker, start + n * ONE, Interval.MIN_1, 10, 10, 10, 10, 1, "x", False, "venue"
            )
            for n in minutes
        ]
    )
    w.flush()


class Vendor:
    """The ingest pipeline's place: final bars of the minutes it has."""

    def __init__(self, lake, minutes):
        self.lake = lake
        self.minutes = minutes
        self.calls = []

    def run_intraday_bars(self, tickers, interval, since, until):
        self.calls.append((sorted(tickers), interval.code, since, until))
        rows = [
            {
                "ticker": t,
                "timestamp": OPEN.replace(tzinfo=None) + n * ONE,
                "open": 10.0,
                "high": 10.0,
                "low": 10.0,
                "close": 10.0,
                "adj_close": 10.0,
                "volume": 900.0,
            }
            for t in tickers
            for n in self.minutes.get(t, ())
        ]
        if rows:
            self.lake.upsert_bars(pd.DataFrame(rows), interval=interval)


def volumes(lake, ticker="A.US"):
    frame = lake.get_bars(ticker, Interval.MIN_1, datetime(2026, 9, 28), datetime(2026, 9, 30))
    first = OPEN.replace(tzinfo=None)
    return {
        int((t - first) / ONE): v for t, v in zip(frame["timestamp"], frame["volume"], strict=True)
    }


def left(lake, ticker="A.US"):
    return lake.stream_coverage(
        ticker, Interval.MIN_1, datetime(2026, 9, 1), datetime(2026, 10, 30)
    )


def test_final_bars_replace_the_streamed_ones(lake):
    streamed(lake, range(5))
    vendor = Vendor(lake, {"A.US": range(-3, 5)})
    finalize(vendor, lake, NIGHT)
    assert vendor.calls == [(["A.US"], "1m", DAY, DAY)]
    assert set(volumes(lake).values()) == {900} and len(volumes(lake)) == 8
    assert left(lake) == {}
    # nothing is left to fetch the next night
    assert waiting(lake, NIGHT + timedelta(days=1)) == {}


def test_a_minute_the_vendor_does_not_have_is_removed(lake):
    streamed(lake, range(5))
    finalize(Vendor(lake, {"A.US": [0, 1, 3, 4]}), lake, NIGHT)
    assert volumes(lake) == {0: 900, 1: 900, 3: 900, 4: 900}
    assert left(lake) == {}


def test_a_day_the_vendor_sent_nothing_for_waits(lake):
    streamed(lake, range(3))
    streamed(lake, range(3), "B.US")
    finalize(Vendor(lake, {"B.US": range(3)}), lake, NIGHT)
    assert volumes(lake) == {0: 1, 1: 1, 2: 1}
    assert list(waiting(lake, NIGHT + timedelta(days=1))) == ["A.US"]
    # and is given up after a week, its bars still marked
    assert waiting(lake, NIGHT + timedelta(days=9)) == {}
    assert len(left(lake)) == 3


def test_minutes_after_the_vendors_last_one_stay(lake):
    streamed(lake, range(6))
    finalize(Vendor(lake, {"A.US": range(4)}), lake, NIGHT)
    assert volumes(lake) == {0: 900, 1: 900, 2: 900, 3: 900, 4: 1, 5: 1}


def test_a_streamed_bar_whose_final_one_was_refused_stays(lake):
    streamed(lake, range(5))
    lake.con.execute(
        "INSERT INTO quarantined_bars (ticker, timestamp, interval, reasons, quarantined_at)"
        " VALUES ('A.US', ?, '1m', 'spike', ?)",
        [OPEN.replace(tzinfo=None) + 2 * ONE, NIGHT.replace(tzinfo=None)],
    )
    finalize(Vendor(lake, {"A.US": [0, 1, 3, 4]}), lake, NIGHT)
    assert volumes(lake)[2] == 1


def test_a_day_is_ready_three_hours_after_it_ended(lake):
    streamed(lake, [0])
    assert waiting(lake, datetime(2026, 9, 29, 2, 59, tzinfo=UTC)) == {}
    assert waiting(lake, datetime(2026, 9, 29, 3, 0, tzinfo=UTC)) == {"A.US": [DAY]}


def _ctx(settings, **params):
    return RunContext(
        spec=JobSpec("stream_final", "stream_final", DailyTrigger(NIGHT.time()), params=params),
        fire=Fire(NIGHT, NIGHT.date(), "k"),
        run_id="srun_t",
        now=NIGHT,
        settings=settings,
        notifier=None,  # type: ignore[arg-type]
    )


def test_the_job_asks_the_backfills_source_and_skips_while_live_prices_are_off(monkeypatch):
    monkeypatch.setenv("EODHD_API_KEY", "k")
    on = Settings(streaming={"enabled": True, "backfill_source": "eodhd"})
    assert stream_final_body(_ctx(on)) == {"kind": "stream_final", "source": "eodhd"}
    assert stream_final_body(_ctx(on, source="yahoo"))["source"] == "yahoo"
    assert stream_final_body(_ctx(Settings(streaming={"enabled": False}))) is None


def test_an_install_without_a_data_key_skips_the_job_instead_of_failing_every_night():
    """REQ-LEAD-LIVE-1: live prices ship on, and an install without a key
    starts and runs normally."""
    assert Settings().streaming.enabled
    assert stream_final_body(_ctx(Settings())) is None


@pytest.mark.parametrize("backend", ["in_process", "api", "local"])
def test_every_scheduler_backend_knows_the_job(backend):
    from stonks.scheduling.api_backend import API_ACTIONS
    from stonks.scheduling.in_process import IN_PROCESS_ACTIONS
    from stonks.scheduling.local import LOCAL_ACTIONS

    actions = {"in_process": IN_PROCESS_ACTIONS, "api": API_ACTIONS, "local": LOCAL_ACTIONS}
    out = actions[backend].get("stream_final")(_ctx(Settings(streaming={"enabled": False})))
    assert out.status == "skipped" and out.detail == {"reason": "stream_off"}
    assert "stream_final" in {j.name for j in default_jobs()}
