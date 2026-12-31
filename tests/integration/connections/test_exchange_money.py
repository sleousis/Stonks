"""Coins and cash at an exchange against the ledger, on a fake Kraken: fees
taken in the coin (REQ-LEAD-COIN-12), the currency a connection trades in
(REQ-LEAD-COIN-13), and coins Stonks did not buy (REQ-LEAD-COIN-17)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest

from stonks.accounts import AccountsError, NotFound
from stonks.accounts.coins import coin_settings, save_coin_settings
from stonks.connections.base import ConnectionsError
from stonks.connections.exchange_state import exchange_state
from stonks.core.types import Order
from stonks.execution.reconcile import reconcile_orders
from stonks.production.coin_holdings import adopt_coin, coin_holdings
from stonks.production.ownership import ledger_positions_at, owned_positions
from tests.fakes.kraken_server import LEDGER_KEY, FakeKraken
from tests.integration.connections.test_kraken_service import KEYS, config, connected, service_for

BTC = "BTC-EUR.CC"
DAY = datetime(2026, 3, 1, 9, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _ready(monkeypatch):
    from stonks.production.live import first_orders, stage_guard

    monkeypatch.setattr("stonks.connections.service.limiter_for", lambda *_: None)
    monkeypatch.setattr(stage_guard, "guard_live_stage", lambda trader, _lookup: trader)
    monkeypatch.setattr(first_orders, "hold_first_orders", lambda trader, *a, **k: trader)


def exchange(**more) -> FakeKraken:
    more.setdefault("permissions", LEDGER_KEY)
    return FakeKraken(settles=True, **more)


def trade(state, svc, alice, portfolio, clock, cid, side, quantity):
    """One order of the book, sent and reconciled into the ledger."""
    order = Order(client_id=cid, ticker=BTC, side=side, quantity=quantity,
                  position_effect="open" if side == "buy" else "close")  # fmt: skip
    state.execute(
        "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status, portfolio_id,"
        " created_at, updated_at) VALUES (?, ?, ?, ?, 'market', 'pending', ?, ?, ?)",
        [cid, BTC, side, quantity, portfolio, clock().isoformat(), clock().isoformat()],
    )
    broker = svc.open_trader(alice, portfolio)
    broker.place_order(order)
    reconcile_orders(broker, state, portfolio_id=portfolio)


def owned(state, portfolio, clock) -> float:
    return owned_positions(state, portfolio, None, on=clock().date()).get(BTC, 0.0)


def ledger(state, portfolio, clock) -> float:
    at = max(clock(), datetime.now(UTC))  # a fill is stamped by the ledger's own clock
    return ledger_positions_at(state, portfolio, at, None).get(BTC, 0.0)


# ---- fees in the coin ---------------------------------------------------------------------


@pytest.mark.parametrize("coin_fees", [False, True])
def test_the_ledger_agrees_with_the_exchange_to_eight_decimals(state, box, clock, alice, coin_fees):
    fake = exchange(coin_fees=coin_fees, balances={"ZEUR": (10_000.0, 0.0)})
    svc, _, portfolio = connected(state, box, clock, alice, fake)
    trade(state, svc, alice, portfolio, clock, "b1", "buy", 0.0123)
    trade(state, svc, alice, portfolio, clock, "b2", "buy", 0.00456789)
    trade(state, svc, alice, portfolio, clock, "s1", "sell", 0.004)
    held = fake.balances["XXBT"][0]
    assert ledger(state, portfolio, clock) == pytest.approx(held, abs=1e-8)
    rows = state.sql("SELECT quantity, price, fee, fee_units, fee_coin FROM fills ORDER BY id")
    assert len(rows) == 3
    for r in rows:
        filled = r["quantity"] + r["fee_units"]
        # Kraken states a fee in euro to five decimals
        assert r["fee"] == pytest.approx(filled * r["price"] * 0.008, abs=1e-5)
        assert r["fee_coin"] == ("BTC" if coin_fees else None)
    assert {r["status"] for r in state.sql("SELECT status FROM orders")} == {"filled"}


# ---- one currency per connection ------------------------------------------------------------


def test_a_connection_trades_in_the_currency_it_was_made_for(state, box, clock, alice):
    fake = exchange(balances={"ZUSD": (3_000.0, 0.0), "ZEUR": (10.0, 0.0), "XXBT": (0.1, 0.0)})
    svc = service_for(state, box, clock, fake)
    record = svc.connect_with_keys(alice, "kraken", KEYS, coin_currency="USD")
    (account,) = svc.accounts(alice, record.id)
    assert account.currency == "USD"
    portfolio = account.portfolio_id
    found = coin_settings(state, portfolio)
    assert (found.quote_currency, found.fee_route, found.exchange) == ("USD", "kraken", "kraken")
    assert svc.sync(alice, record.id).status == "ok"
    snap = state.sql("SELECT cash, total_value, positions_json FROM portfolio_snapshots")[0]
    assert (snap["cash"], snap["total_value"]) == (3_000.0, 8_500.0)
    assert snap["positions_json"] == '{"BTC-USD.CC": 0.1}'
    broker = svc.open_trader(alice, portfolio)
    with pytest.raises(Exception, match="USD"):
        broker.place_order(Order(client_id="x", ticker=BTC, side="buy", quantity=0.001))
    assert not fake.called("AddOrder")
    with pytest.raises(AccountsError, match="its exchange's currency"):
        save_coin_settings(state, alice, portfolio, quote_currency="EUR", fee_route=None, now=DAY)


def test_only_an_offered_currency_connects(state, box, clock, alice):
    svc = service_for(state, box, clock, exchange())
    with pytest.raises(ConnectionsError, match="one of EUR"):
        svc.connect_with_keys(alice, "kraken", KEYS, coin_currency="USDC")
    assert state.sql("SELECT COUNT(*) FROM broker_connections")[0][0] == 0


# ---- coins from outside -----------------------------------------------------------------------


def test_what_moved_at_the_exchange_becomes_activities(state, box, clock, alice):
    fake = exchange(closes={"2026-03-01": 40_000.0})
    svc, record, _ = connected(state, box, clock, alice, fake)
    at = DAY.timestamp()
    fake.enter("deposit", "ZEUR", 500.0, at=at)
    fake.enter("deposit", "XXBT", 0.2, at=at)
    fake.enter("withdrawal", "XXBT", -0.1, fee=0.0001, at=at)
    fake.enter("staking", "XXBT", 0.001, at=at)
    fake.enter("spend", "ZEUR", -100.0, refid="B1", at=at)
    fake.enter("receive", "XXBT", 0.002, refid="B1", at=at)
    assert svc.sync(alice, record.id).status == "ok"
    rows = state.sql(
        "SELECT kind, ticker, quantity, amount, trade_date FROM broker_activities"
        " ORDER BY provider_activity_id"
    )
    got = [(r["kind"], r["ticker"], r["quantity"], r["amount"]) for r in rows]
    assert got == [
        ("deposit", None, None, 500.0),
        ("deposit", BTC, 0.2, pytest.approx(8_000.0)),
        ("withdrawal", BTC, pytest.approx(-0.1001), pytest.approx(-4_004.0)),
        ("interest", BTC, 0.001, pytest.approx(40.0)),
        ("trade", BTC, 0.002, -100.0),
    ]
    assert {str(r["trade_date"])[:10] for r in rows} == {date(2026, 3, 1).isoformat()}


def test_a_key_without_the_history_still_syncs_and_says_what_is_missing(state, box, clock, alice):
    fake = exchange(permissions=FakeKraken().permissions)
    svc, record, _ = connected(state, box, clock, alice, fake)
    fake.enter("deposit", "ZEUR", 500.0, at=DAY.timestamp())
    assert svc.sync(alice, record.id).status == "ok"
    assert state.sql("SELECT COUNT(*) FROM broker_activities")[0][0] == 0
    assert not fake.called("Ledgers")
    said = exchange_state(state, config(), record.id, "kraken", clock())
    assert said is not None and said.history_permission == "Query ledger entries"
    fake.permissions = LEDGER_KEY
    svc.check_key(alice, record.id)
    svc.sync(alice, record.id)
    assert exchange_state(state, config(), record.id, "kraken", clock()).history_permission is None
    assert state.sql("SELECT COUNT(*) FROM broker_activities")[0][0] == 1


def test_an_outside_coin_is_the_books_only_when_handed_over(state, box, clock, alice, bob):
    fake = exchange()
    svc, record, portfolio = connected(state, box, clock, alice, fake)
    svc.sync(alice, record.id)
    (coin,) = coin_holdings(state, portfolio, clock())
    assert (coin.ticker, coin.quantity, coin.managed, coin.outside) == (BTC, 0.5, 0.0, 0.5)
    assert owned(state, portfolio, clock) == 0.0

    with pytest.raises(NotFound):
        adopt_coin(state, bob, portfolio, BTC, 0.1, clock())
    with pytest.raises(AccountsError, match=r"at most 0\.5"):
        adopt_coin(state, alice, portfolio, BTC, 0.6, clock())
    coin = adopt_coin(state, alice, portfolio, BTC, 0.3, clock())
    assert (coin.managed, coin.adopted) == (pytest.approx(0.3), pytest.approx(0.3))
    assert coin.outside == pytest.approx(0.2)
    clock.now += timedelta(days=1)
    assert owned(state, portfolio, clock) == pytest.approx(0.3)

    with pytest.raises(AccountsError, match=r"at most 0\.3"):
        adopt_coin(state, alice, portfolio, BTC, 0.4, clock(), release=True)
    adopt_coin(state, alice, portfolio, BTC, 0.3, clock(), release=True)
    clock.now += timedelta(days=1)
    assert owned(state, portfolio, clock) == pytest.approx(0.0)
    actions = [r["action"] for r in state.sql("SELECT action FROM audit_log ORDER BY id")]
    assert {"portfolio.coin_adopted", "portfolio.coin_released"} <= set(actions)


def test_a_withdrawal_takes_outside_coins_first_and_makes_no_false_difference(
    state, box, clock, alice
):
    fake = exchange()
    svc, record, portfolio = connected(state, box, clock, alice, fake)
    trade(state, svc, alice, portfolio, clock, "b1", "buy", 0.02)
    svc.sync(alice, record.id)
    assert ledger(state, portfolio, clock) == pytest.approx(0.02)

    clock.now += timedelta(hours=1)
    fake.enter("withdrawal", "XXBT", -0.4, at=clock().timestamp())
    svc.sync(alice, record.id)
    assert state.sql("SELECT COUNT(*) FROM coin_holding_changes")[0][0] == 0

    clock.now += timedelta(hours=1)
    fake.enter("withdrawal", "XXBT", -0.115, at=clock().timestamp())
    svc.sync(alice, record.id)
    held = fake.balances["XXBT"][0]
    assert held == pytest.approx(0.005)
    clock.now += timedelta(days=1)
    assert ledger(state, portfolio, clock) == pytest.approx(held)
    # the same sync again changes nothing
    svc.sync(alice, record.id)
    assert state.sql("SELECT COUNT(*) FROM coin_holding_changes")[0][0] == 1


def test_a_shortfall_no_withdrawal_explains_stays_a_difference(state, box, clock, alice):
    fake = exchange(balances={"ZEUR": (10_000.0, 0.0)})
    svc, record, portfolio = connected(state, box, clock, alice, fake)
    trade(state, svc, alice, portfolio, clock, "b1", "buy", 0.02)
    fake.balances["XXBT"] = (0.01, 0.0)
    svc.sync(alice, record.id)
    assert ledger(state, portfolio, clock) == pytest.approx(0.02)
    assert state.sql("SELECT COUNT(*) FROM coin_holding_changes")[0][0] == 0
