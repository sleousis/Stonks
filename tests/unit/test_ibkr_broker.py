"""``IbkrBroker`` against ``FakeIbGateway`` (roadmap 19.2)."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import pytest

from stonks.core.types import Order
from stonks.execution.brokers.base import (
    BookLevel,
    BrokerError,
    BrokerUnavailableError,
    DefaultTimeInForce,
    LiveTradingRefusedError,
    OrderOutcomeUnknownError,
    OrderRejectedError,
    broker_capabilities,
)
from stonks.execution.brokers.ibkr.broker import IbkrBroker, account_state
from stonks.execution.brokers.ibkr.client import IbAccountValue, IbDepth, IbSnapshot, IbWhatIf
from stonks.execution.brokers.ibkr.session import TokenBucket
from stonks.execution.refusals import NO_REASON, SENTENCES, refusal_sentence
from tests.fakes.ib_gateway import AAPL, BRKB, MSFT, T0, FakeIbGateway, stock

TOYOTA = stock(4321, "7203", currency="JPY", primary="TSEJ")

ACCOUNT = "DU1234567"


def buy(client_id: str = "t1-s1-AAPL.US-buy", **kw) -> Order:
    base = {"client_id": client_id, "ticker": "AAPL.US", "side": "buy", "quantity": 10.0,
            "decision_price": 200.0}  # fmt: skip
    base.update(kw)
    return Order(**base)


def make(gw: FakeIbGateway | None = None, **kw) -> tuple[IbkrBroker, FakeIbGateway]:
    gw = gw or FakeIbGateway()
    kw.setdefault("mode", "paper")
    return IbkrBroker(gw, **kw), gw


@pytest.mark.parametrize(
    ("ticker", "order_type", "algo", "expected"),
    [
        ("AAPL.US", "market", None, "opg"),
        ("AAPL.US", "stop", None, "day"),
        ("AAPL.US", "limit", "vwap", "day"),
        ("AAPL.US:2026-12-18:C:150", "limit", None, "day"),
    ],
)
def test_says_what_an_order_with_no_time_in_force_goes_out_with(ticker, order_type, algo, expected):
    broker, _ = make()
    assert isinstance(broker, DefaultTimeInForce)
    assert broker.default_time_in_force(ticker, order_type, algo) == expected
    assert make(intraday=True)[0].default_time_in_force(ticker, order_type, algo) == "day"


def test_has_every_live_capability():
    broker, _ = make()
    assert broker_capabilities(broker) == {
        "order_state",
        "cancel",
        "global_cancel",
        "account",
        "what_if",
        "stops",
        "executions",
        "quotes",
        "open_orders",
        "borrow",
        "prefund",
        "depth",
    }


# ---- account safety check ---------------------------------------------------------------


def test_paper_gateway_with_one_du_account_is_accepted():
    broker, _ = make()
    assert broker.account_id == ACCOUNT


def test_paper_gateway_on_a_live_account_is_refused():
    broker, _ = make(FakeIbGateway(["U7654321"]))
    with pytest.raises(LiveTradingRefusedError, match="live account"):
        broker.ensure_ready()


def test_live_gateway_on_a_paper_account_is_refused():
    broker, _ = make(mode="live", allow_live=True)
    with pytest.raises(LiveTradingRefusedError, match="paper"):
        broker.ensure_ready()


def test_wrong_expected_account_is_refused():
    broker, _ = make(account_id="DU0000001")
    with pytest.raises(LiveTradingRefusedError, match="another account"):
        broker.ensure_ready()


def test_several_accounts_need_an_account_id():
    broker, _ = make(FakeIbGateway(["DU1", "DU2"]))
    with pytest.raises(LiveTradingRefusedError, match="2 accounts"):
        broker.ensure_ready()
    ok, _ = make(FakeIbGateway(["DU1", "DU2"]), account_id="DU2")
    assert ok.account_id == "DU2"


def test_no_managed_account_means_the_login_did_not_finish():
    broker, _ = make(FakeIbGateway([]))
    with pytest.raises(LiveTradingRefusedError, match="no managed account"):
        broker.ensure_ready()


def test_live_orders_need_allow_live():
    gw = FakeIbGateway(["U7654321"])
    broker, _ = make(gw, mode="live", stage_lookup=lambda: "live_small")
    assert broker.account_id == "U7654321"  # reads are fine
    with pytest.raises(LiveTradingRefusedError, match="allow_live"):
        broker.place_order(buy())
    assert gw.sent == []
    allowed, _ = make(gw, mode="live", allow_live=True, stage_lookup=lambda: "live_small")
    allowed.place_order(buy())
    assert gw.sent_count("t1-s1-AAPL.US-buy") == 1


@pytest.mark.parametrize("stage", [None, "sim_paper", "broker_paper"])
def test_live_orders_need_stage_live_small_or_higher(stage):
    gw = FakeIbGateway(["U7654321"])
    broker, _ = make(gw, mode="live", allow_live=True, stage_lookup=lambda: stage)
    with pytest.raises(LiveTradingRefusedError, match="live_small"):
        broker.place_order(buy())
    assert gw.sent == []


def test_live_orders_without_a_stage_lookup_are_refused():
    gw = FakeIbGateway(["U7654321"])
    broker, _ = make(gw, mode="live", allow_live=True)
    with pytest.raises(LiveTradingRefusedError, match="live_small"):
        broker.place_order(buy())


def test_a_failing_stage_lookup_refuses():
    def boom():
        raise RuntimeError("state db locked")

    gw = FakeIbGateway(["U7654321"])
    broker, _ = make(gw, mode="live", allow_live=True, stage_lookup=boom)
    with pytest.raises(LiveTradingRefusedError, match="stage"):
        broker.place_order(buy())
    assert gw.sent == []


def test_a_demoted_live_book_may_still_close_and_cancel():
    gw = FakeIbGateway(["U7654321"])
    broker, _ = make(gw, mode="live", allow_live=True, stage_lookup=lambda: "broker_paper")
    broker.place_order(buy("t1-s1-AAPL.US-sell", side="sell", position_effect="close"))
    assert gw.sent_count("t1-s1-AAPL.US-sell") == 1
    assert broker.cancel_order("t1-s1-AAPL.US-sell") is True


@pytest.mark.parametrize("stage", ["live_small", "live_scale"])
def test_live_stages_may_open(stage):
    gw = FakeIbGateway(["U7654321"])
    broker, _ = make(gw, mode="live", allow_live=True, stage_lookup=lambda: stage)
    broker.place_order(buy())
    assert gw.sent_count("t1-s1-AAPL.US-buy") == 1


def test_a_demoted_live_book_may_still_cover_a_short():
    """A cover is a close: a demoted book winds its shorts down too (P28)."""
    gw = FakeIbGateway(["U7654321"])
    broker, _ = make(gw, mode="live", allow_live=True, stage_lookup=lambda: "broker_paper")
    broker.place_order(buy("t1-s1-AAPL.US-cover", position_effect="close"))
    assert gw.sent_count("t1-s1-AAPL.US-cover") == 1
    # a buy that may open still needs a live stage
    with pytest.raises(LiveTradingRefusedError, match="live_small"):
        broker.place_order(buy("t1-s1-MSFT.US-buy", ticker="MSFT.US"))


def test_paper_gateways_ignore_the_stage():
    broker, gw = make(stage_lookup=lambda: "sim_paper")
    broker.place_order(buy())
    assert gw.sent_count("t1-s1-AAPL.US-buy") == 1


def test_account_is_checked_again_after_a_reconnect():
    broker, gw = make()
    broker.ensure_ready()
    gw.drop()
    gw.accounts = ["U7654321"]
    with pytest.raises(LiveTradingRefusedError):
        broker.ensure_ready()


def test_a_market_data_notice_never_holds_a_cancel():
    """10197 is a fault of quotes, and nothing takes it back while the socket
    stays up: the kill switch must still reach IBKR."""
    broker, gw = make()
    gw.set_values(NetLiquidation="100000", TotalCashValue="50000")
    broker.place_order(buy())
    broker.place_order(buy("t1-s1-MSFT.US-buy", ticker="MSFT.US"))
    gw.competing = True
    assert broker.cancel_order("t1-s1-AAPL.US-buy") is True
    assert broker.cancel_all() == 1
    assert gw.global_cancels == 1
    assert broker.fetch_portfolio().positions == {}
    assert gw.connects == 1


def test_a_new_order_after_a_market_data_notice_waits_for_an_answer(monkeypatch):
    broker, gw = make()
    broker.ensure_ready()
    gw.competing = True

    def silent():
        raise TimeoutError("no answer")

    with monkeypatch.context() as m:
        m.setattr(gw, "server_time", silent)
        with pytest.raises(BrokerUnavailableError, match="competing"):
            broker.place_order(buy())
    assert gw.sent == []
    broker.place_order(buy())  # IBKR answers: the session works
    assert len(gw.sent) == 1 and not gw.competing


def test_a_lost_link_refuses():
    broker, gw = make()
    gw.link_ok = False
    with pytest.raises(BrokerUnavailableError, match="1100"):
        broker.place_order(buy())
    assert gw.sent == []


def test_gateway_down_is_unavailable():
    gw = FakeIbGateway()
    gw.connect_failures = 1
    broker, _ = make(gw)
    with pytest.raises(BrokerUnavailableError):
        broker.ensure_ready()
    broker.ensure_ready()


# ---- login check (the health probe) -------------------------------------------------------


def test_login_check_ok():
    broker, _ = make()
    check = broker.login_check()
    assert check.ok and check.fault is None
    assert check.account_id == ACCOUNT and check.server_time == T0


def test_login_check_faults():
    wrong, _ = make(FakeIbGateway(["U1"]))
    assert wrong.login_check().fault == "wrong_account"
    assert not wrong.login_check().ok
    lost, lost_gw = make()
    lost_gw.link_ok = False
    assert not lost.login_check().ok and lost.login_check().fault is None
    refused, _ = make(FakeIbGateway([]))
    assert refused.login_check().fault == "login_refused"
    competing, gw = make()
    gw.competing = True
    check = competing.login_check()
    assert check.fault == "competing_session" and not check.ok
    down_gw = FakeIbGateway()
    down_gw.connect_failures = 5
    down, _ = make(down_gw)
    check = down.login_check()
    assert not check.connected and check.fault is None


def test_login_check_reports_other_broker_errors():
    class Broken(FakeIbGateway):
        def server_time(self):
            from stonks.execution.brokers.ibkr.client import IbApiError

            raise IbApiError(321, "bad")

    broker, _ = make(Broken())
    check = broker.login_check()
    assert not check.connected and "321" in check.detail


# ---- orders -----------------------------------------------------------------------------


def test_place_order_sends_a_collared_opening_limit():
    broker, gw = make()
    assert broker.place_order(buy()) is None
    contract, req = gw.sent[0]
    assert contract.con_id == AAPL.contract.con_id
    assert (req.order_type, req.tif, req.limit_price, req.account) == (
        "LMT",
        "OPG",
        202.0,
        ACCOUNT,
    )
    state = broker.get_order_state("t1-s1-AAPL.US-buy")
    assert state is not None
    assert state.state == "accepted" and state.status == "pending"
    assert state.broker_order_id == str(gw.trade(req.order_ref).perm_id)
    assert state.ticker == "AAPL.US"


def test_place_order_never_sends_twice():
    broker, gw = make()
    broker.place_order(buy())
    broker.place_order(buy())
    fresh, _ = make(gw)  # a new process
    fresh.place_order(buy())
    assert gw.sent_count("t1-s1-AAPL.US-buy") == 1


def test_a_completed_or_executed_order_is_not_sent_again():
    broker, gw = make()
    broker.place_order(buy())
    gw.fill("t1-s1-AAPL.US-buy", 10, 201.0)
    broker.place_order(buy())
    assert gw.sent_count("t1-s1-AAPL.US-buy") == 1


def test_disconnect_mid_submit_is_outcome_unknown_and_then_found():
    broker, gw = make()
    gw.submit_fault = "disconnect_after"
    with pytest.raises(OrderOutcomeUnknownError) as info:
        broker.place_order(buy())
    assert info.value.client_id == "t1-s1-AAPL.US-buy"
    # a retry after the reconnect finds the order and does not resend
    broker.place_order(buy())
    assert gw.sent_count("t1-s1-AAPL.US-buy") == 1


def test_timeout_mid_submit_is_outcome_unknown():
    broker, gw = make()
    gw.submit_fault = "timeout_after"
    with pytest.raises(OrderOutcomeUnknownError):
        broker.place_order(buy())


def test_disconnect_before_submit_resends_safely_after_reconnect():
    broker, gw = make()
    broker.ensure_ready()
    gw.submit_fault = "disconnect_before"
    with pytest.raises(OrderOutcomeUnknownError):
        broker.place_order(buy())
    broker.place_order(buy())
    assert gw.sent_count("t1-s1-AAPL.US-buy") == 1


def test_rejection_carries_ibkr_text():
    broker, gw = make()
    gw.reject_next = (201, "Order rejected - reason: insufficient funds")
    with pytest.raises(OrderRejectedError, match="insufficient funds"):
        broker.place_order(buy())
    # review item (c): IBKR's Inactive is a dead order, never unknown forever
    state = broker.get_order_state("t1-s1-AAPL.US-buy")
    assert state is not None and state.state == "rejected" and state.status == "rejected"


@pytest.mark.parametrize(
    ("code", "text", "reason"),
    [
        (203, "Not for you.", "not_allowed"),  # the code says it
        (201, "Order rejected - reason:The available funds are insufficient", "not_enough_money"),
        (None, "", None),
    ],
)
def test_a_late_rejection_brings_its_reason(code, text, reason):
    """REQ-LEAD-BRK-9: IBKR takes the order and refuses it afterwards."""
    broker, gw = make()
    broker.place_order(buy())
    gw.set_status("t1-s1-AAPL.US-buy", "Inactive", text, code)
    state = broker.get_order_state("t1-s1-AAPL.US-buy")
    assert state is not None and state.state == "rejected"
    expected = SENTENCES[reason] if reason else NO_REASON
    assert refusal_sentence(state.reason, state.refusal) == expected


def test_duplicate_order_id_rechecks_by_order_ref():
    class Dup(FakeIbGateway):
        def place_order(self, contract, order):
            super().place_order(contract, order)
            from stonks.execution.brokers.ibkr.client import IbApiError

            raise IbApiError(103, "Duplicate order id")

    broker, gw = make(Dup())
    broker.place_order(buy())  # found by orderRef: no error


def test_duplicate_order_id_with_nothing_found_is_an_error():
    class Dup(FakeIbGateway):
        def place_order(self, contract, order):
            from stonks.execution.brokers.ibkr.client import IbApiError

            raise IbApiError(103, "Duplicate order id")

    broker, _ = make(Dup())
    with pytest.raises(BrokerError, match="103"):
        broker.place_order(buy())


def test_short_sales_are_refused_on_a_long_only_account():
    broker, gw = make()
    with pytest.raises(OrderRejectedError, match="long only"):
        broker.place_order(buy(side="sell", position_effect="open", client_id="s"))
    assert gw.sent == []


def test_unknown_ticker_is_refused_before_sending():
    broker, gw = make()
    with pytest.raises(Exception, match="no IBKR contract"):
        broker.place_order(buy(ticker="ZZZZ.US"))
    assert gw.sent == []


def test_hashed_order_ref_round_trips():
    long_id = "tick-" + "x" * 60
    broker, gw = make()
    broker.place_order(buy(client_id=long_id))
    ref = broker.broker_ref(long_id)
    assert ref != long_id and gw.sent_count(ref) == 1
    gw.fill(ref, 10, 201.0, commission=1.0)
    (execution,) = broker.executions(T0 - timedelta(hours=1))
    assert execution.client_id == long_id
    # a fresh process maps it back through the stored broker_ref
    fresh, _ = make(gw, ref_lookup={ref: long_id}.get)
    assert fresh.executions(T0 - timedelta(hours=1))[0].client_id == long_id
    blind, _ = make(gw)
    assert blind.executions(T0 - timedelta(hours=1))[0].client_id == ref


# ---- order states -----------------------------------------------------------------------


def test_partial_fill_then_filled():
    broker, gw = make()
    broker.place_order(buy())
    gw.fill("t1-s1-AAPL.US-buy", 4, 200.0)
    s = broker.get_order_state("t1-s1-AAPL.US-buy")
    assert s.state == "partially_filled" and s.filled_quantity == 4
    gw.fill("t1-s1-AAPL.US-buy", 6, 201.0)
    s = broker.get_order_state("t1-s1-AAPL.US-buy")
    assert s.state == "filled" and s.status == "filled"
    assert s.avg_fill_price == pytest.approx(200.6)


def test_auction_no_fill_is_expired():
    broker, gw = make()
    broker.place_order(buy())
    gw.auction_no_fill("t1-s1-AAPL.US-buy")
    s = broker.get_order_state("t1-s1-AAPL.US-buy")
    assert s.state == "expired" and s.status == "cancelled"


def test_opening_auction_cancelled_by_hand_is_cancelled():
    # roadmap 19.16: IBKR says a person cancelled it, so it did not expire
    broker, gw = make()
    broker.place_order(buy(time_in_force="opg"))
    gw.cancel_by_hand("t1-s1-AAPL.US-buy")
    s = broker.get_order_state("t1-s1-AAPL.US-buy")
    assert s.state == "cancelled" and s.status == "cancelled"


def test_opening_auction_expired_by_the_exchange_is_expired():
    broker, gw = make()
    broker.place_order(buy(time_in_force="opg"))
    gw.auction_no_fill("t1-s1-AAPL.US-buy", origin="system")
    assert broker.get_order_state("t1-s1-AAPL.US-buy").state == "expired"


def test_opening_auction_cancelled_by_us_is_cancelled():
    # IBKR sent no origin, but this broker sent the cancel itself
    broker, gw = make()
    broker.place_order(buy(time_in_force="opg"))
    assert broker.cancel_order("t1-s1-AAPL.US-buy")
    gw.set_cancel_origin("t1-s1-AAPL.US-buy", None)
    assert broker.get_order_state("t1-s1-AAPL.US-buy").state == "cancelled"


def test_unknown_client_id_has_no_state():
    broker, _ = make()
    assert broker.get_order_state("never-sent") is None


def test_executions_without_an_order_record_are_unknown():
    broker, gw = make()
    broker.place_order(buy())
    gw.fill("t1-s1-AAPL.US-buy", 10, 201.0)
    # the gateway forgot the order but still lists the execution
    gw._trades.clear()
    s = broker.get_order_state("t1-s1-AAPL.US-buy")
    assert s.state == "unknown" and s.filled_quantity == 10
    assert s.avg_fill_price == pytest.approx(201.0)


def test_gateway_restart_keeps_orders_findable():
    broker, gw = make()
    broker.place_order(buy())
    gw.restart()
    assert broker.get_order_state("t1-s1-AAPL.US-buy").state == "accepted"
    assert broker.cancel_order("t1-s1-AAPL.US-buy") is True
    assert gw.cancels == [1000]


# ---- cancels ----------------------------------------------------------------------------


def test_cancel_order():
    broker, gw = make()
    broker.place_order(buy(order_type="limit", limit_price=199.0, time_in_force="day"))
    assert broker.cancel_order("t1-s1-AAPL.US-buy") is True
    assert broker.get_order_state("t1-s1-AAPL.US-buy").state == "cancelled"
    assert broker.cancel_order("t1-s1-AAPL.US-buy") is False
    assert broker.cancel_order("never-sent") is False


def test_submits_and_cancels_run_in_the_priority_lane():
    """REQ-EXEC-BRK-14: the reads a submit or a cancel needs never wait
    behind a burst of other reads."""

    def never(_seconds: float) -> None:
        raise AssertionError("waited for the bucket")

    bucket = TokenBucket(1, 1, monotonic=lambda: 0.0, sleep=never)

    class Paced(FakeIbGateway):
        def all_open_trades(self):
            bucket.acquire()
            return super().all_open_trades()

        def open_trades(self):
            bucket.acquire()
            return super().open_trades()

    broker, _ = make(Paced())
    bucket.charge(5)
    broker.place_order(buy())
    broker.cancel_order(buy().client_id)
    broker.cancel_all()


def test_pending_cancel_stays_working():
    broker, gw = make()
    broker.place_order(buy())
    gw.cancel_leaves_pending = True
    assert broker.cancel_order("t1-s1-AAPL.US-buy") is True
    assert broker.get_order_state("t1-s1-AAPL.US-buy").state == "pending_cancel"


def test_cancel_that_loses_the_race_returns_false():
    class Race(FakeIbGateway):
        def cancel_order(self, order_id):
            from stonks.execution.brokers.ibkr.client import IbApiError

            raise IbApiError(161, "not open")

    broker, _ = make(Race())
    broker.place_order(buy())
    assert broker.cancel_order("t1-s1-AAPL.US-buy") is False


def test_cancel_errors_map():
    class Broken(FakeIbGateway):
        def cancel_order(self, order_id):
            raise TimeoutError()

    broker, _ = make(Broken())
    broker.place_order(buy())
    with pytest.raises(BrokerUnavailableError):
        broker.cancel_order("t1-s1-AAPL.US-buy")

    class Rejected(FakeIbGateway):
        def cancel_order(self, order_id):
            from stonks.execution.brokers.ibkr.client import IbApiError

            raise IbApiError(10147, "odd")

    broker, _ = make(Rejected())
    broker.place_order(buy())
    with pytest.raises(BrokerError, match="10147"):
        broker.cancel_order("t1-s1-AAPL.US-buy")


def test_cancel_all_includes_manual_orders():
    broker, gw = make()
    broker.place_order(buy())
    gw.add_manual_order(MSFT, 5)
    assert broker.cancel_all() == 2
    assert gw.global_cancels == 1
    assert gw.open_trades() == []


# ---- executions and commissions ----------------------------------------------------------


def test_executions_with_late_commissions():
    broker, gw = make()
    broker.place_order(buy())
    exec_id = gw.fill("t1-s1-AAPL.US-buy", 10, 201.0)
    (e,) = broker.executions(T0 - timedelta(hours=1))
    assert (e.client_id, e.ticker, e.side, e.quantity, e.price) == (
        "t1-s1-AAPL.US-buy",
        "AAPL.US",
        "buy",
        10,
        201.0,
    )
    assert e.commission is None
    gw.report_commission(exec_id, 1.25, "USD")
    (e,) = broker.executions(T0 - timedelta(hours=1))
    assert e.commission == 1.25 and e.commission_currency == "USD"
    assert broker.executions(T0 + timedelta(minutes=1)) == []


def test_manual_and_other_account_executions_are_not_ours():
    broker, gw = make()
    manual = gw.add_manual_order(MSFT, 5)
    gw.fill(manual.order_ref, 5, 400.0)  # orderRef "" : placed by hand
    broker.place_order(buy())
    gw.fill("t1-s1-AAPL.US-buy", 10, 201.0)
    other = replace(gw._executions[-1], account="DU999", exec_id="other")
    gw._executions.append(other)
    assert [e.broker_exec_id for e in broker.executions(T0 - timedelta(days=1))] == ["0001.0002"]


def test_reconcile_returns_each_execution_once():
    broker, gw = make()
    broker.place_order(buy())
    gw.fill("t1-s1-AAPL.US-buy", 4, 200.0, commission=0.5)
    (fill,) = broker.reconcile()
    assert fill.quantity == 4 and fill.fee == 0.5 and fill.broker_exec_id
    assert broker.reconcile() == []
    gw.fill("t1-s1-AAPL.US-buy", 6, 200.0)
    assert len(broker.reconcile()) == 1


# ---- positions and account ---------------------------------------------------------------


def test_fetch_portfolio_maps_positions_by_con_id():
    broker, gw = make()
    broker.ensure_ready()
    broker.resolver.resolve("AAPL.US")
    gw.set_position(AAPL, 10)
    gw.set_position(MSFT, 3)  # never resolved here: mapped from its market (19.3)
    gw.set_position(BRKB, 2)
    gw.set_position(TOYOTA, 100)  # a market we do not trade: raw symbol
    gw.set_position(AAPL, 0)
    gw.set_values(NetLiquidation="100000", TotalCashValue="50000")
    p = broker.fetch_portfolio()
    assert p.positions == {"AAPL.US": 10, "MSFT.US": 3, "BRK-B.US": 2, "7203": 100}
    assert p.cash == 50000


def test_fetch_account_maps_the_tags():
    broker, gw = make()
    gw.set_values(
        NetLiquidation=("120000", "EUR"),
        TotalCashValue=("20000", "EUR"),
        SettledCash=("15000", "EUR"),
        AvailableFunds=("18000", "EUR"),
        BuyingPower=("18000", "EUR"),
        ExcessLiquidity=("17000", "EUR"),
        DayTradesRemaining=("-1", "EUR"),
        FullInitMarginReq=("0", "EUR"),
        CashBalance=("5000", "USD"),
    )
    gw.values_by_account[ACCOUNT].append(IbAccountValue(ACCOUNT, "CashBalance", "20000", "BASE"))
    gw.values_by_account[ACCOUNT].append(IbAccountValue(ACCOUNT, "AccountType", "INDIVIDUAL", ""))
    a = broker.fetch_account()
    assert (a.equity, a.cash, a.settled_cash, a.available_funds, a.currency) == (
        120000,
        20000,
        15000,
        18000,
        "EUR",
    )
    assert a.day_trades_remaining is None
    assert a.excess_liquidity == 17000
    assert a.cash_by_currency == {"USD": 5000}
    assert a.account_type == "cash" and a.account_id == ACCOUNT


def test_account_state_needs_net_liquidation_and_skips_other_accounts():
    with pytest.raises(BrokerError, match="NetLiquidation"):
        account_state([], account_id="DU1", account_type="cash")
    values = [
        IbAccountValue("DU2", "NetLiquidation", "5", "USD"),
        IbAccountValue("DU1", "NetLiquidation", "7", "USD"),
        IbAccountValue("DU1", "DayTradesRemaining", "3", "USD"),
        IbAccountValue("DU1", "BuyingPower", "n/a", "USD"),
    ]
    a = account_state(values, account_id="DU1", account_type="margin")
    assert a.equity == 7 and a.day_trades_remaining == 3 and a.buying_power == 0
    assert a.settled_cash == 0.0


# ---- what-if ----------------------------------------------------------------------------


def test_what_if_maps_the_preview():
    broker, gw = make()
    gw.what_if_result = IbWhatIf(
        init_margin_change=500.0,
        maint_margin_change=400.0,
        equity_with_loan_after=99_000.0,
        commission=1.7976931348623157e308,  # IBKR's "not set"
        commission_currency="",
        warning="",
    )
    p = broker.what_if(buy())
    assert (p.initial_margin_change, p.maintenance_margin_change) == (500.0, 400.0)
    assert p.commission is None and p.commission_currency is None and p.warning is None
    assert gw.sent == []


def test_what_if_timeout_raises():
    broker, gw = make()
    gw.what_if_timeout = True
    with pytest.raises(BrokerUnavailableError):
        broker.what_if(buy())


def test_what_if_unset_values_are_zero():
    broker, gw = make()
    gw.what_if_result = IbWhatIf(None, float("nan"), None, 2.0, "USD", "margin warning")
    p = broker.what_if(buy())
    assert (p.initial_margin_change, p.maintenance_margin_change) == (0.0, 0.0)
    assert p.commission == 2.0 and p.warning == "margin warning"


# ---- quotes -----------------------------------------------------------------------------


def test_quotes_live_and_delayed():
    broker, gw = make()
    gw.snapshot_data = {
        AAPL.contract.con_id: IbSnapshot(AAPL.contract.con_id, 201.0, 200.9, 201.1, T0, 1),
        MSFT.contract.con_id: IbSnapshot(MSFT.contract.con_id, float("nan"), 400.0, 400.2, T0, 3),
    }
    q = broker.quotes(["AAPL.US", "MSFT.US", "ZZZZ.US"])
    assert set(q) == {"AAPL.US", "MSFT.US"}
    assert not q["AAPL.US"].delayed and q["AAPL.US"].last == 201.0
    assert q["MSFT.US"].delayed and q["MSFT.US"].last is None
    assert q["MSFT.US"].mid == pytest.approx(400.1)


def test_quotes_without_data_are_left_out():
    broker, gw = make()
    gw.snapshot_data = {AAPL.contract.con_id: IbSnapshot(AAPL.contract.con_id, -1, -1, -1, T0)}
    assert broker.quotes(["AAPL.US", "MSFT.US"]) == {}
    assert broker.quotes(["ZZZZ.US"]) == {}
    gw.no_market_data = True
    assert broker.quotes(["AAPL.US"]) == {}


# ---- market depth (REQ-LEAD-TICK-5) -------------------------------------------------


def test_depth_gives_the_book_of_each_ticker_it_has():
    broker, gw = make()
    con_id = AAPL.contract.con_id
    gw.depth_data = {
        con_id: IbDepth(con_id, ((201.0, 300.0), (200.9, 0.0)), ((201.1, 100.0),), T0),
        MSFT.contract.con_id: IbDepth(MSFT.contract.con_id, (), (), T0),
    }
    books = broker.depth(["AAPL.US", "MSFT.US", "ZZZZ.US"])
    assert set(books) == {"AAPL.US"}  # an empty book is no book
    book = books["AAPL.US"]
    assert book.bids == (BookLevel(201.0, 300.0),)  # a level with nothing in it is left out
    assert book.asks == (BookLevel(201.1, 100.0),)
    assert book.as_of == T0
    assert {levels for _, levels in gw.depth_requests} == {10}


def test_a_login_without_depth_is_not_an_error():
    broker, gw = make()
    gw.no_market_data = True
    assert broker.depth(["AAPL.US"]) == {}


def test_depth_errors_map():
    class Broken(FakeIbGateway):
        def depth(self, contracts, levels):
            raise TimeoutError()

    broker, _ = make(Broken())
    with pytest.raises(BrokerUnavailableError):
        broker.depth(["AAPL.US"])


def test_quote_errors_map():
    class Broken(FakeIbGateway):
        def snapshots(self, contracts):
            raise TimeoutError()

    broker, _ = make(Broken())
    with pytest.raises(BrokerUnavailableError):
        broker.quotes(["AAPL.US"])

    class Odd(FakeIbGateway):
        def snapshots(self, contracts):
            from stonks.execution.brokers.ibkr.client import IbApiError

            raise IbApiError(321, "odd")

    broker, _ = make(Odd())
    with pytest.raises(BrokerError, match="321"):
        broker.quotes(["AAPL.US"])


# ---- open orders (roadmap 19.5) ------------------------------------------------------------


def test_open_orders_name_ours_and_leave_hand_placed_ones_without_a_client_id():
    broker, gw = make()
    broker.place_order(buy())
    manual = gw.add_manual_order(MSFT, 5)
    orders = {o.broker_order_id: o for o in broker.open_orders()}
    ours = orders[str(gw.trade("t1-s1-AAPL.US-buy").perm_id)]
    assert (ours.client_id, ours.ticker, ours.side, ours.quantity) == (
        "t1-s1-AAPL.US-buy",
        "AAPL.US",
        "buy",
        10.0,
    )
    assert ours.state == "accepted"
    hand = orders[str(manual.perm_id)]
    assert hand.client_id is None and hand.quantity == 5


def test_open_orders_leave_out_terminal_ones():
    broker, gw = make()
    broker.place_order(buy())
    gw.fill("t1-s1-AAPL.US-buy", 10, 200.0)
    assert broker.open_orders() == []


# ---- intraday books send day orders (roadmap 21.2.3) ----------------------------------------


def test_intraday_broker_sends_day_orders():
    broker, gw = make(intraday=True)
    broker.place_order(buy())
    _, req = gw.sent[0]
    assert req.tif == "DAY"


def test_daily_broker_keeps_the_opening_auction_default():
    broker, gw = make()
    broker.place_order(buy())
    _, req = gw.sent[0]
    assert req.tif == "OPG"


def test_intraday_broker_refuses_an_opening_auction_order():
    broker, gw = make(intraday=True)
    with pytest.raises(OrderRejectedError, match="intraday"):
        broker.place_order(buy(time_in_force="opg"))
    assert gw.sent == []


# ---- REQ-EXEC-BRK-19: opening orders at the opening auction ---------------------------

_OPG_REFUSED = (201, "Order rejected - reason: OPG time in force is not supported")


def test_a_live_opening_order_goes_to_the_opening_auction():
    gw = FakeIbGateway(["U7654321"])
    broker, _ = make(gw, mode="live", allow_live=True, stage_lookup=lambda: "live_small")
    broker.place_order(buy())
    [(_, request)] = gw.sent
    assert (request.order_type, request.tif) == ("LMT", "OPG")


def test_paper_falls_back_to_a_day_order_when_it_refuses_the_auction_and_records_it():
    seen: list[tuple[str, str]] = []
    broker, gw = make(on_auction_fallback=lambda order, detail: seen.append((order.client_id,
                                                                            detail)))  # fmt: skip
    gw.reject_next = _OPG_REFUSED
    broker.place_order(buy())
    assert [r.tif for _, r in gw.sent] == ["OPG", "DAY"]
    assert seen == [("t1-s1-AAPL.US-buy", "IBKR 201: " + _OPG_REFUSED[1])]
    state = broker.get_order_state("t1-s1-AAPL.US-buy")
    assert state is not None and state.state != "rejected"


def test_a_failing_fallback_record_never_stops_the_order():
    def boom(order, detail):
        raise RuntimeError("state db locked")

    broker, gw = make(on_auction_fallback=boom)
    gw.reject_next = _OPG_REFUSED
    broker.place_order(buy())
    assert [r.tif for _, r in gw.sent] == ["OPG", "DAY"]


def test_paper_does_not_fall_back_for_other_rejections():
    broker, gw = make(on_auction_fallback=lambda *a: pytest.fail("no fallback"))
    gw.reject_next = (201, "Order rejected - reason: insufficient funds")
    with pytest.raises(OrderRejectedError, match="insufficient"):
        broker.place_order(buy())
    assert len(gw.sent) == 1


def test_a_live_gateway_never_falls_back():
    gw = FakeIbGateway(["U7654321"])
    broker, _ = make(gw, mode="live", allow_live=True, stage_lookup=lambda: "live_small",
                     on_auction_fallback=lambda *a: pytest.fail("no fallback"))  # fmt: skip
    gw.reject_next = _OPG_REFUSED
    with pytest.raises(OrderRejectedError, match="OPG"):
        broker.place_order(buy())
    assert len(gw.sent) == 1


def test_the_fallback_can_be_turned_off():
    from stonks.execution.brokers.ibkr.settings import IbkrOrderSettings

    broker, gw = make(order_settings=IbkrOrderSettings(paper_auction_fallback=False))
    gw.reject_next = _OPG_REFUSED
    with pytest.raises(OrderRejectedError):
        broker.place_order(buy())
    assert len(gw.sent) == 1


# ---- REQ-EXEC-STAGE-14: the read-only gateway stage sends nothing --------------------


@pytest.mark.parametrize("mode", ["paper", "live"])
def test_the_read_only_stage_reads_the_gateway_but_sends_no_order(mode):
    gw = FakeIbGateway(["U7654321"] if mode == "live" else ["DU1234567"])
    broker, _ = make(gw, mode=mode, allow_live=True, stage_lookup=lambda: "gateway_readonly")
    assert broker.account_id  # the gateway is read: connect and the account check
    for order in (buy(), buy("t1-s1-AAPL.US-sell", side="sell", position_effect="close")):
        with pytest.raises(LiveTradingRefusedError, match="read-only"):
            broker.place_order(order)
    assert gw.sent == []
