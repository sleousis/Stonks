"""The gap between a real-money result and its replayed test, split by cause
from the portfolio's own ledger (REQ-LEAD-GAP-10, -11).

Each test plants one cause in the ledger of a portfolio whose replay is
known, and finds it in its own part within 1 basis point."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, timedelta

import pytest

from stonks.accounts.audit import AuditLog
from stonks.core.clock import FixedClock
from stonks.core.types import Fill
from stonks.core.types import Portfolio as Book
from stonks.insights.return_gap import month_gaps
from stonks.production.live.gap_sessions import gap_days, split_record
from stonks.production.live.record import RecordDay, ReplayRun, store_record_day
from stonks.production.live.stages import change_stage

PF = "pf_default"
# Monday to Thursday. The decision for a session is made on the one before.
D0, D1, D2, D3 = (date(2027, 3, 1) + timedelta(days=i) for i in range(4))
CLOSES = {
    "AAA": {D0: 100.0, D1: 102.0, D2: 105.0, D3: 108.0},
    "BBB": {D0: 50.0, D1: 51.0, D2: 49.0, D3: 52.0},
}
CASH = 100_000.0


class Market:
    """Known closes, one rate series and corporate actions."""

    def __init__(self, rates: Mapping[date, float] | None = None, actions=()) -> None:
        self.rates = rates or {}
        self.events = list(actions)
        self.prices = {t: dict(v) for t, v in CLOSES.items()}

    def closes(self, tickers: Sequence[str], start: date, end: date):
        return {t: {d: c for d, c in self.prices[t].items() if d <= end} for t in tickers}

    def unit(self, ticker: str, day: date) -> float:
        return self.rates.get(day, 1.0)

    rate = unit

    def actions(self, tickers: Sequence[str], start: date, end: date):
        return [a for a in self.events if a[0] in tickers and start < a[1] <= end]


def _at(day: date, hour: int = 14) -> datetime:
    return datetime(day.year, day.month, day.day, hour, 30, tzinfo=UTC)


def _to_live(state) -> None:
    for s in ("gateway_readonly", "broker_paper", "live_small"):
        change_stage(state, PF, s, actor="user:o", reason="up",
                     gate_report={"target": s, "passed": True},
                     clock=FixedClock(_at(D0)))  # fmt: skip


def _snapshots(state, values: Mapping[date, float], *, cash: float = CASH, held=None) -> None:
    for i, (day, value) in enumerate(values.items()):
        state.execute(
            "INSERT INTO portfolio_snapshots (tick_id, portfolio_id, as_of, taken_at, cash,"
            " positions_json, total_value) VALUES (NULL, ?, ?, ?, ?, ?, ?)",
            [PF, day.isoformat(), f"{day.isoformat()}T21:00:00+00:00",
             cash if i == 0 else 0.0, json.dumps(held or {}), value],
        )  # fmt: skip


def _ticket(state, cid, ticker, side, qty, decided: date, status="filled", decided_at="x") -> None:
    state.execute(
        "INSERT INTO order_tickets (id, portfolio_id, as_of, client_id, ticker, side, quantity,"
        " order_json, status, submit_after, expires_at, decided_by, decided_at,"
        " decision_reason, created_at, updated_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, '{}', ?, 'x', 'x', 'user:o', ?, 'no', 'x', 'x')",
        [f"tkt_{cid}", PF, decided.isoformat(), cid, ticker, side, qty, status, decided_at],
    )


def _order(state, cid, ticker, side, qty, day: date, *, origin="strategy", parent=None,
           context=None) -> None:  # fmt: skip
    state.execute(
        "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status, portfolio_id,"
        " created_at, updated_at, origin, parent_client_id, decision_context_json)"
        " VALUES (?, ?, ?, ?, 'market', 'filled', ?, ?, 'x', ?, ?, ?)",
        [cid, ticker, side, qty, PF, _at(day).isoformat(), origin, parent,
         json.dumps(context) if context else None],
    )  # fmt: skip


def _fill(state, cid, ticker, qty, price, day: date, fee=0.0) -> None:
    state.execute(
        "INSERT INTO fills (order_client_id, ticker, quantity, price, fee, filled_at,"
        " portfolio_id) VALUES (?, ?, ?, ?, ?, ?, ?)",
        [cid, ticker, qty, price, fee, _at(day).isoformat(), PF],
    )


def _replay(*fills: tuple[date, str, str, float, float, float], start: Book | None = None,
            rates: Mapping[date, float] | None = None):  # fmt: skip
    """The replay's value per session from what it filled, in the
    portfolio's currency (``rates`` value its holdings, as its fills are)."""
    book = Book(
        cash=start.cash if start else CASH, positions=dict(start.positions if start else {})
    )
    curve, out = [], []
    for day in (D0, D1, D2, D3):
        for d, ticker, side, qty, price, fee in fills:
            if d == day:
                fill = Fill(f"r{len(out)}", ticker, qty, price, fee, _at(day), side)
                book.apply_fill(fill)
                out.append(fill)
        curve.append(
            book.cash
            + sum(
                q * CLOSES[t][day] * (rates or {}).get(day, 1.0) for t, q in book.positions.items()
            )
        )
    return ReplayRun((D0, D1, D2, D3), tuple(curve), tuple(out))


def _split(state, run, market=None):
    splits = split_record(state, PF, run, market or Market(), first_day=D0,
                          clock=FixedClock(_at(D3, 22)))  # fmt: skip
    assert gap_days(state, PF) == splits  # stored as returned
    (month,) = month_gaps(splits)
    assert sum(month.parts_bps.values()) == pytest.approx(month.gap_bps)
    return month


def _bps(money: float) -> float:
    return money / CASH * 1e4


BUY_AAA = (D1, "AAA", "buy", 100.0, 101.0, 1.0)


def test_the_same_trades_leave_no_gap(state):
    _to_live(state)
    run = _replay(BUY_AAA)
    _snapshots(state, dict(zip(run.dates, run.curve, strict=True)))
    _ticket(state, "a", "AAA", "buy", 100, D0)
    _order(state, "a", "AAA", "buy", 100, D1)
    _fill(state, "a", "AAA", 100, 101.0, D1, fee=1.0)
    month = _split(state, run)
    assert month.gap_bps == pytest.approx(0.0, abs=1e-6)
    assert all(abs(v) < 1e-6 for v in month.parts_bps.values()) and month.explained


def test_a_fee_a_missed_fill_and_a_late_price_from_the_ledger(state):
    _to_live(state)
    run = _replay(
        BUY_AAA, (D1, "BBB", "buy", 200.0, 50.5, 1.0), (D2, "AAA", "sell", 40.0, 105.0, 0.0)
    )
    # the real book: a 26 fee on AAA, no fill of BBB, AAA sold 1.00 too low
    real = {D0: CASH}
    real[D1] = CASH - 100 * 101.0 - 26.0 + 100 * 102.0
    real[D2] = CASH - 100 * 101.0 - 26.0 + 40 * 104.0 + 60 * 105.0
    real[D3] = CASH - 100 * 101.0 - 26.0 + 40 * 104.0 + 60 * 108.0
    _snapshots(state, real)
    _ticket(state, "a", "AAA", "buy", 100, D0)
    _order(state, "a.s01", "AAA", "buy", 60, D1, parent="a")  # two slices of one ticket
    _order(state, "a.s02", "AAA", "buy", 40, D1, parent="a")
    _fill(state, "a.s01", "AAA", 60, 101.0, D1, fee=20.0)
    _fill(state, "a.s02", "AAA", 40, 101.0, D1, fee=6.0)
    _ticket(state, "b", "BBB", "buy", 200, D0, status="unfilled")
    _ticket(state, "c", "AAA", "sell", 40, D1)
    _order(state, "c", "AAA", "sell", 40, D2)
    _fill(state, "c", "AAA", 40, 104.0, D2)
    month = _split(state, run)
    assert month.parts_bps["costs"] == pytest.approx(_bps(-25.0 + 1.0), abs=1.0)
    assert month.parts_bps["not_filled"] == pytest.approx(_bps(-200 * (52.0 - 50.5)), abs=1.0)
    assert month.parts_bps["price"] == pytest.approx(_bps(-40.0), abs=1.0)
    assert month.parts_bps["unexplained"] == pytest.approx(0.0, abs=1.0)
    assert month.verdict == "Explained"


@pytest.mark.parametrize(
    ("plant", "part"),
    [
        ("rejected_ticket", "halts_and_people"),
        ("nobody_approved", "halts_and_people"),
        ("refused", "blocked_or_rounded"),
        ("risk_rule", "blocked_or_rounded"),
        ("halt_step", "halts_and_people"),
        ("halt_row", "halts_and_people"),
        ("changed", "halts_and_people"),
        ("nothing", "unexplained"),
    ],
)
def test_why_an_order_never_went_out(state, plant, part):
    _to_live(state)
    run = _replay((D2, "AAA", "buy", 100.0, 103.0, 0.0))
    _snapshots(state, {D0: CASH, D1: CASH, D2: CASH, D3: CASH})
    if plant == "rejected_ticket":
        _ticket(state, "a", "AAA", "buy", 100, D1, status="rejected")
    elif plant == "nobody_approved":
        _ticket(state, "a", "AAA", "buy", 100, D1, status="expired", decided_at=None)
    elif plant == "refused":
        _ticket(state, "a", "AAA", "buy", 100, D1, status="failed")
    elif plant in ("risk_rule", "halt_step"):
        state.execute(
            "INSERT INTO trade_decisions (tick_id, portfolio_id, as_of, ticker, step, outcome)"
            " VALUES ('t1', ?, ?, 'AAA', ?, 'kept_out')",
            [PF, D1.isoformat(), "halt" if plant == "halt_step" else "risk_rule"],
        )
    elif plant == "halt_row":
        state.execute(
            "INSERT INTO risk_halts (kind, scope, portfolio_id, halt, reason, tripped_by,"
            " tripped_at) VALUES ('kill', 'portfolio', ?, 'all', 'news', 'user:o', ?)",
            [PF, _at(D1).isoformat()],
        )
    elif plant == "changed":
        AuditLog(state).record("user:o", "live.allocation_set", "portfolio", PF, portfolio_id=PF,
                               details={"reason": "less"}, at=_at(D1, 9))  # fmt: skip
    month = _split(state, run)
    lost = _bps(-100 * (108.0 - 103.0))
    assert month.parts_bps[part] == pytest.approx(lost, abs=1.0)
    others = {p: v for p, v in month.parts_bps.items() if p != part}
    assert all(abs(v) < 1.0 for v in others.values()), others


def test_a_fraction_of_a_share_is_rounding(state):
    _to_live(state)
    run = _replay((D1, "AAA", "buy", 99.6, 101.0, 0.0))
    filled = 99.0
    _snapshots(state, {D0: CASH, **{d: CASH + filled * (CLOSES["AAA"][d] - 101.0)
                                    for d in (D1, D2, D3)}})  # fmt: skip
    _ticket(state, "a", "AAA", "buy", 99, D0)
    _order(state, "a", "AAA", "buy", 99, D1)
    _fill(state, "a", "AAA", 99, 101.0, D1)
    month = _split(state, run)
    assert month.parts_bps["blocked_or_rounded"] == pytest.approx(_bps(-0.6 * 7.0), abs=0.01)
    assert month.parts_bps["unexplained"] == pytest.approx(0.0, abs=0.01)


def test_an_order_by_hand_and_a_stop_have_their_own_parts(state):
    _to_live(state)
    held = Book(cash=CASH, positions={"AAA": 100.0})
    run = _replay(start=held)
    hand = {D1: 0.0, D2: 10 * (49.0 - 50.0), D3: 10 * (52.0 - 50.0)}
    stop = {D3: 100 * (106.0 - 108.0)}  # the stop sold at 106, the close is 108
    _snapshots(
        state,
        {d: CASH + 100 * CLOSES["AAA"][d] + hand.get(d, 0.0) + stop.get(d, 0.0)
         for d in (D0, D1, D2, D3)},
        held={"AAA": 100.0},
    )  # fmt: skip
    _order(state, "m", "BBB", "buy", 10, D2, origin="manual")
    _fill(state, "m", "BBB", 10, 50.0, D2)
    _order(state, "s", "AAA", "sell", 100, D3, context={"trigger": "stop"})
    _fill(state, "s", "AAA", 100, 106.0, D3)
    month = _split(state, run)
    base = CASH + 100 * 100.0
    assert month.parts_bps["halts_and_people"] == pytest.approx(20.0 / base * 1e4, abs=0.1)
    assert month.parts_bps["blocked_or_rounded"] == pytest.approx(-200.0 / base * 1e4, abs=0.1)
    assert month.parts_bps["unexplained"] == pytest.approx(0.0, abs=0.1)


def test_a_deposit_scales_the_replay_and_waiting_cash_is_a_persons_cause(state):
    _to_live(state)
    run = _replay(start=Book(cash=0.0, positions={"AAA": 1000.0}))
    a = CLOSES["AAA"]
    # 1,000 AAA, then 102,000 more on D2 that buys nothing: the replay has
    # twice the shares from then on
    _snapshots(state, {D0: 1000 * a[D0], D1: 1000 * a[D1], D2: 1000 * a[D2] + 102_000,
                       D3: 1000 * a[D3] + 102_000}, cash=0.0, held={"AAA": 1000.0})  # fmt: skip
    state.execute(
        "INSERT INTO portfolio_cash_flows (portfolio_id, flow_date, kind, amount, note,"
        " created_at, created_by) VALUES (?, ?, 'deposit', 102000, '', 'x', 'user:o')",
        [PF, D2.isoformat()],
    )
    month = _split(state, run)
    assert month.gap_bps == pytest.approx(-1000 * (108.0 - 102.0) / 100_000 * 1e4)
    assert month.parts_bps["halts_and_people"] == pytest.approx(month.gap_bps, abs=0.1)
    assert month.parts_bps["unexplained"] == pytest.approx(0.0, abs=0.1)


def test_a_share_split_and_a_dividend_leave_nothing_unexplained(state):
    _to_live(state)
    # the replay buys 100, the real book only 60 (unfilled 40). Then AAA
    # splits 2 for 1 on D2 and pays 0.50 a share on D3.
    after = {D0: 100.0, D1: 102.0, D2: 52.5, D3: 54.0}
    market = Market(actions=[("AAA", D2, "split", 2.0), ("AAA", D3, "dividend", 0.5)])
    market.prices["AAA"] = after

    def book(qty: float) -> dict[date, float]:
        cash = CASH - qty * 101.0
        return {D0: CASH, D1: cash + qty * 102.0, D2: cash + 2 * qty * 52.5,
                D3: cash + 2 * qty * (54.0 + 0.5)}  # fmt: skip

    replayed = book(100.0)
    run = ReplayRun(tuple(replayed), tuple(replayed.values()),
                    (Fill("r", "AAA", 100.0, 101.0, 0.0, _at(D1), "buy"),))  # fmt: skip
    _snapshots(state, book(60.0))
    _ticket(state, "a", "AAA", "buy", 100, D0)
    _order(state, "a", "AAA", "buy", 100, D1)
    _fill(state, "a", "AAA", 60, 101.0, D1)
    month = _split(state, run, market)
    assert month.parts_bps["not_filled"] == pytest.approx(_bps(-40 * (109.0 - 101.0)), abs=0.1)
    assert month.parts_bps["unexplained"] == pytest.approx(0.0, abs=0.1)


RATES = {D0 - timedelta(days=1): 0.90, D0: 0.90, D1: 0.91, D2: 0.90, D3: 0.93}


def test_an_exchange_rate_moves_two_equal_books_alike(state):
    """A euro book that holds dollar shares, and so does its replay
    (REQ-LAB-DATA-15): the rate is no gap between them."""
    _to_live(state)
    run = _replay(start=Book(cash=0.0, positions={"AAA": 1000.0}), rates=RATES)
    _snapshots(state, {d: 1000 * CLOSES["AAA"][d] * RATES[d] for d in (D0, D1, D2, D3)},
               cash=0.0, held={"AAA": 1000.0})  # fmt: skip
    month = _split(state, run, Market(RATES))
    assert month.gap_bps == pytest.approx(0.0, abs=1e-6)
    assert all(abs(v) < 1e-6 for v in month.parts_bps.values())


def test_exchange_rates_are_their_own_part(state):
    """What a rate did to the shares only one book holds, and to an order the
    replay priced at the rate of the day before."""
    _to_live(state)
    # both buy at 101 dollars: the replay 100 shares at the rate it knew (of
    # D0), the real book 60 of them at the rate of D1
    run = _replay((D1, "AAA", "buy", 100.0, 101.0 * RATES[D0], 0.0), rates=RATES)
    close = {d: CLOSES["AAA"][d] * RATES[d] for d in (D0, D1, D2, D3)}
    paid = 101.0 * RATES[D1]
    _snapshots(state, {D0: CASH, **{d: CASH + 60 * (close[d] - paid) for d in (D1, D2, D3)}})
    _ticket(state, "a", "AAA", "buy", 100, D0)
    _order(state, "a", "AAA", "buy", 100, D1)
    _fill(state, "a", "AAA", 60, 101.0, D1)
    month = _split(state, run, Market(RATES))
    earlier_rate = 100 * 101.0 * (RATES[D0] - RATES[D1])
    held = -40 * (102.0 * (RATES[D2] - RATES[D1]) + 105.0 * (RATES[D3] - RATES[D2]))
    prices = -40 * (1.0 * RATES[D1] + 3.0 * RATES[D2] + 3.0 * RATES[D3])
    assert month.parts_bps["currency"] == pytest.approx(_bps(earlier_rate + held), abs=0.01)
    assert month.parts_bps["not_filled"] == pytest.approx(_bps(prices), abs=0.01)
    assert month.parts_bps["price"] == pytest.approx(0.0, abs=0.01)
    assert month.parts_bps["unexplained"] == pytest.approx(0.0, abs=0.01)


def test_a_replay_moved_by_revised_data_is_named(state):
    _to_live(state)
    run = _replay(start=Book(cash=0.0, positions={"AAA": 1000.0}))
    a = CLOSES["AAA"]
    # on D2 the vendor said AAA closed at 104, so the replay returned less then
    _snapshots(state, {D0: 100_000, D1: 102_000, D2: 104_000, D3: 104_000 * 108 / 105},
               cash=0.0, held={"AAA": 1000.0})  # fmt: skip
    for day, was in ((D1, 102 / 100 - 1), (D2, 104 / 102 - 1)):
        store_record_day(state, RecordDay(PF, day, "live_small", 0.0, None, 0.0, None, was, None,
                                          "x"))  # fmt: skip
    month = _split(state, run)
    assert month.parts_bps["revised_data"] == pytest.approx(-1000 / 100_000 * 1e4, abs=1.0)
    assert a[D2] == 105.0


def test_nothing_to_split_before_two_sessions(state):
    _to_live(state)
    _snapshots(state, {D0: CASH})
    assert split_record(state, PF, _replay(), Market(), first_day=D0) == []
