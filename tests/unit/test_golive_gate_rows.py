"""Go-live rows REQ-STRAT-GATE-16 (a crisis seen in the backtest, P35) and
REQ-STRAT-GATE-17 (an approved strategy is judged on its own sleeve)."""

from __future__ import annotations

import pytest

from stonks.config import GoLivePolicy
from stonks.production.golive import IncubationPolicy, evaluate_golive, load_paper_period
from tests.fixtures.w2_6 import crisis_report, promotion_reports, set_meta
from tests.paper_seed import (
    days,
    make_env,
    oos,
    register,
    seed_fills,
    seed_portfolio,
    seed_shadow,
    seed_sleeve,
)

LEGACY = GoLivePolicy(
    min_days=20,
    max_drawdown=0.15,
    max_drift=0.05,
    min_trades=5,
    require_all_survival_passed=True,
    incubation=False,
)


@pytest.fixture
def env(tmp_path):
    state, registry = make_env(tmp_path)
    yield state, registry
    state.close()


def _check(report, name):
    return next(c for c in report.checks if c.name == name)


def _crisis(env, reports):
    state, registry = env
    sid = register(registry, "shadow", reports)
    set_meta(registry, sid)
    seed_shadow(state, sid, [(d, 10_000.0) for d in days(80)], fills=25)
    return _check(evaluate_golive(state, registry, sid, IncubationPolicy()), "crisis_window")


# ---- REQ-STRAT-GATE-16 -----------------------------------------------------------


def test_a_crisis_seen_in_the_backtest_passes_and_is_named(env):
    check = _crisis(env, promotion_reports(crisis=crisis_report("covid", "h1_2022")))
    assert check.passed
    assert (check.value, check.limit) == (2, 1)
    assert "2020 COVID crash" in check.detail
    assert "2022 rate shock" in check.detail


def test_data_that_reaches_no_crisis_is_said_plainly_and_does_not_block(env):
    """P35 asks for a crisis only where data allows."""
    check = _crisis(env, promotion_reports(crisis=crisis_report()))
    assert check.passed
    assert check.value == 0
    assert "does not reach" in check.detail


def test_no_crisis_test_on_record_fails(env):
    reports = [r for r in promotion_reports() if r.test_id != "crisis"]
    check = _crisis(env, reports)
    assert not check.passed
    assert check.value is None
    assert "No crisis test" in check.detail


def test_a_custom_crisis_window_keeps_its_own_name(env):
    check = _crisis(env, promotion_reports(crisis=crisis_report("my_crash")))
    assert check.passed
    assert "my crash" in check.detail


# ---- REQ-STRAT-GATE-17 -----------------------------------------------------------


def test_an_approved_strategy_is_judged_on_its_own_sleeve(env):
    state, registry = env
    sid = register(registry, "active", [oos(0.0)])
    other = register(registry, "active", [oos(0.0)], params={"ticker": "X.US", "allocation": 1})
    # the shared book falls 30% because of the other strategy
    seed_portfolio(state, [(d, 10_000.0 - 100.0 * i) for i, d in enumerate(days(25))])
    # this strategy's own sleeve stays flat
    seed_sleeve(state, sid, [(d, 5_000.0) for d in days(25)])
    seed_sleeve(state, other, [(d, 5_000.0 - 100.0 * i) for i, d in enumerate(days(25))])
    seed_fills(state, sid, 5)

    report = evaluate_golive(state, registry, sid, LEGACY)

    assert report.source == "sleeve"
    assert _check(report, "min_days").value == 25
    assert _check(report, "max_drawdown").value == pytest.approx(0.0)
    assert _check(report, "max_drift").value == pytest.approx(0.0)
    assert "its own part of the main portfolio" in _check(report, "status").detail
    assert report.passed, report.failures


def test_the_sleeve_compounds_its_daily_returns_and_honours_since(env):
    state, registry = env
    sid = register(registry, "active", [oos(0.0)])
    ds = days(4)
    seed_sleeve(state, sid, list(zip(ds, [100.0, 110.0, 99.0, 99.0], strict=True)))

    period = load_paper_period(state, registry, sid)
    assert [round(r.total_value, 6) for r in period.rows] == [100.0, 110.0, 99.0, 99.0]
    assert period.max_drawdown == pytest.approx(0.1)

    trimmed = load_paper_period(state, registry, sid, since=ds[1])
    assert trimmed.days == 3
    assert trimmed.period_return == pytest.approx(-0.1)


def test_no_sleeve_record_is_no_trial_record_never_the_shared_book(env):
    state, registry = env
    sid = register(registry, "active", [oos(0.0)])
    seed_portfolio(state, [(d, 10_000.0) for d in days(30)])

    report = evaluate_golive(state, registry, sid, LEGACY)

    assert report.source == "sleeve"
    assert _check(report, "min_days").value == 0
    assert not report.passed


def test_a_state_file_from_before_the_sleeve_table_has_no_trial_record(env):
    """The report also reads files that are not migrated yet."""
    state, registry = env
    sid = register(registry, "active", [oos(0.0)])
    state.execute("DROP TABLE risk_snapshots")

    period = load_paper_period(state, registry, sid)
    assert period.source == "sleeve" and period.days == 0
