"""Every intraday order goes through the price band just before it is sent
(REQ-ADV-ROUTER-7), with the settings the daily trading run uses."""

from __future__ import annotations

import pytest

from stonks.config import RiskPolicy
from stonks.core.types import Order, Portfolio
from stonks.engine.price_collar import PriceCollar, band_is_on
from stonks.engine.router import IntradayRouter
from stonks.engine.sessions import FLATTEN_STRATEGY_ID
from stonks.engine.sim_broker import IntradaySimBroker
from stonks.execution.brokers.base import OrderRejectedError
from tests.fixtures.risk_rules import policy
from tests.unit.engine.engine_fixtures import book, day_frame, record, replay_process
from tests.unit.engine.minute_lake import DAYS, minute_lake
from tests.unit.engine.test_router import PF, buy, clock, close_of, order_row, same_day, sbar

__all__ = ["clock"]

BAND = policy(price_band={"band_pct": 0.02, "delayed_band_pct": 0.01, "max_gap_pct": 0.05})


def collar(pol: RiskPolicy = BAND, marks=None, positions=None) -> PriceCollar:
    return PriceCollar(
        pol,
        portfolio=lambda: Portfolio(cash=1e6, positions=positions or {}),
        marks=lambda: {"A.US": 10.0} if marks is None else marks,
        portfolio_id=PF,
    )


def sell(**kw) -> Order:
    return Order("s1", "A.US", "sell", 5.0, **kw)


def test_a_market_order_leaves_as_a_limit_at_the_tighter_band():
    got = collar()(buy())
    assert (got.order_type, got.limit_price) == ("limit", pytest.approx(10.1))


def test_a_limit_is_tightened_and_never_loosened():
    assert collar()(buy(order_type="limit", limit_price=12.0)).limit_price == pytest.approx(10.1)
    assert collar()(buy(order_type="limit", limit_price=9.5)).limit_price == 9.5


def test_an_open_far_from_the_last_price_is_refused():
    with pytest.raises(OrderRejectedError, match="price band"):
        collar()(buy(decision_price=8.0))


def test_an_open_with_no_price_is_refused_and_a_close_goes():
    with pytest.raises(OrderRejectedError, match="price band"):
        collar(marks={})(buy())
    order = sell(position_effect="close")
    assert collar(marks={})(order) == order


def test_a_band_that_raises_refuses_an_open_and_lets_a_close_go():
    def broken():
        raise RuntimeError("no marks")

    bad = PriceCollar(BAND, portfolio=lambda: Portfolio(cash=0.0), marks=broken)
    with pytest.raises(OrderRejectedError, match="could not be checked"):
        bad(buy())
    for order in (sell(position_effect="close"), sell()):
        assert bad(order) == order


def test_a_flatten_order_goes_as_the_session_built_it():
    # the last-minute flatten is a market order on purpose, so the book is
    # flat at the close, and an earlier attempt carries its own tight collar
    flat = sell(strategy_id=FLATTEN_STRATEGY_ID, position_effect="close")
    assert collar()(flat) == flat
    assert collar(marks={})(flat) == flat
    limit = sell(
        strategy_id=FLATTEN_STRATEGY_ID,
        position_effect="close",
        order_type="limit",
        limit_price=9.0,
    )
    assert collar()(limit) == limit


def test_the_band_is_off_without_a_width_or_with_risk_off():
    assert band_is_on(BAND)
    assert not band_is_on(policy(price_band={"band_pct": None}))
    assert not band_is_on(BAND.model_copy(update={"enabled": False}))


# ---- in the router ------------------------------------------------------------------


def _router(state, clock, guard):
    broker = IntradaySimBroker(
        Portfolio(cash=1_000_000.0, positions={}), clock=clock, session_key=same_day
    )
    router = IntradayRouter(broker, state, portfolio_id=PF, clock=clock, collar=guard)
    router.start()
    return router


def test_the_router_sends_the_banded_order_and_records_its_limit(state, clock):
    router = _router(state, clock, collar())
    [ack] = router.route([buy()])
    assert ack.accepted
    row = order_row(state, "c1")
    assert (row["order_type"], row["limit_price"]) == ("limit", pytest.approx(10.1))
    # the next bar opens past the limit: the runaway market order would have filled
    router.on_bar_close(close_of(1, sbar(1, open_=14.0)))
    assert state.sql("SELECT COUNT(*) AS n FROM fills")[0]["n"] == 0


def test_a_refused_order_never_reaches_the_broker(state, clock):
    router = _router(state, clock, collar())
    heard = []
    router.on_reject = heard.append
    [ack] = router.route([buy(decision_price=8.0)])
    assert ack.status == "rejected" and not ack.accepted
    assert router.broker.get_order_state("c1") is None
    row = order_row(state, "c1")
    assert row["state"] == "rejected"
    # the owner reads that Stonks held it back, not the broker
    assert row["status_reason"].startswith("Stonks did not send this order.")
    # the alert stands alone, so it also names the order
    [told] = heard
    assert told.reason.startswith("Stonks did not send this order to buy A.US.")


# ---- in the engine ------------------------------------------------------------------


def test_the_engine_bands_the_orders_of_a_book_with_a_risk_policy(state, tmp_path):
    from dataclasses import replace

    lake = minute_lake()
    try:
        recording = record(day_frame(DAYS[0]), tmp_path)
        plain = book(PF)
        banded = replace(plain, spec=replace(plain.spec, risk=BAND))
        replay_process(lake, state, recording, [banded]).run()
        kinds = {
            r["order_type"]
            for r in state.sql(
                "SELECT DISTINCT order_type FROM orders WHERE portfolio_id = ?", [PF]
            )
        }
        assert kinds == {"limit"}
    finally:
        lake.close()
