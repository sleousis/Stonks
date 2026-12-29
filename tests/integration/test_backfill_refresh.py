"""A finished backfill keeps its data current: units go back in the queue
once they are old, after the ones never fetched, inside the same budget.
Fake vendors, no network."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest

from stonks.ingest.backfill.registry import all_phases
from stonks.ingest.backfill.service import backfill_status
from stonks.ingest.backfill.settings import BackfillSettings
from stonks.ingest.backfill.state import BackfillState
from stonks.ingest.schemas import SymbolListing
from tests.integration.test_backfill_reference_phases import (
    FreeSource,
    RefVendor,
    _free,
    _settings,
)
from tests.integration.test_backfill_runner import Clock, FakeVendor, _run


@pytest.fixture
def clock() -> Clock:
    c = Clock(datetime(2026, 10, 12, 9, 0, tzinfo=UTC))
    c.slept = []
    return c


@pytest.fixture
def vendor() -> FakeVendor:
    return FakeVendor()


def _fill(lake, state, vendor, clock, phases, settings=None, **kwargs):
    kwargs.setdefault("until_budget", True)
    vendor.requests.clear()
    return _run(lake, state, vendor, clock, settings, phases=phases, **kwargs)


def test_symbols_and_corporate_actions_are_fetched_again_after_a_week(lake, state, vendor, clock):
    _fill(lake, state, vendor, clock, ["symbols", "actions"])
    actions = {r for r in vendor.requests if "OLD.US" not in r}

    clock.now += timedelta(days=6)
    _fill(lake, state, vendor, clock, ["symbols", "actions"])
    assert vendor.requests == []

    clock.now += timedelta(days=2)
    report, bstate, _ = _fill(lake, state, vendor, clock, ["symbols", "actions"])
    assert report.stopped == "finished"
    # everything but the delisted stock, whose splits do not change any more
    assert set(vendor.requests) == actions
    assert bstate.summary()["actions"].remaining == 0


def test_prices_and_other_history_are_fetched_once(lake, state, vendor, clock):
    _fill(lake, state, vendor, clock, ["symbols", "daily"])
    clock.now += timedelta(days=400)
    _fill(lake, state, vendor, clock, ["daily"])
    assert vendor.requests == []


def test_a_new_ticker_goes_before_the_old_ones_and_the_budget_holds(
    lake, state, vendor, clock, monkeypatch
):
    _fill(lake, state, vendor, clock, ["symbols", "actions"])
    listed = type(vendor).list_symbols

    def with_new(self, exchange):
        more = [SymbolListing(ticker="ZNEW.US", security_type="common_stock")]
        return listed(self, exchange) + (more if exchange == "US" else [])

    monkeypatch.setattr(type(vendor), "list_symbols", with_new)
    clock.now += timedelta(days=8)
    _fill(lake, state, vendor, clock, ["symbols"])
    before, began = vendor.calls, clock.now.replace(microsecond=0)
    report, bstate, _ = _fill(lake, state, vendor, clock, ["actions"], max_calls=2)
    assert report.stopped == "cap"
    assert vendor.calls - before <= 2
    assert vendor.requests and all("ZNEW.US" in r for r in vendor.requests)
    left = backfill_status(bstate, BackfillSettings(), phases=["actions"], today=clock.now)
    [phase] = left.phases
    assert phase.refresh_left == phase.remaining > 0
    assert phase.fetched_at is not None and phase.fetched_at >= began


def test_a_setting_turns_the_refresh_of_a_phase_off_or_changes_it(lake, state, vendor, clock):
    _fill(lake, state, vendor, clock, ["symbols", "actions"])
    clock.now += timedelta(days=30)
    off = BackfillSettings(requests_per_minute=1000, refresh_days={"actions": 0})
    _fill(lake, state, vendor, clock, ["actions"], off)
    assert vendor.requests == []
    slow = BackfillSettings(requests_per_minute=1000, refresh_days={"actions": 60})
    _fill(lake, state, vendor, clock, ["actions"], slow)
    assert vendor.requests == []
    clock.now += timedelta(days=31)
    _fill(lake, state, vendor, clock, ["actions"], slow)
    assert vendor.requests


def test_edgar_asks_only_for_the_reports_filed_since(lake, state, vendor, clock):
    class Since(FreeSource):
        def fetch_filings(self, ticker, since=None, until=None, forms=None):
            self.asked = since
            return super().fetch_filings(ticker)

        def fetch_insider_filings(self, ticker, since=None, until=None):
            self.insiders_asked = since
            return super().fetch_insider_filings(ticker)

    _fill(lake, state, vendor, clock, ["symbols"], _settings())
    free = Since()
    _fill(lake, state, vendor, clock, ["edgar"], _settings(), sources=_free(free))
    assert free.asked is None
    first = clock.now.date()
    clock.now += timedelta(days=8)
    _fill(lake, state, vendor, clock, ["edgar"], _settings(), sources=_free(free))
    assert free.asked == free.insiders_asked == first - timedelta(days=7)
    assert free.requests == ["filings:AAA.US", "insiders:AAA.US"] * 2


def test_the_rate_curves_of_this_year_and_the_last_are_fetched_again(lake, state, clock):
    vendor = RefVendor()
    settings = _settings(treasury_start_year=2023)
    _fill(lake, state, vendor, clock, ["treasury"], settings)
    assert len(vendor.requests) == 4 * 4  # four curves, 2023 to 2026
    clock.now += timedelta(days=8)
    _fill(lake, state, vendor, clock, ["treasury"], settings)
    assert len(vendor.requests) == 4 * 2


def test_the_free_daily_files_are_one_unit_fetched_every_day(lake, state, vendor, clock):
    free = FreeSource()
    settings = _settings(borrow_markets=["usa"], tvl_chains=["ethereum"])
    for _ in range(3):
        _, bstate, _ = _fill(
            lake, state, vendor, clock, ["borrow", "tvl"], settings, sources=_free(free)
        )
        clock.now += timedelta(days=1)
    assert free.requests.count("borrow:usa") == 3
    assert free.requests.count("tvl:ethereum") == 3
    assert bstate.summary()["borrow"].total == 1


def test_a_run_that_waits_for_the_reset_counts_its_refreshes_in_the_estimate(
    lake, state, vendor, clock
):
    _fill(lake, state, vendor, clock, ["symbols", "actions"])
    bstate = BackfillState(state, clock=clock)
    status = backfill_status(bstate, BackfillSettings(), phases=["actions"], today=clock.now)
    first_cost = status.phases[0].calls / status.phases[0].done
    for _ in range(3):
        clock.now += timedelta(days=8)
        _fill(lake, state, vendor, clock, ["actions"])
    clock.now += timedelta(days=8)
    _fill(lake, state, vendor, clock, ["actions"], max_calls=1)
    [phase] = backfill_status(
        bstate, BackfillSettings(), phases=["actions"], today=clock.now
    ).phases
    assert phase.remaining
    assert phase.calls_left <= round(first_cost * phase.remaining) + 1


def test_which_phases_keep_their_data_current():
    """What changes is fetched again. Prices have the daily top-up, the
    calendars their own job, and intraday bars their own windows."""
    never = {p.phase_id for p in all_phases() if p.refresh_after is None and not p.on_request}
    bars = {"daily", "daily_topup", "intraday_1h", "intraday_5m", "intraday_1m"}
    assert never == bars | {"calendars"}


@pytest.mark.parametrize("day", [date(2026, 10, 12)])
def test_old_units_named_after_a_day_end_with_nothing_fetched(day):
    from stonks.ingest.backfill.base import passed_day

    assert passed_day(f"usa:{day.isoformat()}")
    assert not passed_day("usa")
    assert not passed_day("curve:2026")
