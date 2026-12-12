"""Round trips of a paper or live book (roadmap 23.3): pairing, sleeves,
excursions, R multiples and exit efficiency."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pandas as pd
import pytest

from stonks.backtest.corporate_actions import CorporateActionRecord
from stonks.journal.trips import Ledger, LedgerFill, LedgerOrder, build_trades

T0 = datetime(2026, 3, 2, 14, 30, tzinfo=UTC)
NOW = datetime(2026, 3, 20, tzinfo=UTC)


def _day(i: int) -> datetime:
    return T0 + timedelta(days=i)


def _fill(
    fid, cid, side, qty, price, day, *, ticker="X.US", fee=0.0, strategy="mom", origin="strategy"
):
    return LedgerFill(
        fill_id=fid,
        client_id=cid,
        ticker=ticker,
        side=side,
        quantity=qty,
        price=price,
        fee=fee,
        filled_at=_day(day),
        strategy_id=strategy if origin == "strategy" else None,
        origin=origin,
    )


def _order(
    cid,
    side="buy",
    *,
    order_type="market",
    stop_price=None,
    protective=False,
    context=None,
    day=0,
    origin="strategy",
    ticker="X.US",
):
    return LedgerOrder(
        client_id=cid,
        ticker=ticker,
        side=side,
        order_type=order_type,
        stop_price=stop_price,
        protective=protective,
        context=context or {},
        created_at=_day(day),
        origin=origin,
    )


def _bars(rows):
    """rows: (day index, high, low, close)"""
    return pd.DataFrame(
        [
            {
                "ticker": "X.US",
                "timestamp": datetime(_day(d).year, _day(d).month, _day(d).day),
                "high": h,
                "low": lo,
                "close": c,
            }
            for d, h, lo, c in rows
        ]
    )


def _ledger(fills, orders=(), actions=()):
    by_id = {o.client_id: o for o in orders}
    for f in fills:
        by_id.setdefault(f.client_id, _order(f.client_id, f.side, origin=f.origin))
    return Ledger(fills=tuple(fills), orders=by_id, corporate_actions=tuple(actions))


def test_a_closed_long_trade_has_pnl_holding_time_excursions_and_efficiency():
    fills = [_fill(1, "b1", "buy", 10, 100.0, 0, fee=1.0), _fill(2, "s1", "sell", 10, 110.0, 3)]
    bars = _bars([(0, 101, 95, 100), (1, 104, 97, 103), (2, 115, 102, 112), (3, 112, 108, 110)])
    [t] = build_trades(_ledger(fills), bars=bars, now=NOW)
    assert (t.trade_id, t.leg_id, t.side, t.sleeve, t.origin) == (
        1,
        "1.1",
        "long",
        "mom",
        "strategy",
    )
    assert not t.is_open
    assert t.pnl == pytest.approx(99.0)
    assert t.holding_days == pytest.approx(3.0)
    assert t.mae_pct == pytest.approx(-0.05)
    assert t.mfe_pct == pytest.approx(0.15)
    # exit at +10% inside a range of -5% .. +15%: 15 of 20 points
    assert t.exit_efficiency == pytest.approx(0.75)
    assert t.r_multiple is None and t.stop_price is None
    assert t.entry_client_id == "b1" and t.exit_client_id == "s1"


def test_short_trade_efficiency_counts_the_fall_as_favourable():
    fills = [_fill(1, "s1", "sell", 5, 50.0, 0), _fill(2, "b1", "buy", 5, 45.0, 2)]
    bars = _bars([(0, 52, 49, 50), (1, 51, 44, 46), (2, 47, 44, 45)])
    [t] = build_trades(_ledger(fills), bars=bars, now=NOW)
    assert t.side == "short"
    assert t.pnl == pytest.approx(25.0)
    assert t.mae_pct == pytest.approx(-0.04)
    assert t.mfe_pct == pytest.approx(0.12)
    assert t.exit_efficiency == pytest.approx((0.10 + 0.04) / 0.16)


def test_partial_exits_are_legs_of_one_trade_and_the_rest_stays_open():
    fills = [
        _fill(7, "b1", "buy", 10, 100.0, 0),
        _fill(8, "s1", "sell", 4, 105.0, 1),
    ]
    bars = _bars([(0, 101, 99, 100), (1, 106, 100, 105), (5, 108, 104, 107)])
    closed, still_open = build_trades(_ledger(fills), bars=bars, now=NOW)
    assert (closed.leg_id, still_open.leg_id) == ("7.1", "7.2")
    assert {closed.trade_id, still_open.trade_id} == {7}
    assert still_open.is_open and still_open.quantity == pytest.approx(6)
    assert still_open.exit_price == pytest.approx(107.0)  # the last close
    assert still_open.exit_at is None and still_open.exit_efficiency is None
    assert still_open.pnl == pytest.approx(42.0)


def test_manual_trades_are_their_own_sleeve():
    fills = [
        _fill(1, "m1", "buy", 3, 10.0, 0, origin="manual"),
        _fill(2, "b1", "buy", 2, 10.0, 0),
        _fill(3, "m2", "sell", 3, 12.0, 1, origin="manual"),
        _fill(4, "s1", "sell", 2, 11.0, 1),
    ]
    trades = build_trades(_ledger(fills), bars=None, now=NOW)
    by_sleeve = {t.sleeve: t for t in trades}
    assert set(by_sleeve) == {"manual", "mom"}
    assert by_sleeve["manual"].origin == "manual"
    assert by_sleeve["manual"].pnl == pytest.approx(6.0)
    assert by_sleeve["mom"].pnl == pytest.approx(2.0)
    assert by_sleeve["manual"].exit_trigger == "manual"


def test_r_multiple_from_the_protective_stop_placed_for_the_entry():
    fills = [_fill(1, "b1", "buy", 10, 100.0, 0), _fill(2, "b1:stop", "sell", 10, 95.0, 2)]
    orders = [
        _order("b1"),
        _order(
            "b1:stop",
            "sell",
            order_type="stop",
            stop_price=95.0,
            protective=True,
            context={"trigger": "stop", "entry_client_id": "b1"},
            day=1,
        ),
    ]
    bars = _bars([(0, 101, 99, 100), (1, 100, 96, 97), (2, 97, 94, 95)])
    [t] = build_trades(_ledger(fills, orders), bars=bars, now=NOW)
    assert t.stop_price == pytest.approx(95.0)
    assert t.stop_source == "protective_stop"
    assert t.risk_amount == pytest.approx(50.0)
    assert t.r_multiple == pytest.approx(-1.0)
    assert t.mae_r == pytest.approx(-1.2)
    assert t.exit_trigger == "stop"


def test_r_multiple_from_a_plan_on_the_entry_order():
    fills = [
        _fill(1, "m1", "buy", 10, 100.0, 0, origin="manual"),
        _fill(2, "m2", "sell", 10, 104.0, 1, origin="manual"),
    ]
    orders = [
        _order(
            "m1",
            origin="manual",
            context={"trigger": "manual", "plan": {"stop": 98.0, "target": 106.0}},
        )
    ]
    [t] = build_trades(_ledger(fills, orders), bars=None, now=NOW)
    assert t.stop_source == "order_plan"
    assert t.r_multiple == pytest.approx(2.0)
    assert t.target_price == pytest.approx(106.0)


def test_r_multiple_from_the_manual_ticket_plan():
    """The manual ticket (23.4) writes its plan at the top of the decision
    context: stop_price, target_price and entry_price."""
    fills = [
        _fill(1, "m1", "buy", 10, 100.0, 0, origin="manual"),
        _fill(2, "m2", "sell", 10, 104.0, 1, origin="manual"),
    ]
    context = {"trigger": "manual", "entry_price": 100.0, "stop_price": 98.0, "target_price": 106.0}
    orders = [_order("m1", origin="manual", context=context)]
    [t] = build_trades(_ledger(fills, orders), bars=None, now=NOW)
    assert t.stop_source == "order_plan"
    assert t.r_multiple == pytest.approx(2.0)
    assert t.target_price == pytest.approx(106.0)


def test_a_stop_on_the_wrong_side_gives_no_r():
    fills = [
        _fill(1, "m1", "buy", 10, 100.0, 0, origin="manual"),
        _fill(2, "m2", "sell", 10, 104.0, 1, origin="manual"),
    ]
    orders = [_order("m1", origin="manual", context={"plan": {"stop": 101.0}})]
    [t] = build_trades(_ledger(fills, orders), bars=None, now=NOW)
    assert t.stop_price is None and t.r_multiple is None


def test_a_split_rescales_the_lot_and_its_excursions():
    fills = [_fill(1, "b1", "buy", 10, 100.0, 0), _fill(2, "s1", "sell", 20, 55.0, 2)]
    split = CorporateActionRecord(
        timestamp=datetime(2026, 3, 3, tzinfo=UTC),
        ticker="X.US",
        kind="split",
        value=2.0,
        quantity_before=10,
        quantity_after=20,
        cash_delta=0.0,
    )
    bars = _bars([(0, 102, 98, 100), (1, 52, 49, 50), (2, 56, 50, 55)])
    [t] = build_trades(_ledger(fills, actions=[split]), bars=bars, now=NOW)
    assert t.quantity == pytest.approx(20)
    assert t.entry_price == pytest.approx(50.0)
    assert t.pnl == pytest.approx(100.0)
    assert t.mae_pct == pytest.approx(-0.02)


def test_option_contracts_are_left_out():
    fills = [_fill(1, "o1", "buy", 1, 3.0, 0, ticker="AAPL.US:2026-06-19:C:150")]
    assert build_trades(_ledger(fills), bars=None, now=NOW) == []


# ---- outside trades, coverage of bars and the open-leg mark -----------------------


def _outside(activity_id, side, qty, price, day, *, source="import", currency=None):
    from stonks.connections.outside_trades import ACTIVITY_ID_BASE

    return LedgerFill(
        fill_id=ACTIVITY_ID_BASE + activity_id,
        client_id=f"activity:{activity_id}",
        ticker="X.US",
        side=side,
        quantity=qty,
        price=price,
        fee=0.0,
        filled_at=_day(day),
        strategy_id=None,
        origin="manual",
        source=source,
        currency=currency,
    )


def test_outside_trades_pair_with_stonks_fills_under_their_own_ids():
    """REQ-BOOKS-JRN-14, JRN-23: an imported sell closes a lot a Stonks fill
    opened, an imported buy opens its own trade, and an activity whose row
    id equals a fill id still gets an id of its own."""
    fills = [
        _fill(1, "b1", "buy", 10, 100.0, 0),
        _outside(1, "sell", 10, 110.0, 2),
        _outside(2, "buy", 5, 50.0, 3, source="broker"),
        _outside(3, "sell", 5, 55.0, 4, source="broker"),
    ]
    trades = build_trades(_ledger(fills), bars=None, now=NOW)
    by_id = {t.trade_id: t for t in trades}
    assert set(by_id) == {1, 1_000_000_000_002}
    stonks, broker = by_id[1], by_id[1_000_000_000_002]
    assert (stonks.source, stonks.sleeve, stonks.pnl) == ("stonks", "mom", pytest.approx(100.0))
    assert stonks.exit_client_id == "activity:1"
    assert (broker.source, broker.sleeve, broker.origin) == ("broker", "manual", "manual")
    assert broker.pnl == pytest.approx(25.0)
    assert broker.leg_id == "1000000000002.1"


def test_a_leg_with_a_missing_bar_has_no_excursions_and_says_why():
    """REQ-BOOKS-JRN-25: a week without bars inside the holding period."""
    fills = [_fill(1, "b1", "buy", 10, 100.0, 0), _fill(2, "s1", "sell", 10, 110.0, 12)]
    bars = _bars([(0, 101, 95, 100), (1, 104, 97, 103), (11, 115, 102, 112), (12, 112, 108, 110)])
    [t] = build_trades(_ledger(fills), bars=bars, now=NOW)
    assert (t.mae_pct, t.mfe_pct, t.exit_efficiency) == (None, None, None)
    assert t.excursions_missing == "partial_bars"
    assert t.pnl == pytest.approx(100.0)


def test_a_leg_without_bars_on_its_exit_day_has_no_excursions():
    fills = [_fill(1, "b1", "buy", 10, 100.0, 0), _fill(2, "s1", "sell", 10, 110.0, 3)]
    bars = _bars([(0, 101, 95, 100), (1, 104, 97, 103), (2, 115, 102, 112)])
    [t] = build_trades(_ledger(fills), bars=bars, now=NOW)
    assert t.mae_pct is None and t.excursions_missing == "partial_bars"


def test_a_leg_with_no_bars_at_all_says_so():
    fills = [_fill(1, "b1", "buy", 10, 100.0, 0), _fill(2, "s1", "sell", 10, 110.0, 3)]
    [t] = build_trades(_ledger(fills), bars=None, now=NOW)
    assert t.mae_pct is None and t.excursions_missing == "no_bars"


def test_a_weekend_is_not_a_gap():
    """2026-03-06 is a Friday and 03-09 a Monday."""
    fills = [_fill(1, "b1", "buy", 10, 100.0, 4), _fill(2, "s1", "sell", 10, 110.0, 7)]
    bars = _bars([(4, 101, 95, 100), (7, 112, 108, 110)])
    [t] = build_trades(_ledger(fills), bars=bars, now=NOW)
    assert t.excursions_missing is None
    assert t.mae_pct == pytest.approx(-0.05)


def test_an_open_leg_is_marked_at_the_latest_close_with_its_date():
    """REQ-BOOKS-JRN-26."""
    fills = [_fill(1, "b1", "buy", 10, 100.0, 0)]
    days = [(d, 101 + d, 99, 100 + d) for d in range(18)]
    [t] = build_trades(_ledger(fills), bars=_bars(days), now=NOW)
    assert t.is_open
    assert t.exit_price == pytest.approx(117.0)
    assert t.mark_date == _day(17).date()
    assert t.pnl == pytest.approx(170.0)
    assert t.excursions_missing is None


def test_an_open_leg_without_a_close_has_no_mark_date():
    fills = [_fill(1, "b1", "buy", 10, 100.0, 0)]
    [t] = build_trades(_ledger(fills), bars=None, now=NOW)
    assert t.is_open and t.mark_date is None


@pytest.mark.parametrize(
    ("exit_cid", "context", "trigger"),
    [
        # the tick's risk rules record their trigger on the order
        ("2026-03-03:none:X.US:sell", {"trigger": "risk_rule"}, "risk_rule"),
        # a rule's own order with no recorded trigger (an intraday loss flatten)
        ("2026-03-03:risk.intraday_loss:X.US:sell:1530", None, "risk_rule"),
        # the intraday engine's flatten order under a halt
        ("2026-03-03:flatten:X.US:sell", None, "halt"),
        # an order a halt records as its trigger
        ("2026-03-03:x:X.US:sell", {"trigger": "halt"}, "halt"),
    ],
)
def test_risk_rule_and_halt_exits_never_read_as_by_hand(exit_cid, context, trigger):
    """REQ-BOOKS-INT-3: kill switch, circuit breaker, halt and risk rule
    exits are named risk_rule or halt, never manual."""
    fills = [
        _fill(1, "b1", "buy", 10, 100.0, 0),
        _fill(2, exit_cid, "sell", 10, 95.0, 1, strategy=None),
    ]
    orders = [_order(exit_cid, "sell", context=context, day=1)]
    [t] = build_trades(_ledger(fills, orders), bars=None, now=NOW)
    assert t.exit_trigger == trigger


def test_an_exit_with_no_strategy_and_no_person_is_a_risk_rule():
    fills = [
        _fill(1, "b1", "buy", 10, 100.0, 0),
        _fill(2, "rule-exit", "sell", 10, 95.0, 1, strategy=None),
    ]
    [t] = build_trades(_ledger(fills), bars=None, now=NOW)
    assert t.exit_trigger == "risk_rule"
