"""REQ-LAB-SURV-17: a promotion-preset report older than the strategy's
live model version, or from a lab run on another universe or interval than
a subscribed book trades, does not satisfy the go-live gate."""

from __future__ import annotations

import json

import pytest

from stonks.production.golive import (
    IncubationPolicy,
    PaperPeriod,
    TradedScope,
    evaluate_golive,
    gate_checks,
    load_paper_period,
    scope_problems,
)
from tests.fixtures.w2_6 import REALISTIC_COSTS, promotion_reports, set_meta
from tests.paper_seed import days, make_env, register, seed_shadow

POLICY = IncubationPolicy()


def _period(**over) -> PaperPeriod:
    base = {
        "strategy_id": "s",
        "status": "shadow",
        "source": "shadow",
        "rows": [],
        "trades": 0,
        "reports": promotion_reports(),
        "meta": {
            "manifest": {
                "dataset": {"universe_id": "sp500", "universe": ["A.US"], "interval": "1d"}
            }
        },
    }
    return PaperPeriod(**{**base, **over})


def _preset(period: PaperPeriod):
    return next(c for c in gate_checks(period, POLICY) if c.name == "promotion_preset")


def test_matching_reports_count() -> None:
    period = _period(traded=[TradedScope("pf_default", universe_id="sp500")])
    assert scope_problems(period) == []
    assert _preset(period).passed is True


def test_another_universe_does_not_count() -> None:
    period = _period(traded=[TradedScope("pf_a", universe_id="nasdaq100")])
    assert scope_problems(period) == [
        "the lab run tested the sp500 universe, pf_a trades nasdaq100"
    ]
    check = _preset(period)
    assert check.passed is False and check.value == 0
    assert "They do not count: the lab run tested the sp500 universe" in check.detail


def test_another_interval_does_not_count() -> None:
    meta = {"manifest": {"dataset": {"universe": ["A.US"], "interval": "1h"}}}
    period = _period(meta=meta, traded=[TradedScope("pf_a", tickers=("A.US",))])
    assert scope_problems(period) == ["the lab run used 1h bars, pf_a trades 1d"]
    assert _preset(period).passed is False


def test_tickers_the_lab_never_tested_do_not_count() -> None:
    meta = {"manifest": {"dataset": {"universe": ["A.US", "B.US"], "interval": "1d"}}}
    inside = _period(meta=meta, traded=[TradedScope("pf_a", tickers=("A.US",))])
    assert scope_problems(inside) == []
    outside = _period(meta=meta, traded=[TradedScope("pf_a", tickers=("A.US", "C.US"))])
    assert scope_problems(outside) == ["pf_a trades tickers the lab run never tested: C.US"]


def test_unknown_on_either_side_is_not_a_problem() -> None:
    assert scope_problems(_period(meta={}, traded=[TradedScope("pf_a", "x")])) == []
    assert scope_problems(_period(traded=[TradedScope("pf_a")])) == []
    assert scope_problems(_period(traded=[])) == []


def test_reports_older_than_the_live_refit_do_not_count() -> None:
    times = {r.test_id: "2026-01-01T00:00:00+00:00" for r in promotion_reports()}
    period = _period(report_times=times, live_version=(2, "2026-03-01T00:00:00+00:00"))
    check = _preset(period)
    assert check.passed is False
    assert "older than model version 2" in check.detail
    newer = dict.fromkeys(times, "2026-04-01T00:00:00+00:00")
    assert _preset(_period(report_times=newer, live_version=(2, "2026-03-01"))).passed


@pytest.fixture
def env(tmp_path):
    state, registry = make_env(tmp_path)
    yield state, registry
    state.close()


def test_the_loader_reads_the_refit_the_reports_and_the_books(env) -> None:
    state, registry = env
    sid = register(registry, "shadow", promotion_reports())
    set_meta(
        registry,
        sid,
        manifest={
            "costs": REALISTIC_COSTS,
            "dataset": {"universe_id": "sp500", "universe": ["UP.US"], "interval": "1d"},
        },
    )
    seed_shadow(state, sid, [(d, 10_000.0) for d in days(80)], fills=25)
    state.execute(
        "INSERT INTO model_versions (strategy_id, version, artifact_path, status, created_by,"
        " created_at, updated_at) VALUES (?, 2, 'x', 'live', 'test', ?, ?)",
        [sid, "2999-01-01T00:00:00+00:00", "2999-01-01T00:00:00+00:00"],
    )
    state.execute("UPDATE portfolios SET universe = ? WHERE id = 'pf_default'", [json.dumps("dow")])
    state.execute(
        "INSERT INTO subscriptions (id, user_id, strategy_id, portfolio_id, mode,"
        " created_at, updated_at) VALUES ('sub_x', 'usr_owner', ?, 'pf_default', 'paper',"
        " '2026-01-01', '2026-01-01')",
        [sid],
    )
    period = load_paper_period(state, registry, sid)
    assert period.live_version == (2, "2999-01-01T00:00:00+00:00")
    assert set(period.report_times) >= {r.test_id for r in promotion_reports()}
    assert period.traded == [TradedScope("pf_default", universe_id="dow")]

    check = next(
        c
        for c in evaluate_golive(state, registry, sid, POLICY).checks
        if c.name == "promotion_preset"
    )
    assert check.passed is False
    assert "older than model version 2" in check.detail
    assert "pf_default trades dow" in check.detail


def test_a_book_without_a_universe_trades_the_production_one(env) -> None:
    state, registry = env
    sid = register(registry, "shadow", promotion_reports())
    state.execute(
        "INSERT INTO subscriptions (id, user_id, strategy_id, portfolio_id, mode,"
        " created_at, updated_at) VALUES ('sub_y', 'usr_owner', ?, 'pf_default', 'auto',"
        " '2026-01-01', '2026-01-01')",
        [sid],
    )
    period = load_paper_period(state, registry, sid, production_universe=["UP.US"])
    assert period.traded == [TradedScope("pf_default", tickers=("UP.US",))]
    named = load_paper_period(state, registry, sid, production_universe="sp500")
    assert named.traded == [TradedScope("pf_default", universe_id="sp500")]
