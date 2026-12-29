"""The parts of a value change add up for any book (REQ-PORT-PNL-22). That
alone proves little, since what is left over closes any sum. So a second
property replays a complete ledger, where nothing may be left over."""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from hypothesis import given
from hypothesis import strategies as st

from stonks.insights.value_change import (
    CashMove,
    Line,
    Snapshot,
    SplitEvent,
    TradeEvent,
    explain_change,
)

DAY0 = date(2026, 1, 1)
SYMBOLS = ("A", "B", "C")

quantity = st.floats(-500, 500).map(lambda x: round(x, 3))
price = st.floats(0.5, 900)
rate = st.floats(0.2, 3)
money = st.floats(-50_000, 50_000)
day = st.integers(1, 9).map(lambda n: DAY0 + timedelta(days=n))
symbol = st.sampled_from(SYMBOLS)
line = st.builds(Line, quantity, st.none() | price, st.none() | rate)
lines = st.dictionaries(symbol, line)
trade = st.builds(
    TradeEvent,
    symbol=symbol,
    day=day,
    quantity=quantity,
    price=price,
    rate=st.none() | rate,
    fee=st.floats(0, 50),
    arrival=st.none() | price,
)
split = st.builds(SplitEvent, symbol, day, day, st.sampled_from([0.1, 0.5, 2.0, 3.0]))
move = st.builds(
    CashMove,
    st.sampled_from(["dividend", "cost", "cash", "deposit"]),
    money,
    st.none() | symbol,
)


def _close(got: float, want: float, scale: float) -> None:
    assert got == pytest.approx(want, abs=1e-6 * max(scale, 1.0))


@given(money, money, lines, money, money, lines, st.lists(trade, max_size=8),
       st.lists(split, max_size=3), st.lists(move, max_size=5))  # fmt: skip
def test_the_parts_always_add_up(c0, t0, l0, c1, t1, l1, trades, splits, moves):
    start = Snapshot(DAY0, c0, t0, l0)
    end = Snapshot(DAY0 + timedelta(days=9), c1, t1, l1)
    r = explain_change(start, end, trades=trades, splits=splits, cash=moves)
    scale = 1e6 + sum(abs(t.quantity) * t.price * (t.rate or 1) for t in trades) * 1e3
    _close(r.parts.total, r.change, scale)
    _close(sum(h.parts.total for h in r.holdings) + r.account.total, r.change, scale)
    u = r.unexplained
    _close(u.shares + u.cash + u.prices, r.parts.unexplained, scale)
    _close(r.gain + r.parts.deposits, r.change, scale)


@given(
    st.dictionaries(symbol, st.tuples(quantity, price, rate)),
    st.dictionaries(symbol, st.tuples(price, rate), min_size=3),
    st.lists(trade.filter(lambda t: t.rate is not None), max_size=8),
    st.lists(split, max_size=2, unique_by=lambda s: (s.symbol, s.ex_date)),
    st.lists(move, max_size=5),
)
def test_a_complete_ledger_leaves_nothing_over(held, marks, trades, splits, moves):
    booked = [SplitEvent(s.symbol, s.ex_date, s.ex_date, s.ratio) for s in splits]
    cash, book = 10_000.0, {s: q for s, (q, _, _) in held.items()}
    start_value = cash + sum(q * p * f for q, p, f in held.values())
    events = [(s.ex_date, 0, s) for s in booked] + [(t.day, 1, t) for t in trades]
    for _, _, e in sorted(events, key=lambda x: x[:2]):
        if isinstance(e, SplitEvent):
            book[e.symbol] = book.get(e.symbol, 0.0) * e.ratio
        else:
            book[e.symbol] = book.get(e.symbol, 0.0) + e.quantity
            cash -= e.quantity * e.price * e.rate + e.fee
    cash += sum(m.amount for m in moves)
    end_value = cash + sum(q * marks[s][0] * marks[s][1] for s, q in book.items())
    r = explain_change(
        Snapshot(DAY0, 10_000.0, start_value, {s: Line(*v) for s, v in held.items()}),
        Snapshot(
            DAY0 + timedelta(days=9),
            cash,
            end_value,
            {s: Line(q, *marks[s]) for s, q in book.items()},
        ),
        trades=trades,
        splits=booked,
        cash=moves,
    )
    scale = 1e6 + sum(abs(t.quantity) * t.price * (t.rate or 1) for t in trades) * 1e3
    _close(r.unexplained.shares, 0.0, scale)
    _close(r.unexplained.cash, 0.0, scale)
    _close(r.unexplained.prices, 0.0, scale)
