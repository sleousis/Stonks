"""Testing a plan on the past (REQ-LEAD-SIM-1, REQ-LEAD-SIM-2, REQ-LEAD-SIM-3)."""

from __future__ import annotations

import calendar
from datetime import date, timedelta
from decimal import Decimal

import numpy as np
import pandas as pd
import pytest

from stonks.accounts import Role
from stonks.backtest.costs import FixedCostModel
from stonks.backtest.plan_replay import LUMP_SUM_NOTE, plan_step, replay_plan, start_months
from stonks.plans.runner import carried, run_plans
from stonks.plans.sizing import BuyRules, size_lines
from stonks.portfolio.contributions import PlanLedger
from stonks.portfolio.lots import LotSettings
from stonks.scheduling.calendar import get_calendar
from stonks.store.state import SqliteState
from tests.integration.auth.helpers import add_user
from tests.unit.plan_helpers import FakeBook, make_plan

WHOLE = LotSettings(profile="whole_shares").rule()
MIX = {"A.US": 0.6, "B.US": 0.4}


def monthly(first: date, n: int) -> list[date]:
    """A stand-in for the plan's schedule: the same day each month."""
    out = []
    for step in range(n):
        total = first.month - 1 + step
        year, month = first.year + total // 12, total % 12 + 1
        out.append(date(year, month, min(first.day, calendar.monthrange(year, month)[1])))
    return out


def business_days(start: date, end: date) -> pd.DatetimeIndex:
    return pd.bdate_range(start, end)


def closes(days: pd.DatetimeIndex, seed: int = 7) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    steps = rng.normal(0.0004, 0.01, size=(len(days), 3))
    paths = 100 * np.exp(np.cumsum(steps, axis=0))
    return pd.DataFrame(paths, index=days, columns=["A.US", "B.US", "BENCH.US"])


# ---- SIM-1: the same code as the real plan ---------------------------------------------


@pytest.fixture
def state(tmp_path):
    path = tmp_path / "state.sqlite"
    with SqliteState(path) as s:
        s.migrate()
    owner = add_user(path, "pat@example.com", Role.TRADER)
    with SqliteState(path) as s:
        s.owner = owner  # type: ignore[attr-defined]
        yield s


@pytest.mark.parametrize("fee", [0.0, 1.0])
@pytest.mark.parametrize("cadence", ["monthly", "weekly"])
def test_a_replay_gives_the_orders_and_the_carried_money_of_the_plans_own_run(state, fee, cadence):
    """REQ-LEAD-SIM-1: the plan's run (``run_plans``) works every session of
    seven months, the replay the same months at once."""
    sessions = [s.date for s in get_calendar("XNYS").sessions(date(2026, 1, 2), date(2026, 7, 31))]
    prices = closes(pd.DatetimeIndex(sessions)).rename(columns={"A.US": "AAA.US", "B.US": "BBB.US"})
    prices.loc[: pd.Timestamp(date(2026, 3, 20)), "BBB.US"] = np.nan  # listed later
    mix = {"AAA.US": 0.6, "BBB.US": 0.4}
    rules = BuyRules(lots=WHOLE, cost_model=FixedCostModel(fee_per_trade=fee))
    plan = make_plan(
        state,
        today=date(2026, 1, 2),
        first_date=date(2026, 1, 17),  # a Saturday, and the Monday after is a holiday
        cadence=cadence,
        amount=430.0,
        acts="auto",
        target={"kind": "mix", "weights": mix},
    )
    book = FakeBook({}, buy_rules=rules, fee=fee)
    for day in sessions:
        row = prices.loc[pd.Timestamp(day)]
        book.quotes = {t: float(row[t]) for t in mix if np.isfinite(row[t])}
        run_plans(state, book, day)

    dues = [
        date.fromisoformat(r["due_date"])
        for r in state.sql("SELECT due_date FROM invest_plan_dates ORDER BY due_date")
    ]
    assert len(dues) >= 7
    replay = replay_plan(
        prices, due_dates=dues, amount=430.0, targets=mix, lots=WHOLE, cost_model=rules.cost_model
    )
    real = [
        (r["due_date"], r["ticker"], r["filled_shares"])
        for r in state.sql(
            "SELECT due_date, ticker, filled_shares FROM invest_plan_lines"
            " WHERE status = 'ordered' ORDER BY due_date, ticker"
        )
    ]
    replayed = sorted(
        (d.due.isoformat(), o.ticker, o.quantity) for d in replay.dates for o in d.orders
    )
    assert replayed == real
    assert {t for _, t, _ in real} == set(mix)
    assert float(replay.carried) == carried(state, plan.id, "paper")
    out = [r["carried_out"] for r in state.sql("SELECT * FROM invest_plan_dates ORDER BY due_date")]
    assert [float(d.entry.carried_out) for d in replay.dates] == out


def test_the_plan_step_is_the_plans_own_split_of_new_money():
    ledger = PlanLedger()
    ledger.record(date(2024, 1, 2), 250.0, [("A.US", 2.0, 100.0, 0.0)])  # carries 50
    prices = {"A.US": 100.0, "B.US": 50.0}
    rules = BuyRules(lots=WHOLE)
    step = plan_step(250.0, ledger=ledger, targets=MIX, prices=prices, rules=rules)
    assert step == size_lines(300.0, MIX, prices, {"A.US": 2.0}, amount=250.0, rules=rules)


def test_a_closed_due_date_buys_on_the_next_price_day():
    prices = closes(business_days(date(2024, 1, 1), date(2024, 3, 29)))
    saturday = date(2024, 1, 6)
    replay = replay_plan(prices, due_dates=[saturday], amount=300.0, targets=MIX, lots=WHOLE)
    assert replay.dates[0].due == saturday
    assert replay.dates[0].traded == date(2024, 1, 8)
    assert replay.curve[0][0] == date(2024, 1, 8)  # nothing is valued before the first buy


def test_whole_shares_carry_the_rest_and_the_money_adds_up_to_the_cent():
    prices = closes(business_days(date(2023, 1, 2), date(2024, 12, 31)))
    replay = replay_plan(
        prices,
        due_dates=monthly(date(2023, 1, 10), 24),
        amount=137.0,
        targets=MIX,
        lots=WHOLE,
        cost_model=FixedCostModel(fee_per_trade=1.25),
        max_cost_share=0.02,
    )
    assert replay.deposited == Decimal("3288.00")
    assert replay.deposited == replay.invested + replay.fees + replay.carried
    assert replay.carried >= 0
    for worked in replay.dates:
        assert all(float(o.quantity).is_integer() for o in worked.orders)


def test_due_dates_outside_the_prices_are_refused_or_left_out():
    prices = closes(business_days(date(2024, 1, 1), date(2024, 2, 29)))
    with pytest.raises(ValueError, match="no due date"):
        replay_plan(prices, due_dates=[date(2025, 1, 1)], amount=100.0, targets=MIX)
    replay = replay_plan(
        prices, due_dates=[date(2024, 1, 3), date(2025, 1, 1)], amount=100.0, targets=MIX
    )
    assert len(replay.dates) == 1
    with pytest.raises(ValueError, match="amount"):
        replay_plan(prices, due_dates=[date(2024, 1, 3)], amount=0.0, targets=MIX)
    with pytest.raises(ValueError, match="benchmark"):
        replay_plan(
            prices, due_dates=[date(2024, 1, 3)], amount=10.0, targets=MIX, benchmark="X.US"
        )


# ---- SIM-2: the result beside cash and a benchmark -------------------------------------


def flat(days: pd.DatetimeIndex, **paths: list[float] | float) -> pd.DataFrame:
    return pd.DataFrame(
        {t: (p if isinstance(p, list) else [p] * len(days)) for t, p in paths.items()},
        index=days,
    )


def test_the_result_shows_money_in_value_costs_carry_return_and_worst_fall():
    days = business_days(date(2023, 1, 2), date(2024, 12, 31))
    # A doubles in a straight line, B stays flat
    a = list(np.linspace(100.0, 200.0, len(days)))
    prices = flat(days, **{"A.US": a, "B.US": 50.0, "BENCH.US": 10.0})
    replay = replay_plan(
        prices,
        due_dates=monthly(date(2023, 1, 2), 24),
        amount=1_000.0,
        targets={"A.US": 1.0},
        cost_model=FixedCostModel(fee_per_trade=2.0),
        benchmark="BENCH.US",
    )
    plan = replay.plan
    assert plan.deposited == pytest.approx(24_000.0)
    assert float(replay.fees) == pytest.approx(48.0)
    assert plan.value > plan.deposited
    assert plan.return_is_yearly is True
    assert plan.money_return is not None and plan.money_return > 0
    # only the fee of each date dents a straight rise
    assert plan.worst_fall is not None and -0.001 < plan.worst_fall <= 0.0
    # the same deposits kept in cash end where they started
    assert replay.cash.value == pytest.approx(24_000.0)
    assert replay.cash.money_return == pytest.approx(0.0, abs=1e-9)
    # a flat benchmark with no costs ends at the money put in
    assert replay.benchmark is not None
    assert replay.benchmark.name == "BENCH.US"
    assert replay.benchmark.value == pytest.approx(24_000.0)
    assert replay.benchmark.money_return == pytest.approx(0.0, abs=1e-9)


def test_the_worst_fall_ignores_deposits_and_finds_the_drop():
    days = business_days(date(2024, 1, 1), date(2024, 6, 28))
    n = len(days)
    cut = n // 2 + 5  # a 30% fall mid-month, away from a deposit day
    a = [100.0] * cut + [70.0] * (n - cut)
    prices = flat(days, **{"A.US": a})
    replay = replay_plan(
        prices, due_dates=monthly(date(2024, 1, 1), 6), amount=100.0, targets={"A.US": 1.0}
    )
    assert replay.plan.worst_fall == pytest.approx(-0.30, abs=1e-6)
    assert replay.plan.value < replay.plan.deposited
    assert replay.plan.return_is_yearly is False  # under a year: the plain rate
    assert replay.cash.worst_fall == pytest.approx(0.0)


# ---- SIM-3: start months and the lump sum ----------------------------------------------


def test_start_months_name_the_worst_and_best_start_and_the_lump_sum_note():
    days = business_days(date(2020, 1, 1), date(2022, 12, 30))
    # falls for a year, then rises: starting at the top is the worst start
    n = len(days)
    third = n // 3
    a = list(np.linspace(100.0, 60.0, third)) + list(np.linspace(60.0, 150.0, n - third))
    prices = flat(days, **{"A.US": a})
    result = start_months(
        prices, schedule=lambda first: monthly(first, 12), amount=100.0, targets={"A.US": 1.0}
    )
    assert len(result.tried) == 25  # Jan 2020 to Jan 2022: the last start's 12th date fits
    assert result.worst is not None and result.best is not None
    assert result.worst.money_return < result.best.money_return
    assert result.worst.month.startswith("2020")
    assert result.dates == 12
    assert result.note == LUMP_SUM_NOTE
    assert "at once" in result.note
    # in a rising year putting it all in at once ended higher
    assert result.lump_sum_better > 0
    rising = [m for m in result.tried if m.month >= "2021-02"]
    assert rising and all(m.lump_sum_better for m in rising)


def test_start_months_with_too_little_data_say_nothing():
    days = business_days(date(2024, 1, 1), date(2024, 3, 29))
    prices = flat(days, **{"A.US": 100.0})
    result = start_months(
        prices, schedule=lambda first: monthly(first, 12), amount=100.0, targets={"A.US": 1.0}
    )
    assert result.tried == () and result.worst is None and result.best is None
    assert result.note == LUMP_SUM_NOTE


def test_a_start_month_sweep_is_bounded():
    from stonks.backtest import plan_replay

    assert plan_replay.MAX_START_MONTHS <= 600
    days = business_days(date(2024, 1, 1), date(2024, 1, 31))
    with pytest.raises(ValueError, match="at most"):
        replay_plan(
            flat(days, **{"A.US": 1.0}),
            due_dates=[date(2024, 1, 1) + timedelta(days=i) for i in range(5_001)],
            amount=1.0,
            targets={"A.US": 1.0},
        )


def test_the_plan_page_compares_starts_that_run_equally_long():
    """REQ-LEAD-SIM-3: over three years each start runs for one year of
    dates, and the worst start is the one before the prices stood still."""
    from stonks.app.plan_previews import _start_months
    from stonks.plans.terms import PlanTerms

    days = pd.date_range("2022-01-03", "2024-12-31", freq="B")
    # flat for a year and a half, then up every day
    price = [100.0 + max(0, i - 390) * 0.2 for i in range(len(days))]
    closes = pd.DataFrame({"AAA.US": price}, index=days)
    terms = PlanTerms.model_validate(
        {
            "name": "One fund",
            "amount": 500.0,
            "currency": "USD",
            "cadence": "monthly",
            "first_date": date(2024, 1, 15),
            "target": {"kind": "mix", "weights": {"AAA.US": 1.0}},
        }
    )
    view = _start_months(closes, terms, {"amount": 500.0, "targets": {"AAA.US": 1.0}})
    assert view is not None
    assert view.dates == 12 and view.return_is_yearly is False
    assert view.worst.month < view.best.month
    assert view.worst.money_return == pytest.approx(0.0, abs=1e-6)
    assert view.best.money_return > 0.05
    assert 0 < view.lump_sum_better < view.tried
    assert view.note == LUMP_SUM_NOTE
    assert (
        _start_months(closes.iloc[:200], terms, {"amount": 1.0, "targets": {"AAA.US": 1.0}}) is None
    )
