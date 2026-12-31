"""One live book from the evening run through three sessions.

Entry in the evening, the check before the open, the stops after it, the
check at the end of the day and the gate metrics, against a fake broker. The
book holds a dollar stock, a London stock priced in pence and a stock that
splits 4 for 1 on the second morning, which is also when the stop of the
dollar stock is hit. Every step has to count in the same shares and the same
money, so no session may show a difference and the costs may hold nothing
but what the trades really cost."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta

import pandas as pd
import pytest

import tests.integration.test_stops_over_splits as splits
from stonks.accounts.models import Mode
from stonks.core.clock import FixedClock
from stonks.ingest.schemas import TickerProfile
from stonks.portfolio.settings import ConstructionSettings
from stonks.production.corporate_actions import actions_reader
from stonks.production.live.checks import run_check
from stonks.production.live.gates import gate_days, record_gate_days
from stonks.production.live.stages import change_stage
from stonks.production.pnl_costs import cost_split
from stonks.production.tca import load_order_tca, refresh_benchmarks
from stonks.strategies.examples.buy_and_hold import BuyAndHold
from tests.integration import test_tick_modes as modes
from tests.integration.conftest import _rows_to_df
from tests.paper_seed import seed_status

EVE = modes.DAY1
SESSIONS = (modes.DAY2, modes.DAY3, modes.DAY3 + timedelta(days=1))
DOLLAR, PENCE, SPLITS = "FLAT.US", "LON.LSE", "UP.US"
UNIVERSE = [DOLLAR, PENCE, SPLITS]
ALL_THREE = ConstructionSettings(method="equal_weight_top_n", params={"n": 3})
ENTRIES_ONLY = replace(modes.SETTINGS, universe=UNIVERSE, construction=ALL_THREE)
WITH_STOPS = replace(splits.SETTINGS_ON, universe=UNIVERSE, construction=ALL_THREE)


@pytest.fixture(autouse=True)
def _clean_fakes():
    modes.fake.FAKE_BOOKS.clear()
    modes.reset_limiters()
    yield
    modes.fake.FAKE_BOOKS.clear()
    modes.reset_limiters()


@pytest.fixture
def world(tmp_path, lake_trending):
    lake = lake_trending
    days = pd.bdate_range("2025-10-01", "2026-04-01")
    lake.upsert_prices(
        pd.DataFrame(
            [
                {"ticker": PENCE, "date": d.date(), "open": 2500.0, "high": 2520.0,
                 "low": 2480.0, "close": 2500.0, "adj_close": 2500.0, "volume": 1_000_000}
                for d in days
            ]
        )
    )  # fmt: skip
    lake.upsert_instrument_profile(
        _rows_to_df([TickerProfile(id=PENCE, asset_class="equity", currency="GBX")])
    )
    # a pound for a dollar: the fake account keeps one currency
    lake.upsert_fx_rates(
        pd.DataFrame(
            [{"base_currency": "GBP", "quote_currency": "USD", "observation_date": d.date(),
              "rate": 1.0, "source": "test"} for d in days]
        )
    )  # fmt: skip
    w = modes.World(tmp_path, lake)
    w.registry.register(
        BuyAndHold({"ticker": PENCE, "allocation": 0.4}), reports=[], strategy_id="bh_lon"
    )
    seed_status(w.registry, "bh_lon", "active")
    for strategy in ("bh_flat", "bh_lon"):
        sub = w.subs.subscribe(w.bob, strategy_id=strategy, mode=Mode.PAPER, portfolio_id=w.live).id
        w.state.execute("UPDATE subscriptions SET mode = 'auto' WHERE id = ?", [sub])
    for stage in ("gateway_readonly", "broker_paper"):
        change_stage(
            w.state, w.live, stage, actor="u", reason="r",
            gate_report={"target": stage, "passed": True}, clock=FixedClock(at(EVE, 12)),
        )  # fmt: skip
    # every entry fills at the next open, so its own slippage is nothing
    w.book.quotes = {
        DOLLAR: _open(w, DOLLAR, SESSIONS[0]),
        PENCE: _open(w, PENCE, SESSIONS[0]) / 100,
        SPLITS: _open(w, SPLITS, SESSIONS[0]),
    }
    yield w
    w.state.close()


def at(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime.combine(day, time(hour, minute), tzinfo=UTC)


def _open(world, ticker, day) -> float:
    [price] = world.lake.sql(
        "SELECT open FROM prices WHERE ticker = ? AND date = ?", [ticker, day]
    )["open"]  # fmt: skip
    return float(price)


def _stamp(world, when: datetime) -> None:
    """The run and the fake broker stamp what they write with the real clock."""
    iso = when.isoformat(timespec="seconds")
    for column in ("created_at", "updated_at", "decided_at", "sent_at"):
        world.state.execute(f"UPDATE orders SET {column} = ? WHERE {column} > '2026-06'", [iso])
    world.state.execute("UPDATE fills SET filled_at = ? WHERE filled_at > '2026-06'", [iso])


def _evening(world, day, settings):
    result = splits.tick(world, day, settings=settings)
    _stamp(world, at(day, 20, 45))
    return result


def _check(world, day, kind, hour, minute):
    account = splits._account(world, world.live)
    result = run_check(
        world.state,
        world.traders(account),
        world.live,
        kind,
        clock=FixedClock(at(day, hour, minute)),
        actions=actions_reader(lambda: _Borrowed(world.lake))(UNIVERSE),
        publish=lambda e: None,
        sleep=lambda s: None,
    )
    _stamp(world, at(day, hour, minute))
    return result.report


class _Borrowed:
    """The world's own lake as a context manager that leaves it open."""

    def __init__(self, lake) -> None:
        self.lake = lake

    def __enter__(self):
        return self.lake

    def __exit__(self, *exc) -> None:
        return None


def _after_the_open(world, day):
    out = splits.morning(world, day, settings=WITH_STOPS)
    _stamp(world, at(day, 14, 0))
    return out


def _end_of_day(world, day):
    report = _check(world, day, "eod", 20, 15)
    record_gate_days(world.state, day, clock=FixedClock(at(day, 20, 30)))
    return report


def _held(world) -> dict[str, float]:
    [account] = world.book.accounts
    return {p.ticker: p.quantity for p in world.book.positions[account.id]}


def _resting(world) -> dict[str, tuple[float, float]]:
    """What the broker itself holds: ``ticker -> (shares, stop price)``."""
    return {o.ticker: (o.quantity, o.stop_price) for _, o in world.book.resting.values()}


def test_three_sessions_of_a_live_book(world):
    first, second, third = SESSIONS
    _evening(world, EVE, ENTRIES_ONLY)
    held = _held(world)
    assert set(held) == set(UNIVERSE) and world.book.resting == {}

    # ---- the first session: every entry gets its stop, in its own money
    assert _check(world, first, "sod", 12, 30).items == ()
    assert _after_the_open(world, first)["placed"] == 3
    placed = _resting(world)
    assert {t: q for t, (q, _) in placed.items()} == pytest.approx(held)
    for ticker, (_, level) in placed.items():
        assert 0.7 * world.book.quotes[ticker] < level < world.book.quotes[ticker]
    assert _end_of_day(world, first).items == ()
    _evening(world, first, WITH_STOPS)
    assert _resting(world) == placed  # the evening run agrees with the job

    # ---- the second: one stock splits before the open, one stop is hit
    splits.split(world, 4.0, day=second)
    assert _check(world, second, "sod", 12, 30).items == ()
    [(cid, stop)] = [
        (c, o) for c, (_, o) in world.book.resting.items() if o.ticker == DOLLAR
    ]  # fmt: skip
    world.book.trigger_stop(cid, stop.stop_price - 0.02)
    out = _after_the_open(world, second)
    assert (out["placed"], out["cancelled"]) == (0, 0)
    assert _end_of_day(world, second).items == ()

    # the stop cost two cents a share, the fall to it is the market's
    refresh_benchmarks(world.state, world.lake)
    [row] = load_order_tca(world.state, world.live, client_id=cid)
    assert row.shortfall.impact_cost == pytest.approx(0.02 * stop.quantity)
    lost = stop.quantity * (world.book.quotes[DOLLAR] - stop.stop_price + 0.02)
    costs = cost_split(world.state, world.live, since=None, value_change=-lost)
    assert costs.slippage == pytest.approx(0.02 * stop.quantity)
    assert costs.market == pytest.approx(-lost + costs.fees + costs.slippage)
    _evening(world, second, WITH_STOPS)

    # ---- the third: the split stock's stop counts in new shares
    assert _check(world, third, "sod", 12, 30).items == ()
    out = _after_the_open(world, third)
    assert (out["placed"], out["cancelled"]) == (0, 0)
    shares, level = placed[SPLITS]
    [split_stop] = splits.stops(world, world.live)
    assert split_stop["quantity"] == pytest.approx(shares * 4) == _held(world)[SPLITS]
    assert split_stop["stop_price"] == pytest.approx(level / 4)
    assert _resting(world)[PENCE] == placed[PENCE]
    assert _end_of_day(world, third).items == ()

    days = gate_days(world.state, world.live)
    assert [d.session_date for d in days] == list(SESSIONS)
    assert [(d.drift_items, d.stuck_orders, d.clean) for d in days] == [(0, 0, True)] * 3
