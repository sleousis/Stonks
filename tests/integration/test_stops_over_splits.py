"""Protective stops over a stock split.

100 shares with a stop at 180 become 400 shares worth a quarter each on the
ex-date of a 4:1 split. Everything that compares the ledger with the broker,
or a stop with a price, has to count in the same shares: the ``live_stops``
job after the open, the stop a person attached to a manual entry, the alert
for a position with no stop, and the sweep that fills a paper book's stops."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta

import pandas as pd
import pytest

import tests.integration.test_tick_modes as modes
from stonks.connections.providers.fake import fake_position
from stonks.production.live.stops import live_books_of, sync_live_books
from stonks.production.risk import RiskPolicy
from stonks.production.rules.settings import RuleSettings
from stonks.production.tick import load_tick_plan, run_tick

DAY1, DAY2, DAY3 = modes.DAY1, modes.DAY2, modes.DAY3
STOPS_ON = RiskPolicy(rules=RuleSettings.model_validate({"protective_stops": {"enabled": True}}))
SETTINGS_ON = replace(modes.SETTINGS, risk=STOPS_ON)
#: 4:1, and one new share for ten old ones.
RATIOS = pytest.mark.parametrize("ratio", [4.0, 0.1], ids=["4 for 1", "1 for 10"])


@pytest.fixture(autouse=True)
def _clean_fakes():
    modes.fake.FAKE_BOOKS.clear()
    modes.reset_limiters()
    yield
    modes.fake.FAKE_BOOKS.clear()
    modes.reset_limiters()


@pytest.fixture
def world(tmp_path, lake_trending):
    w = modes.World(tmp_path, lake_trending)
    yield w
    w.state.close()


def tick(world, as_of, settings=SETTINGS_ON):
    plan = load_tick_plan(world.state, settings, traders=world.traders)
    result = run_tick(world.state, world.lake, world.registry, settings, as_of=as_of, plan=plan)
    # the fake broker stamps its fills with the real clock
    world.state.execute(
        "UPDATE fills SET filled_at = ? WHERE filled_at > '2026-06-01'",
        [f"{as_of.isoformat()}T20:00:00+00:00"],
    )
    return result


def morning(world, as_of, *, lake="open", settings=SETTINGS_ON):
    """The ``live_stops`` job half an hour after the open of ``as_of``."""
    plan = load_tick_plan(world.state, settings, traders=world.traders, dry_run=True)
    books = live_books_of(plan, settings)
    account = {b.portfolio_id: _account(world, b.portfolio_id) for b in books}
    result = sync_live_books(
        world.state,
        world.lake if lake == "open" else None,
        books,
        lambda pid: world.traders(account[pid]),
        as_of=as_of,
    )
    return result[world.live]


def _account(world, portfolio_id):
    from stonks.accounts import PortfolioRepository, Scope

    return PortfolioRepository(world.state).get(Scope.service("t"), portfolio_id)


def close_on(world, day: date) -> float:
    [close] = world.lake.sql(
        "SELECT close FROM prices WHERE ticker = 'UP.US' AND date = ?", [day]
    )["close"]  # fmt: skip
    return float(close)


def split(world, ratio: float, *, day: date = DAY2, bars: int = 2) -> float:
    """UP.US splits on ``day``: the lake knows the split and holds ``bars``
    flat bars in new shares from then on, and the broker's account shows the
    new shares. Returns the price after the split."""
    price = close_on(world, DAY1) / ratio
    world.lake.con.execute(
        "DELETE FROM bars WHERE ticker = 'UP.US' AND timestamp >= ?", [pd.Timestamp(day)]
    )
    if bars:
        world.lake.upsert_prices(
            pd.DataFrame(
                [
                    {"ticker": "UP.US", "date": day + timedelta(days=i), "open": price,
                     "high": price * 1.001, "low": price * 0.999, "close": price,
                     "adj_close": price, "volume": 1_000_000}
                    for i in range(bars)
                ]
            )
        )  # fmt: skip
    world.lake.upsert_stock_splits(pd.DataFrame([{"ticker": "UP.US", "date": day, "ratio": ratio}]))
    [account] = world.book.accounts
    world.book.positions[account.id] = [
        replace(p, quantity=p.quantity * ratio) for p in world.book.positions[account.id]
    ]
    world.book.quotes["UP.US"] = price
    return price


def held_at_broker(world) -> float:
    [account] = world.book.accounts
    return sum(p.quantity for p in world.book.positions[account.id] if p.ticker == "UP.US")


def stops(world, portfolio_id, *, working=True):
    where = " AND status IN ('pending', 'partially_filled')" if working else ""
    return world.state.sql(
        "SELECT client_id, side, quantity, stop_price, state, status FROM orders"
        f" WHERE portfolio_id = ? AND protective = 1 AND ticker = 'UP.US'{where}"
        " ORDER BY created_at, rowid",
        [portfolio_id],
    )


# ---- the live_stops job ------------------------------------------------------------


@RATIOS
def test_the_morning_after_a_split_the_stop_still_covers_every_share(world, ratio):
    tick(world, DAY1)
    split(world, ratio)
    tick(world, DAY2)
    [stop] = stops(world, world.live)
    assert stop["quantity"] == pytest.approx(held_at_broker(world))

    assert morning(world, DAY3) == {"placed": 0, "cancelled": 0, "kept": 1}
    assert [s["client_id"] for s in stops(world, world.live)] == [stop["client_id"]]


@RATIOS
def test_on_the_split_morning_the_stop_is_left_alone(world, ratio):
    """The evening run has not touched the ledger yet, so the stop there is
    still in old shares."""
    tick(world, DAY1)
    split(world, ratio, bars=0)
    assert morning(world, DAY2) == {"placed": 0, "cancelled": 0, "kept": 1}


@RATIOS
def test_a_stop_the_broker_cancelled_at_the_split_comes_back_in_new_shares(world, ratio):
    """Brokers cancel resting orders at a split. The new stop counts and
    prices in new shares, although every bar in the lake is from before."""
    tick(world, DAY1)
    [before] = stops(world, world.live)
    price = split(world, ratio, bars=0)
    world.book.resting.clear()
    known = world.book.orders[before["client_id"]]
    world.book.orders[before["client_id"]] = replace(known, status="cancelled", state="cancelled")

    assert morning(world, DAY2)["placed"] == 1
    [after] = stops(world, world.live)
    assert after["quantity"] == pytest.approx(before["quantity"] * ratio)
    assert after["stop_price"] == pytest.approx(before["stop_price"] / ratio, rel=1e-6)
    assert after["stop_price"] < price

    # and the evening run does not carry it over the split a second time
    split_bar = {"ticker": "UP.US", "date": DAY2, "open": price, "high": price, "low": price,
                 "close": price, "adj_close": price, "volume": 1_000_000}  # fmt: skip
    world.lake.upsert_prices(pd.DataFrame([split_bar]))
    tick(world, DAY2)
    [evening] = stops(world, world.live)
    assert evening["client_id"] == after["client_id"]
    assert evening["quantity"] == pytest.approx(after["quantity"])
    assert evening["stop_price"] == pytest.approx(after["stop_price"])


@RATIOS
def test_with_the_lake_locked_a_working_stop_is_never_resized(world, ratio):
    """Another process holds the lake, so the split cannot be read: the
    account holds more (or fewer) shares than the ledger explains. The stop
    stays, and the job says why."""
    tick(world, DAY1)
    split(world, ratio, bars=0)
    assert morning(world, DAY2, lake="locked") == {"placed": 0, "cancelled": 0, "kept": 1}

    # the evening run recorded the split, so the morning after needs no lake
    price = close_on(world, DAY1) / ratio
    world.lake.upsert_prices(
        pd.DataFrame([{"ticker": "UP.US", "date": DAY2, "open": price, "high": price,
                       "low": price, "close": price, "adj_close": price, "volume": 1_000_000}])
    )  # fmt: skip
    tick(world, DAY2)
    assert morning(world, DAY3, lake="locked") == {"placed": 0, "cancelled": 0, "kept": 1}


def test_with_the_lake_locked_no_stop_is_placed_on_a_count_nobody_can_check(world):
    tick(world, DAY1, settings=modes.SETTINGS)  # no stop yet
    split(world, 4.0, bars=0)
    out = morning(world, DAY2, lake="locked")
    assert out["placed"] == 0 and world.book.resting == {}
    assert out["unprotected"] == [
        "UP.US: a split may have changed it and the data was not readable"
    ]


def test_with_the_lake_locked_an_entry_the_ledger_explains_gets_its_stop(world):
    tick(world, DAY1, settings=modes.SETTINGS)
    assert morning(world, DAY2, lake="locked")["placed"] == 1
    assert stops(world, world.live)[0]["quantity"] == pytest.approx(held_at_broker(world))


@RATIOS
def test_shares_bought_after_the_split_grow_the_stop_by_themselves_only(world, ratio):
    """The owner's own shares in the same account stay out of it."""
    tick(world, DAY1)
    split(world, ratio)
    tick(world, DAY2)
    [account] = world.book.accounts
    mine = held_at_broker(world)
    world.book.positions[account.id] = [fake_position("UP", mine + 7.0, 1.0)]
    assert morning(world, DAY3) == {"placed": 0, "cancelled": 0, "kept": 1}
    assert stops(world, world.live)[0]["quantity"] == pytest.approx(mine)


# ---- a paper book's sweep ------------------------------------------------------------


def paper_position(world) -> float:
    import json

    [snap] = world.state.sql(
        "SELECT positions_json FROM portfolio_snapshots WHERE portfolio_id = ?"
        " ORDER BY rowid DESC LIMIT 1",
        [world.sim],
    )
    return json.loads(snap["positions_json"]).get("UP.US", 0.0)


@RATIOS
def test_a_split_is_not_a_stop_out(world, ratio):
    """The price is a quarter of yesterday's and nothing was lost."""
    tick(world, DAY1)
    shares = paper_position(world)
    [before] = stops(world, world.sim)
    split(world, ratio)
    for day in (DAY2, DAY3):
        tick(world, day)
        [stop] = stops(world, world.sim, working=False)
        assert stop["client_id"] == before["client_id"] and stop["state"] == "accepted"
        assert stop["quantity"] == pytest.approx(shares * ratio)
        assert stop["stop_price"] == pytest.approx(before["stop_price"] / ratio)
        assert paper_position(world) == pytest.approx(shares * ratio)


@RATIOS
def test_a_real_fall_after_the_split_sells_every_new_share(world, ratio):
    tick(world, DAY1)
    shares = paper_position(world)
    [before] = stops(world, world.sim)
    price = split(world, ratio, bars=1)
    level = before["stop_price"] / ratio
    world.lake.upsert_prices(
        pd.DataFrame([{"ticker": "UP.US", "date": DAY2, "open": price, "high": price,
                       "low": level * 0.9, "close": level * 0.95, "adj_close": level * 0.95,
                       "volume": 1_000_000}])
    )  # fmt: skip
    tick(world, DAY2)
    [stop] = [s for s in stops(world, world.sim, working=False) if s["state"] == "filled"]
    [fill] = world.state.sql(
        "SELECT quantity, price FROM fills WHERE order_client_id = ?", [stop["client_id"]]
    )
    assert fill["quantity"] == pytest.approx(shares * ratio)
    assert fill["price"] == pytest.approx(level)
    # the finished row says what traded
    assert stop["quantity"] == pytest.approx(shares * ratio)
    assert stop["stop_price"] == pytest.approx(level)


def test_a_stop_hit_before_the_split_is_booked_in_the_shares_of_its_day(world):
    """No run for two days: the stop was hit on Wednesday, the split came on
    Thursday, and the run on Thursday books both."""
    tick(world, DAY1)
    shares = paper_position(world)
    [before] = stops(world, world.sim)
    split(world, 4.0, day=DAY3, bars=1)
    level = before["stop_price"]
    world.lake.upsert_prices(
        pd.DataFrame([{"ticker": "UP.US", "date": DAY2, "open": level + 1, "high": level + 2,
                       "low": level - 3, "close": level - 2, "adj_close": level - 2,
                       "volume": 1_000_000}])
    )  # fmt: skip
    tick(world, DAY3)
    [fill] = world.state.sql(
        "SELECT quantity, price, filled_at FROM fills WHERE order_client_id = ?",
        [before["client_id"]],
    )
    assert str(fill["filled_at"]).startswith(DAY2.isoformat())
    assert fill["quantity"] == pytest.approx(shares)
    assert fill["price"] == pytest.approx(level)


# ---- a price in pence ------------------------------------------------------------------


def test_a_paper_stop_on_a_price_in_pence_triggers_in_pounds(world):
    world.lake.con.execute("UPDATE instruments SET currency = 'GBX' WHERE id = 'UP.US'")
    tick(world, DAY1)
    [stop] = stops(world, world.sim)
    level = stop["stop_price"]
    assert level < 2.0  # pounds
    shares = paper_position(world)
    world.lake.upsert_prices(
        pd.DataFrame([{"ticker": "UP.US", "date": DAY2, "open": level * 100 + 2,
                       "high": level * 100 + 3, "low": level * 100 - 5,
                       "close": level * 100 - 4, "adj_close": level * 100 - 4,
                       "volume": 1_000_000}])
    )  # fmt: skip
    tick(world, DAY2)
    [fill] = world.state.sql(
        "SELECT quantity, price FROM fills WHERE order_client_id = ?", [stop["client_id"]]
    )
    assert fill["price"] == pytest.approx(level)
    assert fill["quantity"] == pytest.approx(shares)


# ---- the stop a person attached to their own entry ----------------------------------------


@RATIOS
def test_a_manual_stop_placed_after_the_split_is_in_new_shares(state, lake_trending, ratio):
    """A limit entry with a stop filled in the afternoon. Before the next
    morning's job could place the stop, the stock split."""
    from stonks.production.live.stops import LiveBook, ProtectiveStopSettings
    from tests.unit.test_manual_orders import WorkingBroker

    pf, entry = "pf_default", "mo_1"
    broker = WorkingBroker()
    broker.portfolio.positions["UP.US"] = 40.0 * ratio
    at = f"{DAY1.isoformat()}T19:00:00+00:00"
    state.execute(
        "INSERT INTO orders (client_id, ticker, side, quantity, order_type, limit_price, status,"
        " state, origin, portfolio_id, decided_at, decision_context_json, created_at, updated_at)"
        " VALUES (?, 'UP.US', 'buy', 40, 'limit', 190, 'filled', 'filled', 'manual', ?, ?,"
        " '{\"stop_price\": 170.0}', ?, ?)",
        [entry, pf, at, at, at],
    )
    state.execute(
        "INSERT INTO fills (order_client_id, ticker, quantity, price, fee, filled_at,"
        " portfolio_id) VALUES (?, 'UP.US', 40, 190, 0, ?, ?)",
        [entry, at, pf],
    )
    lake_trending.upsert_stock_splits(
        pd.DataFrame([{"ticker": "UP.US", "date": DAY2, "ratio": ratio}])
    )
    live = LiveBook(portfolio_id=pf, settings_for=lambda _sid: ProtectiveStopSettings(),
                    enabled=False)  # fmt: skip
    out = sync_live_books(state, lake_trending, [live], lambda _pid: broker, as_of=DAY2)
    assert out[pf]["manual_placed"] == 1
    [stop] = state.sql("SELECT quantity, stop_price FROM orders WHERE client_id = 'mo_1:stop'")
    assert stop["quantity"] == pytest.approx(40.0 * ratio)
    assert stop["stop_price"] == pytest.approx(170.0 / ratio)
