"""The gap between a real result and its replayed backtest, split by cause
(REQ-LEAD-GAP-10, P22).

The parts adding up proves nothing, because one part is what is left over.
So each test plants a known cause in a small two-book world (a real book
and its replay), works out both results on its own, and checks that the
cause lands in its own part within 1 basis point and that nothing is left
unexplained.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

import pytest

from stonks.insights.return_gap import (
    PARTS,
    RealOrder,
    ReplayOrder,
    SessionGap,
    split_gap,
)

VALUE = 100_000.0
DAYS = [date(2026, 3, 2), date(2026, 3, 3), date(2026, 3, 4), date(2026, 3, 5)]
CLOSES = {
    DAYS[0]: {"AAA": 100.0, "BBB": 50.0},
    DAYS[1]: {"AAA": 102.0, "BBB": 51.0},
    DAYS[2]: {"AAA": 105.0, "BBB": 49.0},
    DAYS[3]: {"AAA": 108.0, "BBB": 52.0},
}


@dataclass
class Book:
    """A tiny book: cash, holdings, and the money it made each session."""

    cash: float = VALUE
    held: dict[str, float] = field(default_factory=dict)
    last: dict[str, float] = field(default_factory=dict)

    def value(self, closes: dict[str, float]) -> float:
        return self.cash + sum(q * closes[t] for t, q in self.held.items())

    def trade(self, ticker: str, side: str, qty: float, price: float, costs: float) -> None:
        s = 1.0 if side == "buy" else -1.0
        self.held[ticker] = self.held.get(ticker, 0.0) + s * qty
        self.cash -= s * qty * price + costs


def _run(
    replay_plan: dict[date, list[ReplayOrder]],
    real_plan: dict[date, list[RealOrder]],
    *,
    leak: dict[date, float] | None = None,
) -> list[SessionGap]:
    """Both books over DAYS. ``leak`` takes cash from the real book for no
    named reason, a cause the split cannot know."""
    real, replay = Book(), Book()
    prev = CLOSES[DAYS[0]]
    sessions: list[SessionGap] = []
    for day in DAYS[1:]:
        closes = CLOSES[day]
        start_real, start_replay = real.value(prev), replay.value(prev)
        for o in replay_plan.get(day, []):
            replay.trade(o.ticker, o.side, o.quantity, o.price, o.fees)
        for r in real_plan.get(day, []):
            real.trade(r.ticker, r.side, r.filled, r.price, r.commission + r.tax + r.fx_cost)
        if leak and day in leak:
            real.cash -= leak[day]
        sessions.append(
            SessionGap(
                day=day,
                value=start_real,
                real_pnl=real.value(closes) - start_real,
                replay_pnl=replay.value(closes) - start_replay,
                replay_orders=tuple(replay_plan.get(day, [])),
                real_orders=tuple(real_plan.get(day, [])),
                previous_closes=prev,
                closes=closes,
            )
        )
        prev = closes
    return sessions


def _bps(money: float) -> float:
    return money / VALUE * 1e4


BUY_AAA = ReplayOrder("AAA", "buy", 100, 101.0, fees=1.0)
BUY_BBB = ReplayOrder("BBB", "buy", 200, 50.5, fees=1.0)


def _same(o: ReplayOrder, **change: float | str) -> RealOrder:
    base: dict[str, float | str] = {
        "ticker": o.ticker,
        "side": o.side,
        "quantity": o.quantity,
        "filled": o.quantity,
        "price": o.price,
        "commission": o.fees,
    }
    base.update(change)
    return RealOrder(**base)  # type: ignore[arg-type]


def test_identical_books_have_no_gap() -> None:
    plan = {DAYS[1]: [BUY_AAA]}
    month = split_gap(_run(plan, {DAYS[1]: [_same(BUY_AAA)]}))[0]
    assert month.gap_bps == pytest.approx(0.0, abs=1e-9)
    assert all(v == pytest.approx(0.0, abs=1e-9) for v in month.parts_bps.values())
    assert month.explained


def test_parts_are_the_named_set() -> None:
    assert PARTS == (
        "costs",
        "price",
        "currency",
        "blocked_or_rounded",
        "not_filled",
        "halts_and_people",
        "revised_data",
        "unexplained",
    )


def test_a_planted_fee_lands_in_costs() -> None:
    plan = {DAYS[1]: [BUY_AAA]}
    month = split_gap(_run(plan, {DAYS[1]: [_same(BUY_AAA, commission=26.0)]}))[0]
    assert month.parts_bps["costs"] == pytest.approx(_bps(-25.0), abs=1.0)
    assert month.parts_bps["unexplained"] == pytest.approx(0.0, abs=1.0)
    assert month.gap_bps == pytest.approx(_bps(-25.0), abs=1e-6)


def test_taxes_and_currency_have_their_own_parts() -> None:
    plan = {DAYS[1]: [BUY_AAA]}
    real = {DAYS[1]: [_same(BUY_AAA, tax=10.0, fx_cost=15.0)]}
    month = split_gap(_run(plan, real))[0]
    assert month.parts_bps["costs"] == pytest.approx(_bps(-10.0), abs=1.0)
    assert month.parts_bps["currency"] == pytest.approx(_bps(-15.0), abs=1.0)
    assert month.parts_bps["unexplained"] == pytest.approx(0.0, abs=1.0)


def test_a_planted_late_price_lands_in_price() -> None:
    plan = {DAYS[1]: [BUY_AAA]}
    month = split_gap(_run(plan, {DAYS[1]: [_same(BUY_AAA, price=101.5)]}))[0]
    # 100 shares bought 0.50 dearer.
    assert month.parts_bps["price"] == pytest.approx(_bps(-50.0), abs=1.0)
    assert month.parts_bps["unexplained"] == pytest.approx(0.0, abs=1.0)


def test_a_planted_missed_fill_lands_in_not_filled_on_every_later_day() -> None:
    plan = {DAYS[1]: [BUY_AAA]}
    month = split_gap(_run(plan, {DAYS[1]: [_same(BUY_AAA, filled=0, commission=0.0)]}))[0]
    # The replay made 108 - 101 on 100 shares that the real book never had.
    assert month.parts_bps["not_filled"] == pytest.approx(_bps(-700.0), abs=1.0)
    # The replay paid a fee the real book did not.
    assert month.parts_bps["costs"] == pytest.approx(_bps(1.0), abs=1.0)
    assert month.parts_bps["unexplained"] == pytest.approx(0.0, abs=1.0)


def test_fee_missed_fill_and_late_price_together_each_in_their_own_part() -> None:
    plan = {DAYS[1]: [BUY_AAA, BUY_BBB], DAYS[2]: [ReplayOrder("AAA", "sell", 40, 105.0)]}
    real = {
        DAYS[1]: [
            _same(BUY_AAA, commission=26.0),  # fee
            _same(BUY_BBB, filled=0, commission=0.0),  # missed fill
        ],
        DAYS[2]: [_same(ReplayOrder("AAA", "sell", 40, 105.0), price=104.0)],  # late price
    }
    month = split_gap(_run(plan, real))[0]
    assert month.parts_bps["costs"] == pytest.approx(_bps(-25.0 + 1.0), abs=1.0)
    assert month.parts_bps["not_filled"] == pytest.approx(_bps(-200 * (52.0 - 50.5)), abs=1.0)
    assert month.parts_bps["price"] == pytest.approx(_bps(-40.0), abs=1.0)
    assert month.parts_bps["unexplained"] == pytest.approx(0.0, abs=1.0)
    assert month.explained


def test_a_missed_buy_then_a_sell_the_real_book_cannot_make_stays_with_the_miss() -> None:
    plan = {DAYS[1]: [BUY_AAA], DAYS[2]: [ReplayOrder("AAA", "sell", 100, 105.0)]}
    real = {DAYS[1]: [_same(BUY_AAA, filled=0, commission=0.0)]}
    month = split_gap(_run(plan, real))[0]
    # The replay made 105 - 101 on 100 shares, all of it owed to the miss.
    assert month.parts_bps["not_filled"] == pytest.approx(_bps(-400.0), abs=1.0)
    assert month.parts_bps["unexplained"] == pytest.approx(0.0, abs=1.0)


def test_rule_blocks_rounding_halts_and_manual_orders() -> None:
    plan = {DAYS[1]: [BUY_AAA, BUY_BBB]}
    real = {
        DAYS[1]: [
            _same(BUY_AAA, quantity=60, filled=60, reason="rounded"),
            _same(BUY_BBB, quantity=0, filled=0, commission=0.0, reason="halted"),
            RealOrder("BBB", "buy", 10, 10, 51.0, manual=True),
        ]
    }
    month = split_gap(_run(plan, real))[0]
    assert month.parts_bps["blocked_or_rounded"] == pytest.approx(_bps(-40 * 7.0), abs=1.0)
    people = -200 * (52.0 - 50.5) + 10 * (52.0 - 51.0)
    assert month.parts_bps["halts_and_people"] == pytest.approx(_bps(people), abs=1.0)
    assert month.parts_bps["unexplained"] == pytest.approx(0.0, abs=1.0)


def test_revised_data_is_its_own_part() -> None:
    sessions = _run({}, {})
    moved = [s.model_copy(update={"revised_data": -30.0}) for s in sessions[:1]] + sessions[1:]
    moved[0] = moved[0].model_copy(update={"real_pnl": moved[0].real_pnl - 30.0})
    month = split_gap(moved)[0]
    assert month.parts_bps["revised_data"] == pytest.approx(_bps(-30.0), abs=1e-6)
    assert month.parts_bps["unexplained"] == pytest.approx(0.0, abs=1e-6)


def test_an_unknown_cause_is_left_over_and_a_month_outside_the_limit_says_not_explained() -> None:
    plan = {DAYS[1]: [BUY_AAA]}
    month = split_gap(_run(plan, {DAYS[1]: [_same(BUY_AAA)]}, leak={DAYS[2]: 500.0}))[0]
    assert month.parts_bps["unexplained"] == pytest.approx(_bps(-500.0), abs=1e-6)
    # 50 bps unexplained is over 10 bps of the value and over 20% of the gap.
    assert not month.explained
    assert month.verdict == "Not explained"


def test_the_limit_is_10_bps_or_20_percent_of_the_gap_whichever_is_larger() -> None:
    plan = {DAYS[1]: [BUY_AAA]}
    # A small leak (5 bps) stays within 10 bps of the value.
    small = split_gap(_run(plan, {DAYS[1]: [_same(BUY_AAA)]}, leak={DAYS[2]: 50.0}))[0]
    assert small.explained
    assert small.verdict == "Explained"
    # A big named gap (a 2,000 fee) lets 20% of it (400) stay unexplained.
    big = split_gap(
        _run(plan, {DAYS[1]: [_same(BUY_AAA, commission=2001.0)]}, leak={DAYS[2]: 300.0})
    )[0]
    assert big.parts_bps["unexplained"] == pytest.approx(_bps(-300.0), abs=1e-6)
    assert big.limit_bps == pytest.approx(_bps(0.2 * 2300.0), abs=1e-6)
    assert big.explained


def test_sessions_are_grouped_by_calendar_month() -> None:
    sessions = _run({DAYS[1]: [BUY_AAA]}, {DAYS[1]: [_same(BUY_AAA, commission=11.0)]})
    april = sessions[-1].model_copy(update={"day": date(2026, 4, 1)})
    months = split_gap([*sessions[:-1], april])
    assert [m.month for m in months] == ["2026-03", "2026-04"]
    assert months[0].sessions == 2
    assert months[1].sessions == 1


def test_no_sessions_give_no_months() -> None:
    assert split_gap([]) == []
