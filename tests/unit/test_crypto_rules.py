"""The exchange's own rules: a paused market, its steps and smallest orders,
and a fee it takes in the coin (REQ-LEAD-COIN-10 to -12)."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import pytest

from stonks.core.clock import FakeClock
from stonks.core.types import Order
from stonks.execution.brokers.base import MarketPausedError, MarketState, OrderRejectedError
from stonks.execution.brokers.crypto.library import reset_markets
from stonks.execution.refusals import SENTENCES, rejection_words
from stonks.portfolio.lots import LotRule, LotSettings, book_lot_rule
from tests.fakes.kraken_server import LEDGER_KEY, FakeKraken
from tests.unit.test_crypto_broker import NOW, broker_for, order

BTC, ETH = "BTC-EUR.CC", "ETH-EUR.CC"


@pytest.fixture(autouse=True)
def _own_markets():
    reset_markets()


# ---- REQ-LEAD-COIN-10 ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("system", "pair", "status"),
    [
        ("online", "online", "open"),
        ("maintenance", "online", "maintenance"),
        ("cancel_only", "online", "cancel_only"),
        ("a new word", "online", "unread"),
        ("online", "cancel_only", "cancel_only"),
        ("online", "post_only", "post_only"),
        ("online", "limit_only", "limit_only"),
        ("online", "reduce_only", "sell_only"),
        ("online", "a new word", "unread"),
    ],
)
def test_the_state_of_the_exchange_and_the_market(system, pair, status):
    broker = broker_for(FakeKraken(system=system, pair_status={"XXBTZEUR": pair}))
    found = broker.market_states([BTC, ETH])
    assert found[BTC].status == status
    assert found[ETH].status == ("open" if system == "online" else found[BTC].status)


def test_an_exchange_that_does_not_answer_is_not_open():
    fake = FakeKraken()
    broker = broker_for(fake)
    broker.market_terms(BTC)
    fake.down = True
    assert broker.market_states([BTC])[BTC].status == "unread"


def test_no_order_goes_to_a_paused_market():
    fake = FakeKraken(pair_status={"XXBTZEUR": "cancel_only"})
    broker = broker_for(fake)
    for side in ("buy", "sell"):
        with pytest.raises(MarketPausedError) as refused:
            broker.place_order(order(cid=side, side=side))
        assert rejection_words(refused.value) == SENTENCES["market_paused"]
    assert not fake.called("AddOrder")
    broker.place_order(order(cid="eth", ticker=ETH, qty=0.1))
    assert len(fake.called("AddOrder")) == 1


def test_a_market_that_closes_as_the_order_arrives_is_a_pause_not_a_lost_answer():
    fake = FakeKraken()
    broker = broker_for(fake)
    broker.market_states([BTC])
    fake.pair_status["XXBTZEUR"] = "cancel_only"
    with pytest.raises(MarketPausedError):
        broker.place_order(order())
    assert len(fake.called("AddOrder")) == 1
    with pytest.raises(MarketPausedError):  # read again at once, not after 30 seconds
        broker.place_order(order())
    assert len(fake.called("AddOrder")) == 1


def test_the_state_is_read_again_after_half_a_minute():
    fake = FakeKraken()
    broker = broker_for(fake)
    clock = FakeClock(NOW)
    broker._clock = clock
    broker.market_states([BTC])
    broker.market_states([BTC])
    assert len(fake.called("SystemStatus")) == 1
    clock.advance(timedelta(seconds=31))
    fake.system = "maintenance"
    assert broker.market_states([BTC])[BTC].status == "maintenance"


def test_what_each_state_refuses():
    def refuses(status, side="buy", kind="market"):
        return MarketState(BTC, status).refuses(side, kind)

    assert refuses("open") is None
    assert refuses("limit_only") == "market_limit_only"
    assert refuses("limit_only", kind="limit") is None
    assert refuses("sell_only") == "market_sells_only"
    assert refuses("sell_only", side="sell") is None
    assert refuses("maintenance", side="sell") == "market_maintenance"
    assert refuses("post_only", kind="limit") == "market_paused"
    assert refuses("unread", side="sell") == "market_unread"


# ---- REQ-LEAD-COIN-11 ------------------------------------------------------------------


def sent(fake: FakeKraken) -> dict[str, str]:
    return fake.called("AddOrder")[-1]


def test_size_and_price_go_out_on_the_exchanges_steps():
    fake = FakeKraken()
    broker = broker_for(fake)
    broker.place_order(order(qty=0.0123456789, order_type="limit", limit_price=49_999.99))
    assert sent(fake)["volume"] == "0.01234567"  # down, never up
    assert float(sent(fake)["price"]) == 49_999.9  # a buy never pays more
    broker.place_order(
        order(cid="s", side="sell", qty=0.0199999999, order_type="limit", limit_price=50_000.01)
    )
    assert sent(fake)["volume"] == "0.01999999"
    assert float(sent(fake)["price"]) == 50_000.1  # a sale never takes less


def test_float_noise_does_not_cost_a_step():
    fake = FakeKraken()
    broker_for(fake).place_order(order(side="sell", qty=0.1 + 0.2 - 0.00000000000000004))
    assert float(sent(fake)["volume"]) == 0.3


@pytest.mark.parametrize(
    "small", [order(qty=0.00009), order(qty=0.0001, order_type="limit", limit_price=4_000.0)]
)
def test_an_order_below_the_smallest_is_refused_before_it_is_sent(small: Order):
    fake = FakeKraken()
    broker = broker_for(fake)
    for send in (broker.place_order, broker.check_order):
        with pytest.raises(OrderRejectedError) as refused:
            send(small)
        assert rejection_words(refused.value) == SENTENCES["too_small"]
    assert not fake.called("AddOrder")


def test_the_book_sizes_coins_with_the_exchanges_numbers():
    rule = book_lot_rule(LotSettings().rule("whole_shares"), broker_for(FakeKraken()))
    assert isinstance(rule, LotRule)
    orders = [
        order(cid="a", qty=0.0123456789),
        order(cid="b", ticker=ETH, qty=0.00005),
        order(cid="c", side="sell", qty=0.5000000049),
    ]
    prices = {BTC: 50_000.0, ETH: 2_000.0}
    result = rule.size(orders, {BTC: 0.5000000049}, prices, {BTC: "crypto", ETH: "crypto"})
    assert {o.client_id: o.quantity for o in result.orders} == {"a": 0.01234567, "c": 0.5}
    (dropped,) = result.skipped
    assert (dropped.ticker, dropped.reason) == (ETH, "below_min_quantity")
    assert result.summary()["lot_below_min_quantity"] == [ETH]


def test_a_value_below_the_smallest_order_is_dropped_with_its_reason():
    rule = book_lot_rule(LotSettings().rule("whole_shares"), broker_for(FakeKraken()))
    result = rule.size([order(qty=0.0001)], {}, {BTC: 4_000.0}, {BTC: "crypto"})
    assert [c.reason for c in result.skipped] == ["below_min_value"]


# ---- REQ-LEAD-COIN-12 ------------------------------------------------------------------


def test_the_fee_is_asked_for_in_money_and_booked():
    fake = FakeKraken()
    broker = broker_for(fake)
    broker.place_order(order())
    assert sent(fake)["oflags"] == "fciq"
    state = broker.get_order_state("c1")
    assert state is not None
    assert (state.fee, state.fee_units, state.fee_coin) == (pytest.approx(4.0), 0.0, None)


def test_a_fee_taken_in_the_coin_is_read_from_the_account_history():
    fake = FakeKraken(coin_fees=True, permissions=LEDGER_KEY)
    broker = broker_for(fake)
    broker.place_order(order())
    state = broker.get_order_state("c1")
    assert state is not None
    assert state.filled_quantity == pytest.approx(0.01)
    assert (state.fee_coin, state.fee_units) == ("BTC", pytest.approx(0.00008))
    assert state.fee == pytest.approx(4.0)


def test_a_key_without_the_history_values_the_coin_fee_at_the_fill_price():
    fake = FakeKraken(coin_fees=True)
    broker = broker_for(fake)
    broker.place_order(order())
    state = broker.get_order_state("c1")
    assert state is not None
    assert (state.fee, state.fee_units) == (pytest.approx(4.0), pytest.approx(0.00008))


def test_limit_price_rounding_keeps_the_original_order():
    first = order(qty=0.0123456789)
    broker_for(FakeKraken()).place_order(first)
    assert first == replace(first)
    assert first.quantity == 0.0123456789
