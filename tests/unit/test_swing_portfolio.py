"""Portfolio risk of the ``investments_swing`` playbook engine: the
monthly budget, the loss pause and the sector count (design section 4.3;
R-3000-1, R-816-2, R-3162-1, R-557-1, R-4395-1)."""

from __future__ import annotations

from datetime import date

import numpy as np
import pytest

from stonks.strategies._common import LakeBarCaches
from stonks.strategies.examples._swing_portfolio import (
    RiskLedger,
    correlations,
    portfolio_check,
    portfolio_classic_values,
)
from stonks.strategies.examples._swing_types import Held, Outcome, Plan, SectorView
from tests.unit._swing_lake import AS_OF, N, lake_factory

EMPTY = SectorView(leaders=(), ticker_etf={}, proxied=frozenset(), etf_returns={})
PLAYBOOK: dict = {}
#: The in-run record of realised losses (backtests only).
RUN: dict = {"risk_memory": "run"}


@pytest.fixture
def make_lake(tmp_path):
    yield from lake_factory(tmp_path)


def _plan(entry: float = 100.0, stop: float = 95.0) -> Plan:
    return Plan(
        setup="breakout",
        family="breakout",
        label="initial breakout",
        bar=0,
        signal_bar=0,
        entry=entry,
        max_entry=entry,
        stop=stop,
        targets=(entry + 15.0,),
    )


def _held(fill: float, stop: float) -> Outcome:
    plan = _plan(fill, stop)
    return Outcome(
        action="hold", held=Held(plan=plan, bar=0, fill=fill, risk=fill - stop, stop=stop)
    )


def test_classic_values_switch_every_rule_off():
    ledger = RiskLedger()
    for _ in range(5):  # five straight losses
        ledger.record_buy("A.US", 10, 100.0, 90.0, date(2025, 6, 2))
        ledger.record_sell("A.US", 10, 50.0, date(2025, 6, 3))
    got = portfolio_check(
        _plan(), 10_000, {}, ledger, 100_000, date(2025, 6, 4), portfolio_classic_values(), EMPTY
    )
    assert got.state == "pass"


def test_monthly_budget_counts_losses_open_risk_and_the_new_trade():
    """R-3000-1: 6% of month-start equity covers realised losses, open
    risk to current stops and the new trade."""
    ledger = RiskLedger()
    at = date(2025, 6, 10)
    ledger.month_start_equity(date(2025, 6, 2), 100_000)
    ledger.record_buy("L.US", 100, 100.0, 90.0, date(2025, 6, 2))
    ledger.record_sell("L.US", 100, 80.0, date(2025, 6, 5))  # a 2,000 loss
    held = {"H.US": _held(50.0, 40.0)}
    positions = {"H.US": 200.0}  # 2,000 open risk
    # budget 6,000: 2,000 + 2,000 + 400 x 5 = 6,000 fits exactly
    ok = portfolio_check(_plan(), 400, held, ledger, 100_000, at, RUN, EMPTY, positions=positions)
    assert ok.state == "pass"
    over = portfolio_check(_plan(), 401, held, ledger, 100_000, at, RUN, EMPTY, positions=positions)
    assert over.state == "fail" and "monthly" in over.note


def test_profits_do_not_erase_losses_and_a_used_budget_pauses_the_month():
    ledger = RiskLedger()
    ledger.month_start_equity(date(2025, 6, 2), 100_000)
    ledger.record_buy("L.US", 600, 100.0, 90.0, date(2025, 6, 2))
    ledger.record_sell("L.US", 600, 90.0, date(2025, 6, 4))  # 6,000 loss
    ledger.record_buy("W.US", 100, 100.0, 90.0, date(2025, 6, 4))
    ledger.record_sell("W.US", 100, 200.0, date(2025, 6, 6))  # 10,000 profit
    got = portfolio_check(_plan(), 1, {}, ledger, 104_000, date(2025, 6, 9), RUN, EMPTY)
    assert got.state == "fail" and "paused this month" in got.note
    # a new month resets the budget
    july = portfolio_check(_plan(), 1, {}, ledger, 104_000, date(2025, 7, 1), RUN, EMPTY)
    assert july.state == "pass"


def test_a_fresh_instance_counts_open_risk_only():
    ledger = RiskLedger()
    got = portfolio_check(_plan(), 10, {}, ledger, 100_000, AS_OF, PLAYBOOK, EMPTY)
    assert got.state == "pass"
    assert "unavailable" in got.note


def test_by_default_the_checks_read_only_what_a_book_knows():
    """P21: a paper or live book loads a fresh instance each day, so the
    default never uses the in-run record; the backtest checks the same."""
    ledger = RiskLedger()
    for d in (date(2025, 6, 2), date(2025, 6, 3), date(2025, 6, 4)):
        ledger.record_buy("A.US", 600, 100.0, 90.0, d)
        ledger.record_sell("A.US", 600, 90.0, d)  # 6,000 lost each time
    got = portfolio_check(_plan(), 1, {}, ledger, 1e5, date(2025, 6, 6), PLAYBOOK, EMPTY)
    assert got.state == "pass"
    assert "unavailable" in got.note


def test_loss_pause_after_three_losses():
    """R-3162-1: three consecutive losses pause new entries; a win resets."""
    ledger = RiskLedger()
    days = [date(2025, 6, 2), date(2025, 6, 3), date(2025, 6, 4)]
    for d in days:
        ledger.record_buy("A.US", 1, 100.0, 99.0, d)
        ledger.record_sell("A.US", 1, 99.0, d)
    params = {"monthly_risk_cap": 0.0, **RUN}
    paused = portfolio_check(_plan(), 1, {}, ledger, 1e5, date(2025, 6, 6), params, EMPTY)
    assert paused.state == "fail" and "pause" in paused.note
    later = portfolio_check(_plan(), 1, {}, ledger, 1e5, date(2025, 6, 11), params, EMPTY)
    assert later.state == "pass"
    ledger.record_buy("A.US", 1, 100.0, 99.0, date(2025, 6, 5))
    ledger.record_sell("A.US", 1, 101.0, date(2025, 6, 5))
    assert ledger.consecutive_losses(date(2025, 6, 6)) == (0, None)


def test_sector_count_is_an_option():
    view = SectorView(
        leaders=(),
        ticker_etf={"A.US": "XLK.US", "B.US": "XLK.US", "C.US": "XLK.US"},
        proxied=frozenset(),
        etf_returns={},
    )
    held = {"A.US": _held(10.0, 9.0), "B.US": _held(10.0, 9.0)}
    params = {"monthly_risk_cap": 0.0, "loss_pause_after": 0}
    assert (
        portfolio_check(
            _plan(), 1, held, RiskLedger(), 1e5, AS_OF, params, view, ticker="C.US"
        ).state
        == "pass"
    )
    capped = {**params, "max_per_sector": 2}
    got = portfolio_check(_plan(), 1, held, RiskLedger(), 1e5, AS_OF, capped, view, ticker="C.US")
    assert got.state == "fail"


def test_ledger_month_boundaries_and_adds():
    ledger = RiskLedger()
    assert ledger.month_start_equity(date(2025, 5, 30), 90_000) == 90_000
    assert ledger.month_start_equity(date(2025, 6, 2), 100_000) == 100_000
    assert ledger.month_start_equity(date(2025, 6, 20), 120_000) == 100_000
    ledger.record_buy("A.US", 10, 100.0, 90.0, date(2025, 6, 2))
    ledger.record_buy("A.US", 10, 110.0, 95.0, date(2025, 6, 9))
    lot = ledger.lots["A.US"]
    assert lot.qty == 20 and lot.cost == pytest.approx(105.0) and lot.stop == 95.0
    ledger.update_stop("A.US", 80.0)  # never lowered
    assert ledger.lots["A.US"].stop == 95.0
    ledger.record_sell("A.US", 20, 100.0, date(2025, 5, 31))
    assert ledger.realised_loss_this_month(date(2025, 6, 3)) == 0.0
    assert ledger.realised_loss_this_month(date(2025, 5, 31)) == pytest.approx(100.0)


def test_correlations_are_reported(make_lake):
    rng = np.random.default_rng(0)
    base = 100 * np.exp(np.cumsum(rng.normal(0, 0.01, N)))
    lake = make_lake(
        {"A.US": base, "B.US": base * 1.01, "C.US": 100 * np.exp(np.cumsum(rng.normal(0, 0.01, N)))}
    )
    cache = LakeBarCaches().for_lake(lake)
    got = correlations(cache, "A.US", ["B.US", "C.US"], AS_OF)
    assert got["B.US"] == pytest.approx(1.0)
    assert abs(got["C.US"]) < 0.5
