"""Price alerts on real-time prices (REQ-LEAD-LIVE-1): the same rules, state and
firing as the daily run, for the people who may use real-time prices."""

from __future__ import annotations

from contextlib import nullcontext
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

import pandas as pd
import pytest

from stonks.price_alerts import run_price_alerts
from stonks.price_alerts.live import LivePriceAlerts
from stonks.store.state import SqliteState
from tests.unit.test_price_alerts import _add_rule, _bars, _user

T0 = datetime(2026, 4, 2, 15, 0, tzinfo=UTC)


@dataclass(frozen=True)
class Quote:
    ticker: str
    price: float
    at: datetime


@pytest.fixture
def state(tmp_path):
    st = SqliteState(tmp_path / "state.sqlite")
    st.migrate()
    yield st
    st.close()


class Setup:
    def __init__(self, state, lake) -> None:
        self.state, self.lake = state, lake
        self.sent: list = []
        self.alice = _user(state, "alice")
        self.live = LivePriceAlerts(
            lambda: nullcontext(state), lambda: nullcontext(lake), lambda _s: self.sent.append
        )

    def price(self, price: float, minutes: int = 0, people=None):
        at = T0 + timedelta(minutes=minutes)
        who = {self.alice} if people is None else people
        return self.live.run([Quote("UP.US", price, at)], who, at)

    def close(self, day: str, price: float):
        _bars(self.lake, "UP.US", [(day, price)])
        return run_price_alerts(
            self.state,
            self.lake,
            as_of=date.fromisoformat(day),
            publish=self.sent.append,
            now=T0 + timedelta(hours=7),
        )


@pytest.fixture
def setup(state, lake) -> Setup:
    _bars(lake, "UP.US", [("2026-03-31", 98.0), ("2026-04-01", 99.0)])
    return Setup(state, lake)


def test_a_live_price_crosses_the_level_against_the_last_close(setup):
    _add_rule(setup.state, "pal_a", setup.alice, "crosses_above", ticker="UP.US", level=100.0)
    assert setup.price(99.5) == []
    [fired] = setup.price(100.5, 1)
    assert fired.title == "UP.US crossed above 100"
    assert ", at 15:01 UTC on 2026-04-02" in setup.sent[0].body
    # a once rule is spent
    assert setup.price(99.0, 2) == [] and setup.price(101.0, 3) == []
    assert len(setup.sent) == 1


def test_only_the_people_who_may_use_live_prices_are_checked(setup):
    _add_rule(setup.state, "pal_a", setup.alice, "crosses_above", ticker="UP.US", level=100.0)
    assert setup.price(101.0, people={"usr_other"}) == []
    assert setup.price(101.0, people=set()) == []
    assert setup.state.sql("SELECT * FROM price_alert_state") == []


def test_the_close_of_a_day_that_fired_live_fires_no_second_time(setup):
    _add_rule(
        setup.state,
        "pal_a",
        setup.alice,
        "crosses_above",
        ticker="UP.US",
        level=100.0,
        trigger_mode="every",
    )
    assert setup.price(101.0)
    assert setup.price(99.8, 5) == []  # back under it, inside the band
    run = setup.close("2026-04-02", 102.0)
    assert (run.checked, run.fired) == (1, 0)
    assert len(setup.sent) == 1
    # the next day starts from that close, far enough under it to fire again
    assert setup.close("2026-04-03", 98.0).fired == 0
    assert setup.close("2026-04-06", 101.0).fired == 1


def test_the_close_is_still_checked_after_a_quiet_live_day(setup):
    _add_rule(setup.state, "pal_a", setup.alice, "crosses_above", ticker="UP.US", level=100.0)
    assert setup.price(99.2) == []
    assert setup.close("2026-04-02", 100.4).fired == 1


def test_an_older_price_than_the_last_look_is_no_news(setup):
    _add_rule(setup.state, "pal_a", setup.alice, "crosses_above", ticker="UP.US", level=100.0)
    setup.price(99.5, 10)
    assert setup.price(101.0, 5) == []


def test_a_move_in_percent_fires_once_a_day_on_the_way(setup, lake):
    days = pd.bdate_range(end="2026-04-01", periods=8)
    _bars(lake, "UP.US", [(d.date().isoformat(), 100.0) for d in days])
    _add_rule(
        setup.state,
        "pal_m",
        setup.alice,
        "moves_pct",
        ticker="UP.US",
        pct=5.0,
        window_days=3,
        trigger_mode="every",
    )
    assert setup.price(103.0) == []
    assert setup.price(106.0, 1)
    assert setup.price(107.0, 2) == []
    assert setup.price(104.0, 3) == [] and setup.price(108.0, 4) == []  # once a day


def test_a_split_since_the_last_look_never_fires(setup, lake):
    _add_rule(setup.state, "pal_a", setup.alice, "crosses_below", ticker="UP.US", level=60.0)
    lake.con.execute(
        "INSERT INTO stock_splits (ticker, date, ratio) VALUES ('UP.US', DATE '2026-04-02', 2.0)"
    )
    # 99 yesterday is 49.5 in today's shares, already under the level
    assert setup.price(49.0) == []


def test_a_live_price_never_checks_a_date_alert(setup):
    """An earnings alert reads the calendar: no price fires it or spends it."""
    setup.state.execute(
        "INSERT INTO price_alert_rules (id, owner_id, target_kind, ticker, condition, days_ahead,"
        " created_at, updated_at) VALUES ('pal_e', ?, 'ticker', 'UP.US', 'earnings_within', 7,"
        " '2026-01-01', '2026-01-01')",
        [setup.alice],
    )
    assert setup.price(99.5) == [] and setup.price(500.0, 1) == []
    assert setup.sent == []
    assert setup.state.sql("SELECT 1 FROM price_alert_state") == []
