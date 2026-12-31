"""The broker every crypto exchange shares (REQ-LEAD-COIN-5), against a fake
Kraken: spot orders, one order per client id, lost answers, and the stops."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from stonks.core.clock import FakeClock
from stonks.core.types import Order
from stonks.execution.brokers.base import (
    BrokerUnavailableError,
    OrderOutcomeUnknownError,
    OrderRejectedError,
    broker_capabilities,
    stop_support_of,
)
from stonks.execution.brokers.crypto.account import CryptoAccount
from stonks.execution.brokers.crypto.broker import CryptoBroker
from stonks.execution.brokers.crypto.library import LibraryClient
from stonks.execution.brokers.crypto.profiles.kraken import KrakenProfile
from stonks.production.live.stop_support import provider_stop_support
from tests.fakes.kraken_server import API_KEY, PRIVATE_KEY, FakeKraken

NOW = datetime(2026, 12, 26, 0, 10, tzinfo=UTC)  # a Saturday


def broker_for(fake: FakeKraken, quote: str = "EUR") -> CryptoBroker:
    client = LibraryClient(
        KrakenProfile(), {"api_key": API_KEY, "private_key": PRIVATE_KEY}, transport=fake
    )
    return CryptoBroker(CryptoAccount(client, quote), account_id="kraken-1", clock=FakeClock(NOW))


def order(cid: str = "c1", side: str = "buy", qty: float = 0.01, **kw) -> Order:
    kw.setdefault("ticker", "BTC-EUR.CC")
    return Order(client_id=cid, side=side, quantity=qty, **kw)  # type: ignore[arg-type]


def test_the_account_is_cash_and_coins_in_the_quote_currency():
    broker = broker_for(FakeKraken(balances={"ZEUR": (10_000.0, 1_000.0), "XXBT": (0.5, 0.0),
                                             "ZUSD": (70.0, 0.0)}))  # fmt: skip
    book = broker.fetch_portfolio()
    assert book.cash == pytest.approx(10_000.0)
    assert book.positions == {"BTC-EUR.CC": pytest.approx(0.5)}  # USD cash is not a coin
    account = broker.fetch_account()
    assert account.currency == "EUR"
    assert account.equity == pytest.approx(35_000.0)
    assert account.buying_power == pytest.approx(9_000.0)
    assert account.account_type == "cash"


def test_what_the_broker_can_do():
    broker = broker_for(FakeKraken())
    assert broker.real_money
    assert broker_capabilities(broker) == {
        "order_state", "cancel", "account", "quotes", "open_orders",
    }  # fmt: skip


def test_no_stop_waits_at_the_exchange_yet_and_the_connection_says_so():
    """REQ-EXEC-DOWN-10: real money never takes silence for a yes."""
    said = provider_stop_support("kraken")
    assert said == stop_support_of(broker_for(FakeKraken()))
    assert not said.holds
    assert said.sentence == (
        "Stonks cannot place a protective stop at Kraken: it sends only market and limit"
        " orders there for now"
    )


def test_a_market_order_goes_out_once_and_its_fill_is_found():
    fake = FakeKraken()
    broker = broker_for(fake)
    broker.place_order(order())
    broker.place_order(order())
    (sent,) = fake.called("AddOrder")
    assert (sent["pair"], sent["type"], sent["ordertype"]) == ("XXBTZEUR", "buy", "market")
    assert float(sent["volume"]) == pytest.approx(0.01)
    state = broker.get_order_state("c1")
    assert state is not None
    assert (state.status, state.state, state.side) == ("filled", "filled", "buy")
    assert state.ticker == "BTC-EUR.CC"
    assert state.filled_quantity == pytest.approx(0.01)
    assert state.avg_fill_price == pytest.approx(50_000.0)


def test_a_fresh_process_finds_the_order_and_does_not_send_it_again():
    fake = FakeKraken()
    broker_for(fake).place_order(order())
    again = broker_for(fake)
    again.place_order(order())
    assert len(fake.called("AddOrder")) == 1
    assert again.get_order_state("never-sent") is None


def test_a_limit_order_for_the_day_ends_a_day_later():
    fake = FakeKraken(fill_mode="rest")
    broker = broker_for(fake)
    broker.place_order(order(order_type="limit", limit_price=49_000.0, time_in_force="day"))
    (sent,) = fake.called("AddOrder")
    assert sent["timeinforce"] == "GTD"
    assert int(sent["expiretm"]) == int(NOW.timestamp()) + 24 * 3600
    assert float(sent["price"]) == pytest.approx(49_000.0)
    broker.place_order(order("c2", order_type="limit", limit_price=48_000.0, time_in_force="gtc"))
    assert "expiretm" not in fake.called("AddOrder")[1]


def test_a_lost_answer_is_unknown_and_is_found_later():
    fake = FakeKraken(lose_answers=True)
    broker = broker_for(fake)
    with pytest.raises(OrderOutcomeUnknownError) as caught:
        broker.place_order(order())
    assert caught.value.client_id == "c1"
    fake.lose_answers = False
    state = broker_for(fake).get_order_state("c1")
    assert state is not None
    assert state.state == "filled"


def test_a_refused_order_is_rejected_with_the_exchange_code():
    broker = broker_for(FakeKraken())
    with pytest.raises(OrderRejectedError, match="Insufficient funds"):
        broker.place_order(order(side="sell", qty=3.0))


def test_an_exchange_that_does_not_answer_is_unavailable():
    fake = FakeKraken()
    broker = broker_for(fake)
    broker.fetch_portfolio()
    fake.down = True
    with pytest.raises(BrokerUnavailableError):
        broker.place_order(order())
    assert not fake.called("AddOrder")


@pytest.mark.parametrize(
    ("bad", "why"),
    [
        (order(ticker="BTC-USD.CC"), "priced in USD"),
        (order(ticker="AAPL.US"), "not a coin"),
        (order(ticker="DOGE-EUR.CC"), "no market"),
        (order(order_type="stop", stop_price=1.0), "market and limit"),
        (order(side="sell", position_effect="open"), "never sold short"),
        (order(position_effect="close"), "no short coin position"),
        (order(time_in_force="opg"), "opening auction"),
    ],
)
def test_what_is_refused_before_sending(bad, why):
    fake = FakeKraken()
    with pytest.raises(OrderRejectedError, match=why):
        broker_for(fake).place_order(bad)
    assert not fake.called("AddOrder")


def test_a_working_order_is_listed_and_cancelled():
    fake = FakeKraken(fill_mode="rest")
    broker = broker_for(fake)
    broker.place_order(order(order_type="limit", limit_price=49_000.0))
    (working,) = broker.open_orders()
    assert (working.client_id, working.ticker, working.state) == ("c1", "BTC-EUR.CC", "accepted")
    fake.fill(next(iter(fake.orders)), 0.004, 49_000.0)
    state = broker.get_order_state("c1")
    assert state is not None
    assert state.state == "partially_filled"
    assert broker.cancel_order("c1") is True
    assert broker.cancel_order("c1") is False
    assert broker.cancel_order("unknown") is False
    state = broker.get_order_state("c1")
    assert state is not None
    assert (state.state, state.filled_quantity) == ("cancelled", pytest.approx(0.004))


def test_an_order_placed_by_hand_has_no_client_id():
    fake = FakeKraken(fill_mode="rest")
    broker = broker_for(fake)
    broker.place_order(order(order_type="limit", limit_price=49_000.0))
    next(iter(fake.orders.values()))["cl_ord_id"] = "typed-by-hand"
    (working,) = broker.open_orders()
    assert working.client_id is None


def test_stopping_buys_leaves_sells_and_cancels_open():
    fake = FakeKraken()
    broker = broker_for(fake)
    broker.refuse_opens("not in the register")
    with pytest.raises(OrderRejectedError, match="not in the register"):
        broker.place_order(order())
    broker.place_order(order("s1", side="sell", qty=0.1))
    assert [o["type"] for o in fake.called("AddOrder")] == ["sell"]


def test_stopping_every_order_leaves_reads_and_cancels_open():
    fake = FakeKraken(fill_mode="rest")
    broker = broker_for(fake)
    broker.place_order(order(order_type="limit", limit_price=49_000.0))
    broker.refuse_orders("the key can withdraw")
    for side in ("buy", "sell"):
        with pytest.raises(OrderRejectedError, match="can withdraw"):
            broker.place_order(order(f"x-{side}", side=side, qty=0.01))
    assert len(fake.called("AddOrder")) == 1
    assert broker.fetch_portfolio().cash > 0
    assert broker.cancel_order("c1") is True


def test_quotes_are_live_and_only_in_the_quote_currency():
    quotes = broker_for(FakeKraken()).quotes(["BTC-EUR.CC", "BTC-USD.CC", "AAPL.US"])
    assert set(quotes) == {"BTC-EUR.CC"}
    quote = quotes["BTC-EUR.CC"]
    assert (quote.bid, quote.ask, quote.last) == (49_999.0, 50_001.0, 50_000.0)
    assert not quote.delayed
