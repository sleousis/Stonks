"""The eToro ``Broker``: market opens in units, sells as closes of the
oldest positions, refusals, order states by client id, cancels and the
account reads (hermetic: a fake eToro)."""

from __future__ import annotations

import httpx2
import pytest

from stonks.core.types import Order
from stonks.execution.brokers.base import (
    AccountReader,
    BrokerUnavailableError,
    MarketOrdersOnly,
    OpenOrderSource,
    OrderCanceller,
    OrderOutcomeUnknownError,
    OrderRejectedError,
    OrderStateSource,
)
from stonks.execution.brokers.etoro.account import EtoroAccount
from stonks.execution.brokers.etoro.broker import EtoroBroker, request_id
from stonks.execution.brokers.etoro.client import EtoroClient
from stonks.execution.brokers.etoro.instruments import InstrumentCatalog
from stonks.execution.brokers.etoro.rules import MAX_AGE_SECONDS, RuleBook
from stonks.execution.brokers.etoro.settings import EtoroConfig
from stonks.execution.refusals import SENTENCES, refusal_sentence
from tests.fakes.etoro_server import API_KEY, USER_KEY, FakeEtoro, FakeInstrument


def broker(fake: FakeEtoro, **config) -> EtoroBroker:
    client = EtoroClient(EtoroConfig(**config), api_key=API_KEY, user_key=USER_KEY,
                         transport=fake.transport(), sleep=lambda s: None)  # fmt: skip
    return EtoroBroker(
        EtoroAccount(client, fake.env), InstrumentCatalog(), account_id=f"{fake.env}-{fake.cid}"
    )


def buy(ticker: str = "AAPL.US", qty: float = 2.0, cid: str = "c-buy", **kw) -> Order:
    return Order(client_id=cid, ticker=ticker, side="buy", quantity=qty, **kw)


def sell(ticker: str = "AAPL.US", qty: float = 2.0, cid: str = "c-sell", **kw) -> Order:
    return Order(client_id=cid, ticker=ticker, side="sell", quantity=qty, **kw)


def test_capabilities_and_real_money_flag():
    demo = broker(FakeEtoro(env="demo"))
    real = broker(FakeEtoro(env="real"))
    for proto in (OrderStateSource, OrderCanceller, AccountReader, OpenOrderSource):
        assert isinstance(demo, proto)
    # REQ-PORT-PRE-4: the price band keeps its orders market
    assert isinstance(demo, MarketOrdersOnly) and demo.market_orders_only is True
    assert demo.real_money is False
    assert real.real_money is True


def test_fetch_portfolio_adds_up_plain_positions_by_ticker():
    fake = FakeEtoro()
    fake.add_position(1001, 3, 150.0)
    fake.add_position(1001, 2, 160.0)
    fake.add_position(1, 1000, 1.1, settlement=0)  # EURUSD CFD: not covered
    p = broker(fake).fetch_portfolio()
    assert p.positions == {"AAPL.US": 5.0}
    assert p.cash == pytest.approx(10_000.0)


def test_a_buy_opens_a_real_unleveraged_position_in_units_and_fills():
    fake = FakeEtoro()
    b = broker(fake)
    assert b.place_order(buy(qty=2.5)) is None
    (order,) = fake.orders.values()
    assert order["referenceId"] == request_id("c-buy")
    assert order["settlementType"] == "real" and order["requestedUnits"] == 2.5
    state = b.get_order_state("c-buy")
    assert state is not None
    assert (state.state, state.status, state.filled_quantity) == ("filled", "filled", 2.5)
    assert state.avg_fill_price == pytest.approx(200.0)
    assert state.broker_order_id == str(order["orderId"])
    assert b.fetch_portfolio().positions == {"AAPL.US": 2.5}


def test_a_repeated_submit_sends_nothing_new():
    fake = FakeEtoro()
    b = broker(fake)
    b.place_order(buy())
    b.place_order(buy())
    assert len(fake.orders) == 1
    # a fresh process finds the order by its client id and does not resend
    other = broker(fake)
    other.place_order(buy())
    assert len(fake.orders) == 1


def test_a_fresh_process_reads_the_order_by_client_id():
    fake = FakeEtoro(fill_mode="wait")
    broker(fake).place_order(buy())
    later = broker(fake)
    state = later.get_order_state("c-buy")
    assert state is not None and state.state == "accepted" and state.status == "pending"
    assert later.get_order_state("never-sent") is None


def test_partial_and_rejected_opens():
    fake = FakeEtoro(fill_mode="partial")
    b = broker(fake)
    b.place_order(buy(qty=4))
    state = b.get_order_state("c-buy")
    assert state is not None
    assert (state.state, state.filled_quantity, state.quantity) == ("cancelled", 2.0, 4.0)

    fake.fill_mode = "reject"
    b.place_order(buy(cid="c-2"))
    state = b.get_order_state("c-2")
    assert state is not None and state.state == "rejected" and state.filled_quantity == 0
    assert refusal_sentence(state.reason, state.refusal) == SENTENCES["not_enough_money"]


def test_a_rejected_close_brings_etoros_words():
    """REQ-LEAD-BRK-9."""
    fake = FakeEtoro(fill_mode="reject")
    fake.add_position(1001, 2, 150.0)
    b = broker(fake)
    b.place_order(sell())
    state = b.get_order_state("c-sell")
    assert state is not None and state.state == "rejected"
    assert refusal_sentence(state.reason, state.refusal) == SENTENCES["closed"]


def test_cancel_a_waiting_open():
    fake = FakeEtoro(fill_mode="wait")
    b = broker(fake)
    b.place_order(buy())
    assert b.cancel_order("c-buy") is True
    state = b.get_order_state("c-buy")
    assert state is not None and state.state == "cancelled"
    assert b.cancel_order("c-buy") is False  # nothing left to cancel
    assert b.cancel_order("unknown") is False


@pytest.mark.parametrize(
    ("order", "words"),
    [
        (buy(order_type="limit", limit_price=190.0), "market orders only"),
        (buy(ticker="CFDX.US"), "only as a CFD"),
        (buy(ticker="WHOLE.US", qty=1.5), "whole units"),
        (buy(ticker="EURUSD.FOREX"), "cannot be traded"),
        (buy(ticker="ZZZZ.US"), "lists no instrument"),
        (sell(position_effect="open"), "short"),
        (buy(position_effect="close"), "short"),
        (buy(outside_rth=True), "outside regular hours"),
    ],
)
def test_refusals_send_nothing(order, words):
    fake = FakeEtoro()
    fake.add_position(1001, 5, 150.0)
    with pytest.raises(OrderRejectedError) as info:
        broker(fake).place_order(order)
    assert words in str(info.value)
    assert not fake.orders and not fake.close_orders


def test_amount_only_instruments_are_bought_by_usd_amount_at_the_ask():
    fake = FakeEtoro()
    b = broker(fake)
    b.place_order(buy(ticker="AMTO.US", qty=3))
    (order,) = fake.orders.values()
    assert order["requestType"] == "byAmount"
    assert order["requestedAmount"] == pytest.approx(150.0)  # 3 * ask 50


def test_a_sell_closes_the_oldest_positions_first_the_last_in_part():
    fake = FakeEtoro()
    old = fake.add_position(1001, 2, 150.0, opened="2026-01-02T15:00:00Z")
    new = fake.add_position(1001, 5, 170.0, opened="2026-02-02T15:00:00Z")
    copied = fake.add_position(1001, 9, 140.0, opened="2025-01-02T15:00:00Z")
    fake.positions[-1]["mirrorID"] = 77  # a copied trader's position is never touched
    b = broker(fake)
    b.place_order(sell(qty=3))
    closes = sorted(fake.close_orders.values(), key=lambda o: o["orderID"])
    assert [(c["positionID"], c["units"]) for c in closes] == [(old, 2), (new, 1)]
    state = b.get_order_state("c-sell")
    assert state is not None
    assert (state.state, state.filled_quantity) == ("filled", 3.0)
    assert state.broker_order_id == "close:" + ",".join(str(c["orderID"]) for c in closes)
    assert state.avg_fill_price == pytest.approx(199.5)
    left = {p["positionID"]: p["units"] for p in fake.positions}
    assert left == {new: 4, copied: 9}


def test_selling_more_than_held_is_refused():
    fake = FakeEtoro()
    fake.add_position(1001, 2, 150.0)
    fake.add_position(1001, 5, 150.0, leverage=2)  # leveraged: not ours to close
    with pytest.raises(OrderRejectedError, match="holds 2"):
        broker(fake).place_order(sell(qty=3))
    assert not fake.close_orders


def test_close_states_come_back_from_the_ledger_in_a_fresh_process():
    fake = FakeEtoro(fill_mode="wait")
    fake.add_position(1001, 4, 150.0)
    b = broker(fake)
    b.place_order(sell(qty=4))
    state = b.get_order_state("c-sell")
    assert state is not None and state.state == "accepted"

    class Ledger:
        def sql(self, query, params=()):
            return [{"ticker": "AAPL.US", "side": "sell", "quantity": 4.0,
                     "broker_order_id": state.broker_order_id, "client_id": "c-sell"}]  # fmt: skip

    (order_id,) = fake.close_orders
    fake.release(order_id)
    later = EtoroBroker(b._account, InstrumentCatalog(), account_id="x", state=Ledger())
    again = later.get_order_state("c-sell")
    assert again is not None and again.state == "filled" and again.filled_quantity == 4


def test_cancel_a_waiting_close():
    fake = FakeEtoro(fill_mode="wait")
    fake.add_position(1001, 4, 150.0)
    b = broker(fake)
    b.place_order(sell(qty=4))
    assert b.cancel_order("c-sell") is True
    state = b.get_order_state("c-sell")
    assert state is not None and state.state == "cancelled"


def test_a_rejected_close_is_rejected():
    fake = FakeEtoro(fill_mode="reject")
    fake.add_position(1001, 4, 150.0)
    b = broker(fake)
    b.place_order(sell(qty=4))
    state = b.get_order_state("c-sell")
    assert state is not None and state.state == "rejected"


def test_an_open_with_no_answer_is_outcome_unknown_and_found_later():
    fake = FakeEtoro()
    fake.queue("/api/v2/trading/execution/demo/orders", 504)
    b = broker(fake)
    with pytest.raises(OrderOutcomeUnknownError):
        b.place_order(buy())
    assert b.get_order_state("c-buy") is None  # never reached the fake


def test_an_outage_is_a_broker_outage():
    fake = FakeEtoro()
    for _ in range(4):
        fake.queue("/api/v1/trading/info/demo/pnl", 503)
    with pytest.raises(BrokerUnavailableError):
        broker(fake).fetch_portfolio()


def test_rate_limits_back_off_then_go_through():
    fake = FakeEtoro()
    fake.queue("/api/v2/trading/execution/demo/orders", 429, {"Retry-After": "1"})
    b = broker(fake)
    b.place_order(buy())
    assert len(fake.orders) == 1


def test_account_reads():
    fake = FakeEtoro(credit=5_000.0)
    fake.add_position(1001, 10, 150.0)
    fake.positions[-1]["unrealizedPnL"]["pnL"] = 250.0
    account = broker(fake).fetch_account()
    assert account.cash == pytest.approx(5_000.0)
    assert account.equity == pytest.approx(5_000.0 + 1_500.0 + 250.0)
    assert account.currency == "USD" and account.account_type == "cash"


def test_open_orders_name_our_client_ids():
    fake = FakeEtoro(fill_mode="wait")
    fake.add_position(1002, 3, 300.0)
    b = broker(fake)
    b.place_order(buy())
    b.place_order(sell(ticker="MSFT.US", qty=3))
    fake.orders[fake._next_id + 100] = {  # a hand-placed open order
        "orderId": fake._next_id + 100, "referenceId": "x", "instrumentId": 1002,
        "symbol": "MSFT", "settlementType": "real", "requestedUnits": 1.0,
        "requestedAmount": None, "status": 11, "errorCode": 0, "errorMessage": "",
        "executions": [], "requestTime": "", "requestType": "byUnits",
    }  # fmt: skip
    working = {(o.ticker, o.side, o.client_id) for o in b.open_orders()}
    assert working == {
        ("AAPL.US", "buy", "c-buy"),
        ("MSFT.US", "sell", "c-sell"),
        ("MSFT.US", "buy", None),
    }


def test_lot_specs_follow_etoros_trading_rules():
    """REQ-LEAD-BUY-7: fractions where eToro takes them, whole units where it
    does not, its minimum position as the smallest order, nothing for an
    instrument it does not list (sizing then uses whole shares)."""
    fake = FakeEtoro()
    specs = broker(fake).lot_specs(["AAPL.US", "WHOLE.US", "ZZZZ.US"])
    assert specs["AAPL.US"].fractional is True
    assert specs["WHOLE.US"].fractional is False and specs["WHOLE.US"].step == 1.0
    assert "ZZZZ.US" not in specs


def _many(fake: FakeEtoro, count: int) -> list[str]:
    for i in range(count):
        fake.instruments[2000 + i] = FakeInstrument(2000 + i, f"T{i}")
    return [f"T{i}.US" for i in range(count)]


ELIGIBILITY = "/api/v2/trading/info/demo/eligibility"


def test_a_book_of_thirty_names_is_sized_in_a_few_calls():
    fake = FakeEtoro()
    tickers = _many(fake, 30)
    b = broker(fake)
    specs = b.lot_specs(tickers)
    assert len(specs) == 30 and all(s.fractional for s in specs.values())
    assert fake.calls.count(("POST", ELIGIBILITY)) == 1
    assert len(fake.calls) <= 4
    before = len(fake.calls)
    assert all(p.allowed for p in b.plan_instruments(tickers).values())
    assert len(fake.calls) == before


@pytest.mark.parametrize("path", [ELIGIBILITY, "/api/v2/market-data/instruments"])
def test_a_refused_batch_is_asked_one_by_one(path):
    fake = FakeEtoro()
    tickers = _many(fake, 3)
    fake.queue(path, 400)
    assert set(broker(fake).lot_specs(tickers)) == set(tickers)


def test_rules_that_cannot_be_read_leave_the_ticker_out():
    fake = FakeEtoro()
    tickers = _many(fake, 3)
    fake.queue(ELIGIBILITY, 403)
    assert broker(fake).lot_specs(tickers) == {}
    assert fake.calls.count(("POST", ELIGIBILITY)) == 1  # the same key, the same answer


def test_the_rules_are_shared_until_they_are_a_day_old():
    fake = FakeEtoro()
    now = [0.0]
    book = RuleBook(monotonic=lambda: now[0])

    def fresh() -> EtoroBroker:
        b = broker(fake)
        b._rulebook = book
        return b

    fresh().lot_specs(["AAPL.US"])
    fake.instruments[1001].units_type = "whole"
    assert fresh().lot_specs(["AAPL.US"])["AAPL.US"].fractional is True
    now[0] = MAX_AGE_SECONDS + 1
    assert fresh().lot_specs(["AAPL.US"])["AAPL.US"].fractional is False


def test_a_closed_opening_is_asked_again_at_the_next_buy():
    fake = FakeEtoro()
    fake.instruments[1001].allow_open = False
    b = broker(fake)
    with pytest.raises(OrderRejectedError, match="does not allow opening"):
        b.place_order(buy(cid="c-1"))
    fake.instruments[1001].allow_open = True
    b.place_order(buy(cid="c-2"))
    assert len(fake.orders) == 1


def test_a_refused_partial_close_is_asked_again_at_the_next_sale():
    fake = FakeEtoro()
    fake.add_position(1001, 4, 150.0)
    fake.instruments[1001].allow_partial_close = False
    b = broker(fake)
    with pytest.raises(OrderRejectedError, match="closing part"):
        b.place_order(sell(cid="c-1", qty=1))
    fake.instruments[1001].allow_partial_close = True
    b.place_order(sell(cid="c-2", qty=1))
    assert len(fake.close_orders) == 1


def test_one_instrument_etoro_refuses_costs_few_calls():
    """The rules share the order budget, so a refused batch must not turn
    into one call per instrument."""
    fake = FakeEtoro()
    tickers = _many(fake, 64)
    answer = fake._eligibility

    def refuse_one(body):
        if 2005 in body["instrumentIds"]:
            return httpx2.Response(400, json={"errorMessage": "bad instrument"})
        return answer(body)

    fake._eligibility = refuse_one  # type: ignore[method-assign]
    assert set(broker(fake).lot_specs(tickers)) == set(tickers) - {"T5.US"}
    assert fake.calls.count(("POST", ELIGIBILITY)) <= 13


# ---- a close whose answer never came (platform review 173) ------------------------------


CLOSE_PATH = "/api/v1/trading/execution/demo/market-close-orders/positions/"


class Ledger:
    """One ``orders`` row, as the state store keeps it."""

    def __init__(self, fake: FakeEtoro, quantity: float = 4.0) -> None:
        self.fake = fake
        self.row = {"client_id": "c-sell", "ticker": "AAPL.US", "side": "sell",
                    "quantity": quantity, "broker_order_id": None}  # fmt: skip
        #: (broker_order_id written, eToro calls made before the write)
        self.writes: list[tuple[str | None, int]] = []

    def sql(self, query, params=()):
        if "WHERE client_id" in query and params and params[0] != self.row["client_id"]:
            return []
        return [dict(self.row)]

    def execute(self, query, params=()):
        assert query.startswith("UPDATE orders SET broker_order_id")
        ref, cid = params
        if cid == self.row["client_id"]:
            self.row["broker_order_id"] = ref
            self.writes.append((ref, len(self.fake.calls)))

        class _Cursor:
            rowcount = 1

        return _Cursor()


class Clock:
    def __init__(self) -> None:
        from datetime import UTC, datetime

        self.now = datetime(2026, 3, 3, 16, 0, tzinfo=UTC)

    def __call__(self):
        return self.now

    def advance(self, minutes: float) -> None:
        from datetime import timedelta

        self.now += timedelta(minutes=minutes)


def ledger_broker(fake: FakeEtoro, ledger: Ledger | None, clock: Clock) -> EtoroBroker:
    client = EtoroClient(EtoroConfig(), api_key=API_KEY, user_key=USER_KEY,
                         transport=fake.transport(), sleep=lambda s: None)  # fmt: skip
    return EtoroBroker(EtoroAccount(client, fake.env), InstrumentCatalog(), account_id="x",
                       state=ledger, clock=clock)  # fmt: skip


def execute_close_behind_our_back(
    fake: FakeEtoro, position_id: int, instrument_id: int = 1001
) -> None:
    """eToro ran the close although its answer was lost."""
    import uuid

    fake._close(position_id, {"InstrumentId": instrument_id}, str(uuid.uuid4()))
    fake.close_orders.clear()  # Stonks never learnt the close order's id


def test_a_close_with_no_answer_stays_unknown_not_rejected():
    fake = FakeEtoro()
    pid = fake.add_position(1001, 4, 150.0)
    fake.queue(f"{CLOSE_PATH}{pid}", 504)
    b = broker(fake)
    with pytest.raises(OrderOutcomeUnknownError):
        b.place_order(sell(qty=4))
    state = b.get_order_state("c-sell")
    assert state is not None and state.state == "unknown" and state.status == "pending"


def test_a_lost_close_that_executed_is_booked_filled_from_the_account():
    fake = FakeEtoro()
    pid = fake.add_position(1001, 4, 150.0)
    fake.queue(f"{CLOSE_PATH}{pid}", 504)
    b = ledger_broker(fake, None, Clock())
    with pytest.raises(OrderOutcomeUnknownError):
        b.place_order(sell(qty=4))
    execute_close_behind_our_back(fake, pid)
    state = b.get_order_state("c-sell")
    assert state is not None
    assert (state.state, state.filled_quantity) == ("filled", 4.0)
    assert state.avg_fill_price == pytest.approx(199.5)
    # sent once only, and a repeat sends nothing
    b.place_order(sell(qty=4))
    assert fake.calls.count(("POST", f"{CLOSE_PATH}{pid}")) == 1


def garbled(fake: FakeEtoro, method: str) -> None:
    """eToro takes the next ``method`` order call, and the answer that comes
    back says 200 with a page instead of JSON."""
    handle, done = fake.handle, []

    def answer(request: httpx2.Request) -> httpx2.Response:
        response = handle(request)
        order_call = "/trading/execution/" in request.url.path
        if done or request.method != method or not order_call:
            return response
        done.append(True)
        return httpx2.Response(200, text="<html>one moment</html>")

    fake.handle = answer  # type: ignore[method-assign]


def test_a_close_etoro_took_with_an_unreadable_answer_is_not_a_refusal():
    fake = FakeEtoro()
    pid = fake.add_position(1001, 4, 150.0)
    garbled(fake, "POST")
    b = broker(fake)
    with pytest.raises(OrderOutcomeUnknownError):
        b.place_order(sell(qty=4))
    b.place_order(sell(qty=4))  # a repeat sends nothing
    assert fake.calls.count(("POST", f"{CLOSE_PATH}{pid}")) == 1
    state = b.get_order_state("c-sell")
    assert state is not None and state.state != "rejected"


def test_an_open_etoro_took_with_an_unreadable_answer_is_found_again():
    fake = FakeEtoro()
    garbled(fake, "POST")
    # the eligibility read is a POST too, but no order call
    b = broker(fake)
    with pytest.raises(OrderOutcomeUnknownError):
        b.place_order(buy())
    state = b.get_order_state("c-buy")
    assert state is not None and state.state == "filled"


def test_a_cancel_with_an_unreadable_answer_is_no_success():
    fake = FakeEtoro(fill_mode="wait")
    garbled(fake, "DELETE")
    b = broker(fake)
    b.place_order(buy())
    with pytest.raises(BrokerUnavailableError):
        b.cancel_order("c-buy")


def test_a_lost_close_that_waits_for_the_market_takes_its_order_id():
    fake = FakeEtoro(fill_mode="wait")
    pid = fake.add_position(1001, 4, 150.0)
    fake.queue(f"{CLOSE_PATH}{pid}", 504)
    b = broker(fake)
    with pytest.raises(OrderOutcomeUnknownError):
        b.place_order(sell(qty=4))
    import uuid

    fake._close(pid, {"InstrumentId": 1001}, str(uuid.uuid4()))  # it reached eToro
    (order_id,) = fake.close_orders
    state = b.get_order_state("c-sell")
    assert state is not None and state.state == "accepted"
    assert state.broker_order_id == f"close:{order_id}"


def test_planned_legs_are_recorded_before_anything_is_posted():
    fake = FakeEtoro()
    fake.add_position(1001, 2, 150.0, opened="2026-01-02T15:00:00Z")
    fake.add_position(1001, 5, 170.0, opened="2026-02-02T15:00:00Z")
    ledger = Ledger(fake, quantity=3.0)
    b = ledger_broker(fake, ledger, Clock())
    b.place_order(sell(qty=3))
    first_ref, calls_before = ledger.writes[0]
    assert first_ref is not None and first_ref.startswith("close:?")
    assert first_ref.count("?") == 2
    posts = [i for i, (m, p) in enumerate(fake.calls) if m == "POST" and p.startswith(CLOSE_PATH)]
    assert calls_before <= posts[0]
    # once posted, the ledger holds the eToro ids only
    ref = ledger.row["broker_order_id"]
    assert ref == "close:" + ",".join(str(o) for o in sorted(fake.close_orders))


def test_a_fresh_process_keeps_a_lost_close_unknown_then_settles_it():
    fake = FakeEtoro()
    pid = fake.add_position(1001, 4, 150.0)
    fake.queue(f"{CLOSE_PATH}{pid}", 504)
    ledger, clock = Ledger(fake), Clock()
    with pytest.raises(OrderOutcomeUnknownError):
        ledger_broker(fake, ledger, clock).place_order(sell(qty=4))
    later = ledger_broker(fake, ledger, clock)  # the process restarted
    state = later.get_order_state("c-sell")
    assert state is not None and state.state == "unknown"
    execute_close_behind_our_back(fake, pid)
    again = ledger_broker(fake, ledger, clock)
    again.place_order(sell(qty=4))  # a repeat in a fresh process sends nothing
    assert fake.calls.count(("POST", f"{CLOSE_PATH}{pid}")) == 1
    state = again.get_order_state("c-sell")
    assert state is not None and (state.state, state.filled_quantity) == ("filled", 4.0)


def test_a_planned_leg_that_never_reached_etoro_is_rejected_after_a_grace_period():
    fake = FakeEtoro()
    fake.add_position(1001, 4, 150.0)
    ledger, clock = Ledger(fake), Clock()
    b = ledger_broker(fake, ledger, clock)

    class Died(BaseException):
        pass

    def die(*args, **kwargs):
        raise Died

    b._client.post = die  # the process died after recording the plan, before the post
    with pytest.raises(Died):
        b.place_order(sell(qty=4))
    assert ledger.row["broker_order_id"].startswith("close:?")
    state = ledger_broker(fake, ledger, clock).get_order_state("c-sell")
    assert state is not None and state.state == "unknown"
    clock.advance(30)
    state = ledger_broker(fake, ledger, clock).get_order_state("c-sell")
    assert state is not None and state.state == "rejected"
    assert state.filled_quantity == 0
    assert fake.positions[0]["units"] == 4


# ---- prices in the major unit ------------------------------------------------------------


def test_a_london_stock_in_pence_is_filled_in_pounds():
    fake = FakeEtoro()  # BARC.L: 200 bid, 201 ask, in pence
    b = broker(fake)
    b.place_order(buy(ticker="BARC.LSE", qty=100))
    bought = b.get_order_state("c-buy")
    assert bought is not None and bought.state == "filled"
    assert bought.avg_fill_price == pytest.approx(2.01)
    b.place_order(sell(ticker="BARC.LSE", qty=100))
    sold = b.get_order_state("c-sell")
    assert sold is not None and sold.state == "filled"
    assert sold.avg_fill_price == pytest.approx(2.00)


def test_a_fresh_process_reads_a_london_fill_in_pounds():
    fake = FakeEtoro()
    broker(fake).place_order(buy(ticker="BARC.LSE", qty=100))
    state = broker(fake).get_order_state("c-buy")  # knows the instrument from eToro only
    assert state is not None and state.ticker == "BARC.LSE"
    assert state.avg_fill_price == pytest.approx(2.01)


def test_a_lost_london_close_is_booked_in_pounds_and_stays_so():
    fake = FakeEtoro()
    pid = fake.add_position(1003, 4, 180.0)
    fake.queue(f"{CLOSE_PATH}{pid}", 504)
    ledger, clock = Ledger(fake), Clock()
    ledger.row["ticker"] = "BARC.LSE"
    with pytest.raises(OrderOutcomeUnknownError):
        ledger_broker(fake, ledger, clock).place_order(sell(ticker="BARC.LSE", qty=4))
    execute_close_behind_our_back(fake, pid, instrument_id=1003)
    for _ in range(2):  # settled from the account, then read back from the order's row
        state = ledger_broker(fake, ledger, clock).get_order_state("c-sell")
        assert state is not None and state.state == "filled"
        assert state.avg_fill_price == pytest.approx(2.00)
        ledger.row["broker_order_id"] = state.broker_order_id
    assert ledger.row["broker_order_id"] == f"close:={pid}:4:2"


@pytest.mark.parametrize("conversion", [1.0, 1.27], ids=["dollars", "pounds"])
def test_a_london_fund_in_a_major_unit_is_not_scaled(conversion):
    fake = FakeEtoro()
    fake.instruments[1010] = FakeInstrument(
        1010, "VUSA.L", type="ETF", exchange_id=7, bid=80.0, ask=80.5, conversion=conversion
    )
    b = broker(fake)
    b.place_order(buy(ticker="VUSA.LSE", qty=10))
    b.place_order(sell(ticker="VUSA.LSE", qty=10))
    bought, sold = b.get_order_state("c-buy"), b.get_order_state("c-sell")
    assert bought is not None and bought.avg_fill_price == pytest.approx(80.5)
    assert sold is not None and sold.avg_fill_price == pytest.approx(80.0)


def test_a_euro_stock_is_filled_in_euros():
    fake = FakeEtoro()
    b = broker(fake)
    b.place_order(buy(ticker="SAP.XETRA", qty=2))
    state = b.get_order_state("c-buy")
    assert state is not None and state.avg_fill_price == pytest.approx(151.0)


def test_a_plan_is_told_which_instruments_are_real_shares():
    """REQ-LEAD-BUY-8: an instrument eToro offers only as a derivative is
    refused when a plan is made, and fractional share is said only where
    the client owns part of the real share."""
    fake = FakeEtoro()
    found = broker(fake).plan_instruments(["AAPL.US", "WHOLE.US", "CFDX.US", "ZZZZ.US"])
    assert found["AAPL.US"].allowed and found["AAPL.US"].fractional_share
    assert found["WHOLE.US"].allowed and not found["WHOLE.US"].fractional_share
    assert not found["CFDX.US"].allowed and not found["CFDX.US"].fractional_share
    assert "derivative" in (found["CFDX.US"].reason or "")
    assert not found["ZZZZ.US"].allowed and found["ZZZZ.US"].reason
