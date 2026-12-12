"""Manual stop and stop-limit orders with a time in force (REQ-EXEC-MAN-13)
and the share-count confirmation (REQ-EXEC-MAN-14), on a tmp lake and
state. UP.US closes at 100."""

from __future__ import annotations

import pytest

from stonks.production.fat_finger import FatFingerSettings
from stonks.production.manual import (
    LargeOrderUnconfirmed,
    ManualOrderRefused,
    place_manual_order,
)
from tests.unit import test_manual_orders as base
from tests.unit.test_manual_orders import NOW, WorkingBroker, _book, _order

lake, state, owner, portfolio_id, tick = (
    base.lake, base.state, base.owner, base.portfolio_id, base.tick,
)  # fmt: skip


def place(state, lake, tick, book, order, **kw):
    return place_manual_order(state, lake, order, book, tick, now=NOW, **kw)


# ---- REQ-EXEC-MAN-13 -------------------------------------------------------------------


def test_man13_a_buy_stop_goes_to_the_broker_with_its_trigger_and_tif(
    state, lake, tick, portfolio_id, owner
):
    broker = WorkingBroker()
    book = _book(portfolio_id, owner, broker=broker)
    sent: list = []
    real = broker.place_order
    broker.place_order = lambda o: (sent.append(o), real(o))[1]
    out = place(
        state,
        lake,
        tick,
        book,
        _order(portfolio_id, owner, order_type="stop", trigger_price=105.0, time_in_force="gtc"),
    )
    assert out.status == "pending"
    [order] = sent
    assert (order.order_type, order.stop_price, order.limit_price) == ("stop", 105.0, None)
    assert order.time_in_force == "gtc"
    row = state.sql("SELECT * FROM orders WHERE client_id = ?", [out.client_id])[0]
    assert (row["order_type"], row["stop_price"], row["time_in_force"]) == ("stop", 105.0, "gtc")


def test_man13_a_stop_limit_carries_both_prices(state, lake, tick, portfolio_id, owner):
    broker = WorkingBroker()
    book = _book(portfolio_id, owner, broker=broker)
    out = place(
        state,
        lake,
        tick,
        book,
        _order(
            portfolio_id,
            owner,
            order_type="stop_limit",
            trigger_price=104.0,
            limit_price=104.5,
            time_in_force="day",
        ),
    )
    row = state.sql("SELECT * FROM orders WHERE client_id = ?", [out.client_id])[0]
    assert (row["order_type"], row["stop_price"], row["limit_price"]) == (
        "stop_limit",
        104.0,
        104.5,
    )
    assert row["time_in_force"] == "day"


@pytest.mark.parametrize(
    ("kw", "field", "match"),
    [
        ({"order_type": "stop"}, "trigger_price", "needs a trigger price"),
        (
            {"order_type": "stop", "trigger_price": 105.0, "limit_price": 106.0},
            "limit_price",
            "takes no limit price",
        ),
        ({"order_type": "stop_limit", "trigger_price": 105.0}, "limit_price", "needs a limit"),
        ({"order_type": "market", "trigger_price": 105.0}, "trigger_price", "takes no trigger"),
        ({"order_type": "stop", "trigger_price": 95.0}, "trigger_price", "above the latest"),
        (
            {"order_type": "stop_limit", "trigger_price": 105.0, "limit_price": 104.0},
            "limit_price",
            "at or above the trigger",
        ),
        ({"order_type": "limit", "limit_price": 99.0, "time_in_force": "gtc"}, "time_in_force",
         "only for stop"),
    ],
)  # fmt: skip
def test_man13_bad_tickets_are_refused_and_name_the_field(
    state, lake, tick, portfolio_id, owner, kw, field, match
):
    book = _book(portfolio_id, owner, broker=WorkingBroker())
    with pytest.raises(ManualOrderRefused, match=match) as err:
        place(state, lake, tick, book, _order(portfolio_id, owner, **kw), preview=True)
    assert err.value.field == field


def test_man13_a_sell_stop_triggers_below_the_close(state, lake, tick, portfolio_id, owner):
    broker = WorkingBroker()
    broker.portfolio.positions["UP.US"] = 10.0
    book = _book(portfolio_id, owner, broker=broker)
    with pytest.raises(ManualOrderRefused, match="below the latest"):
        place(
            state,
            lake,
            tick,
            book,
            _order(portfolio_id, owner, side="sell", order_type="stop", trigger_price=101.0),
            preview=True,
        )
    out = place(
        state,
        lake,
        tick,
        book,
        _order(portfolio_id, owner, side="sell", order_type="stop", trigger_price=90.0),
        preview=True,
    )
    assert out.status == "preview"


def test_man13_a_simulated_book_refuses_a_stop(state, lake, tick, portfolio_id, owner):
    with pytest.raises(ManualOrderRefused, match="rests at a broker") as err:
        place(
            state,
            lake,
            tick,
            _book(portfolio_id, owner),
            _order(portfolio_id, owner, order_type="stop", trigger_price=105.0),
        )
    assert err.value.field == "order_type"


# ---- REQ-EXEC-MAN-14 -------------------------------------------------------------------


def test_man14_many_shares_need_the_typed_amount_and_the_refusal_names_the_size(
    state, lake, tick, portfolio_id, owner
):
    book = _book(
        portfolio_id,
        owner,
        fat_finger=FatFingerSettings(equity_share=None, median_multiple=None, max_shares=5.0),
    )
    with pytest.raises(LargeOrderUnconfirmed, match="6 shares") as err:
        place(state, lake, tick, book, _order(portfolio_id, owner, quantity=6.0))
    assert err.value.large.quantity == 6.0
    out = place(
        state, lake, tick, book, _order(portfolio_id, owner, quantity=6.0, confirm_amount=600.0)
    )
    assert out.status == "filled"
