"""Practice, the check-only step and the first real orders at an exchange
with no test account (REQ-LEAD-COIN-18, REQ-EXEC-STAGE-1, -2 and -14),
end to end against a fake Kraken."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import pytest

from stonks.connections.base import ConnectionsError
from stonks.connections.settings import ConnectionsConfig
from stonks.core.clock import FixedClock
from stonks.core.corporate_actions import CorporateActions
from stonks.core.types import Order
from stonks.execution.brokers.base import (
    AccountReader,
    BrokerUnavailableError,
    OrderRejectedError,
    StageRefusedError,
)
from stonks.execution.brokers.practice import PracticeBroker, PracticeVenue, smallest_order
from stonks.production.live.allocation import set_allocation
from stonks.production.live.checks import run_check
from stonks.production.live.context import build_live_context
from stonks.production.live.first_orders import FIRST_ORDERS, first_orders_left
from stonks.production.live.order_checks import latest_order_checks, run_order_checks
from stonks.production.live.practice import provider_route
from stonks.production.live.stages import change_stage, stage_path
from stonks.production.ownership import owned_positions
from tests.fakes.kraken_server import FakeKraken
from tests.integration.connections.test_kraken_service import connected

BTC = "BTC-EUR.CC"
ASK, BID = 50_001.0, 49_999.0


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    monkeypatch.setattr("stonks.connections.service.limiter_for", lambda *_: None)


def climb(state, portfolio, target, clock) -> None:
    from stonks.production.live.stages import get_stage, stage_index

    for stage in stage_path(test_account=False)[1:]:
        if stage_index(get_stage(state, portfolio)) < stage_index(stage) <= stage_index(target):
            change_stage(
                state, portfolio, stage, actor="u", reason="r", test_account=False,
                gate_report={"target": stage, "passed": True, "checks": []},
                clock=FixedClock(clock()),
            )  # fmt: skip


def opened(state, box, clock, alice, stage, *, fake=None, cash=1_000.0):
    fake = fake or FakeKraken()
    svc, record, portfolio = connected(state, box, clock, alice, fake)
    set_allocation(state, portfolio, cash, currency="EUR", actor="u", reason="r")
    climb(state, portfolio, stage, clock)
    return svc, record, portfolio, fake


def order(cid="o1", side="buy", quantity=0.01, **more) -> Order:
    return Order(client_id=cid, ticker=BTC, side=side, quantity=quantity, **more)


def sent(fake) -> list[dict[str, str]]:
    return [fields for name, fields in fake.calls if name == "AddOrder"]


def book(state, portfolio, o: Order) -> None:
    state.execute(
        "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status, portfolio_id,"
        " created_at, updated_at) VALUES (?, ?, ?, ?, ?, 'pending', ?, ?, ?)",
        [o.client_id, o.ticker, o.side, o.quantity, o.order_type, portfolio,
         "2026-03-03T10:00:00+00:00", "2026-03-03T10:00:00+00:00"],
    )  # fmt: skip


# ---- the route -------------------------------------------------------------------------


def test_the_broker_says_which_way_it_is_not_the_person():
    config = ConnectionsConfig()
    kraken = provider_route("kraken", config)
    assert (kraken.test_account, kraken.currency) == (False, "EUR")
    assert kraken.checked_orders == ("market", "limit")
    for provider in ("ibkr", "alpaca", "etoro", "snaptrade", "nobody"):
        assert provider_route(provider, config).test_account


# ---- read only (STAGE-14) ----------------------------------------------------------------


def test_the_read_only_stage_reads_the_exchange_and_sends_nothing(state, box, clock, alice):
    svc, _, portfolio, fake = opened(state, box, clock, alice, "gateway_readonly")
    broker = svc.open_trader(alice, portfolio)
    assert broker.fetch_portfolio().positions == {BTC: 0.5}
    for side in ("buy", "sell"):
        with pytest.raises(StageRefusedError):
            broker.place_order(order(side=side))
    assert sent(fake) == []


# ---- practice ----------------------------------------------------------------------------


def test_practice_fills_from_live_quotes_with_the_exchanges_fee(state, box, clock, alice):
    svc, _, portfolio, fake = opened(state, box, clock, alice, "exchange_practice")
    broker = svc.open_trader(alice, portfolio)
    assert isinstance(broker, PracticeBroker)
    assert isinstance(broker, AccountReader)
    assert broker.real_money is False
    assert (broker.fetch_portfolio().cash, broker.fetch_portfolio().positions) == (1_000.0, {})

    broker.place_order(order(quantity=0.010000009))  # cut to the step of 8 decimals
    done = broker.get_order_state("o1")
    assert done is not None
    assert (done.status, done.quantity, done.avg_fill_price) == ("filled", 0.01, ASK)
    assert done.fee == pytest.approx(0.01 * ASK * 0.008)
    held = broker.fetch_portfolio()
    assert held.positions == {BTC: 0.01}
    assert held.cash == pytest.approx(1_000 - 0.01 * ASK * 1.008)

    broker.place_order(order("o2", "sell"))
    assert broker.get_order_state("o2").avg_fill_price == BID
    assert broker.fetch_portfolio().positions == {}
    assert sent(fake) == []


def test_a_limit_rests_then_fills_as_maker_and_a_day_order_ends(state, box, clock, alice):
    svc, _, portfolio, fake = opened(state, box, clock, alice, "exchange_practice")
    broker = svc.open_trader(alice, portfolio)
    limit = order("rest", order_type="limit", limit_price=49_000.0)
    broker.place_order(limit)
    broker.place_order(limit)  # a repeat is a no-op
    assert broker.get_order_state("rest").status == "pending"
    assert [o.client_id for o in broker.open_orders()] == ["rest"]
    assert broker.fetch_account().available_funds == pytest.approx(1_000 - 490 * 1.004)

    broker._venue = Moved(broker._venue, 48_999.0)
    done = broker.get_order_state("rest")
    assert (done.status, done.avg_fill_price) == ("filled", 49_000.0)
    assert done.fee == pytest.approx(490 * 0.004)

    broker.place_order(order("old", "sell", order_type="limit", limit_price=90_000.0))
    clock.now += timedelta(hours=25)
    again = svc.open_trader(alice, portfolio)  # the next session sees the same book
    assert again.get_order_state("old").status == "cancelled"
    assert again.fetch_portfolio().positions == {BTC: 0.01}

    again.place_order(order("ioc", order_type="limit", limit_price=1_000.0, time_in_force="ioc"))
    assert again.get_order_state("ioc").status == "cancelled"
    again.place_order(order("mine", order_type="limit", limit_price=40_000.0))
    assert again.cancel_order("mine") is True
    assert again.cancel_order("mine") is False
    assert sent(fake) == []


class Moved:
    """The exchange with its quote moved to ``ask``."""

    def __init__(self, venue, ask) -> None:
        self._venue, self._ask = venue, ask

    def __getattr__(self, name):
        return getattr(self._venue, name)

    def quotes(self, tickers):
        return {
            t: replace(q, ask=self._ask, bid=self._ask - 2)
            for t, q in self._venue.quotes(tickers).items()
        }


@pytest.mark.parametrize(
    ("bad", "words"),
    [
        (order(quantity=0.00001), "smallest amount"),
        (order(quantity=0.05), "too little cash"),
        (order(side="sell"), "too little BTC-EUR.CC"),
        (order(side="sell", position_effect="open"), "never sold short"),
        (order(order_type="stop", stop_price=1.0), "market and limit"),
    ],
)
def test_practice_refuses_what_the_exchange_would(state, box, clock, alice, bad, words):
    svc, _, portfolio, _ = opened(state, box, clock, alice, "exchange_practice")
    with pytest.raises(OrderRejectedError, match=words):
        svc.open_trader(alice, portfolio).place_order(bad)
    assert state.sql("SELECT COUNT(*) FROM practice_orders")[0][0] == 0


def test_practice_needs_a_price_and_a_fee(state, box, clock, alice):
    svc, _, portfolio, _ = opened(state, box, clock, alice, "exchange_practice")
    broker = svc.open_trader(alice, portfolio)
    real = broker._venue
    broker._venue = Moved(real, None)
    broker._venue.quotes = lambda _t: {}
    with pytest.raises(BrokerUnavailableError, match="no live price"):
        broker.place_order(order())


def test_practice_starts_with_the_allocation_in_the_exchanges_currency(state, box, clock, alice):
    svc, _, portfolio, _ = opened(state, box, clock, alice, "exchange_practice")
    set_allocation(state, portfolio, 500, currency="USD", actor="u", reason="r")
    with pytest.raises(ConnectionsError, match="allocation in EUR"):
        svc.open_trader(alice, portfolio)


def test_the_real_broker_is_shut_at_the_practice_stage(state, box, clock, alice):
    """A broker opened before the move, and the venue behind practice."""
    svc, _, portfolio, fake = opened(state, box, clock, alice, "live_small")
    before = svc.open_trader(alice, portfolio)
    change_stage(state, portfolio, "exchange_practice", actor="u", reason="r", test_account=False)
    for broker in (before, svc.open_trader(alice, portfolio)._real):
        for side in ("buy", "sell"):
            with pytest.raises(StageRefusedError):
                broker.place_order(order(side=side, quantity=0.0001))
    assert sent(fake) == []


# ---- the ledger ----------------------------------------------------------------------------


def test_a_practice_session_reconciles_and_never_mixes_with_real_coins(state, box, clock, alice):
    svc, record, portfolio, fake = opened(state, box, clock, alice, "exchange_practice")
    broker = svc.open_trader(alice, portfolio)
    book(state, portfolio, order())
    broker.place_order(order())
    first = run_check(state, broker, portfolio, "eod", clock=clock_of(clock))
    assert first.report.items == ()
    assert first.status == "clean"
    assert owned_positions(state, portfolio, CorporateActions(), on=clock().date()) == {BTC: pytest.approx(0.01)}
    (fill,) = state.sql("SELECT fee, fee_currency FROM fills")
    assert fill["fee"] == pytest.approx(0.01 * ASK * 0.008)
    # the exchange's own balances are not this book's while it practises
    svc.sync(alice, record.id)
    assert state.sql("SELECT COUNT(*) FROM portfolio_snapshots WHERE source = 'sync'")[0][0] == 0

    climb(state, portfolio, "live_small", clock)
    assert owned_positions(state, portfolio, CorporateActions(), on=clock().date()) == {}  # those coins were never bought
    clock.now += timedelta(days=1)
    real = svc.open_trader(alice, portfolio)
    moved = run_check(state, real, portfolio, "eod", clock=clock_of(clock))
    assert [i for i in moved.report.items if i.material] == []
    assert moved.report.summary["cash"]["compared"] is False
    assert svc.sync(alice, record.id).status == "ok"
    assert state.sql("SELECT COUNT(*) FROM portfolio_snapshots WHERE source = 'sync'")[0][0] == 1

    change_stage(state, portfolio, "exchange_practice", actor="u", reason="r", test_account=False)
    assert owned_positions(state, portfolio, CorporateActions(), on=clock().date()) == {}  # a new stay starts with an empty book
    assert svc.open_trader(alice, portfolio).fetch_portfolio().cash == 1_000.0


def clock_of(clock):
    from stonks.core.clock import FixedClock
from stonks.core.corporate_actions import CorporateActions

    return FixedClock(clock())


# ---- the check-only mode -------------------------------------------------------------------


def test_each_order_type_is_checked_and_nothing_is_placed(state, box, clock, alice):
    svc, _, portfolio, fake = opened(state, box, clock, alice, "exchange_practice")
    broker = svc.open_trader(alice, portfolio)
    done = run_order_checks(
        state, portfolio, broker.venue, BTC, ("market", "limit"), by="u", clock=clock_of(clock)
    )
    assert [(c.order_type, c.passed) for c in done] == [("market", True), ("limit", True)]
    assert [f["validate"] for f in sent(fake)] == ["true", "true"]
    assert fake.orders == {}
    assert set(latest_order_checks(state, portfolio)) == {"market", "limit"}


def test_a_refused_check_is_kept_and_an_outage_is_not(state, box, clock, alice):
    svc, _, portfolio, fake = opened(state, box, clock, alice, "exchange_practice")
    venue = svc.open_trader(alice, portfolio).venue
    fake.script["AddOrder"].append("EOrder:Insufficient funds")
    run_order_checks(state, portfolio, venue, BTC, ("market",), by="u", clock=clock_of(clock))
    kept = latest_order_checks(state, portfolio)["market"]
    assert not kept.passed
    fake.down = True
    with pytest.raises(BrokerUnavailableError):
        run_order_checks(state, portfolio, venue, BTC, ("limit",), by="u", clock=clock_of(clock))
    assert "limit" not in latest_order_checks(state, portfolio)


def test_a_check_can_never_leave_as_an_order_nor_an_order_as_a_check(
    state, box, clock, alice, monkeypatch
):
    """The door before the signature looks at the field itself."""
    svc, _, portfolio, fake = opened(state, box, clock, alice, "live_small")
    broker = svc.open_trader(alice, portfolio)
    client = broker._client
    monkeypatch.setattr(type(client.profile), "check_only", {})
    with pytest.raises(Exception, match=r"no check-only mode"):
        broker.check_order(order())
    monkeypatch.undo()
    monkeypatch.setattr("stonks.connections.service.limiter_for", lambda *_: None)
    with pytest.raises(Exception, match="did not match"):
        client.write("order", "create_order", "BTC/EUR", "market", "buy", 0.001, None,
                     params={"clientOrderId": "x", "validate": "true"})  # fmt: skip
    client._checking = True
    with pytest.raises(Exception, match="did not match"):
        client.write("order", "create_order", "BTC/EUR", "market", "buy", 0.001, None,
                     params={"clientOrderId": "x"})  # fmt: skip
    assert sent(fake) == []


# ---- the first ten real orders ---------------------------------------------------------------


def test_the_first_ten_real_orders_stay_at_the_smallest_size(state, box, clock, alice):
    svc, _, portfolio, fake = opened(state, box, clock, alice, "live_small")
    broker = svc.open_trader(alice, portfolio)
    assert first_orders_left(state, portfolio) == FIRST_ORDERS
    with pytest.raises(OrderRejectedError, match=r"at most 0\.0001"):
        broker.place_order(order())
    context = build_live_context(state, portfolio, clock().date(), broker=broker, tickers=[BTC])
    assert context.first_order_sizes == {BTC: 0.0001}
    for n in range(FIRST_ORDERS):
        small = order(f"s{n}", quantity=0.0001)
        broker.place_order(small)
        book(state, portfolio, small)
        state.execute("UPDATE orders SET status = 'filled', created_at = ? WHERE client_id = ?",
                      [clock().isoformat(), small.client_id])  # fmt: skip
    assert first_orders_left(state, portfolio) == 0
    broker.place_order(order("big"))
    assert float(sent(fake)[-1]["volume"]) == 0.01
    context = build_live_context(state, portfolio, clock().date(), broker=broker, tickers=[BTC])
    assert context.first_order_sizes is None


def test_a_sell_is_never_held_and_practice_orders_do_not_count(state, box, clock, alice):
    svc, _, portfolio, fake = opened(state, box, clock, alice, "exchange_practice")
    practice = svc.open_trader(alice, portfolio)
    book(state, portfolio, order("p1"))
    practice.place_order(order("p1"))
    run_check(state, practice, portfolio, "eod", clock=clock_of(clock))
    climb(state, portfolio, "live_small", clock)
    assert first_orders_left(state, portfolio) == FIRST_ORDERS
    broker = svc.open_trader(alice, portfolio)
    broker.place_order(order("s", "sell", quantity=0.4))
    assert float(sent(fake)[-1]["volume"]) == 0.4


def test_a_size_that_cannot_be_read_opens_nothing(state, box, clock, alice, monkeypatch):
    svc, _, portfolio, fake = opened(state, box, clock, alice, "live_small")
    broker = svc.open_trader(alice, portfolio)
    monkeypatch.setattr(type(broker), "quotes", lambda *_: {})
    with pytest.raises(OrderRejectedError, match="could not be read"):
        broker.place_order(order(quantity=0.0001))
    assert sent(fake) == []


def test_the_smallest_order_clears_the_amount_the_value_and_the_step(state, box, clock, alice):
    svc, _, portfolio, _ = opened(state, box, clock, alice, "exchange_practice")
    venue = svc.open_trader(alice, portfolio).venue
    assert isinstance(venue, PracticeVenue)
    terms = venue.market_terms(BTC)
    assert (terms.min_quantity, terms.min_cost) == (0.0001, 0.5)
    assert (terms.maker_fee, terms.taker_fee) == (0.004, 0.008)
    assert smallest_order(terms, 50_000.0) == 0.0001
    cheap = smallest_order(terms, 100.0)
    assert cheap * 100.0 >= 0.5
    assert smallest_order(replace(terms, quantity_step=0.01), 100.0) == 0.01
