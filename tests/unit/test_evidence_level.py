"""The five evidence levels of the library, each step up and down
(REQ-LEAD-LIB-2), and falling short of the test (REQ-LEAD-LIB-4)."""

from __future__ import annotations

import pytest

from stonks.config import GoLivePolicy
from stonks.core.protocols import SurvivalReport
from stonks.production.evidence_level import LEVEL_WORDS, evidence_level
from stonks.production.golive import load_paper_period
from stonks.production.pnl import load_pnl
from tests.fixtures.w2_6 import ZERO_COSTS, mc_report, promotion_reports, set_meta
from tests.paper_seed import days, make_env, register, seed_portfolio, seed_shadow, seed_sleeve

POLICY = GoLivePolicy()
FLAT = [(d, 10_000.0) for d in days(80)]
#: Holds its value for 70 days, then falls 30%, deeper than the 20% its test
#: expects at worst.
FALLS = [(d, 10_000.0 if i < 70 else 7_000.0) for i, d in enumerate(days(80))]


@pytest.fixture
def env(tmp_path):
    state, registry = make_env(tmp_path)
    yield state, registry
    state.close()


def good_reports() -> list[SurvivalReport]:
    return promotion_reports(mc=mc_report(0.20, p05_return=-0.05))


def level_of(env, reports=None, points=FLAT, *, costs=None, status="shadow", sleeve=(), **kw):
    state, registry = env
    sid = register(registry, status, good_reports() if reports is None else reports)
    set_meta(registry, sid, costs=costs)
    seed_shadow(state, sid, points)
    seed_sleeve(state, sid, sleeve)
    period = load_paper_period(state, registry, sid)
    return evidence_level(period, load_pnl(state, strategy_id=sid), POLICY, **kw)


def test_each_level_has_its_words():
    assert list(LEVEL_WORDS.values()) == [
        "Idea only",
        "Tested on past years",
        "Passed the robustness tests",
        "Held up in its lockbox",
        "Held up on paper",
    ]


def test_nothing_on_record_is_an_idea_whatever_the_later_checks_say(env):
    got = level_of(env, reports=[], lockbox="same")
    assert (got.level, got.words, got.rank) == ("idea", "Idea only", 0)


def test_a_seen_test_of_the_same_rules_makes_it_tested(env):
    assert level_of(env, reports=[], tested=True).level == "tested"


def test_a_report_on_record_makes_it_tested(env):
    assert level_of(env, reports=[SurvivalReport("oos", True, {})]).level == "tested"


def test_a_report_that_judged_nothing_leaves_it_an_idea(env):
    unasked = SurvivalReport("pbo", True, {}, not_needed=True)
    assert level_of(env, reports=[unasked]).level == "idea"


def test_the_whole_suite_with_costs_makes_it_robust(env):
    assert level_of(env).level == "robust"


def test_one_failed_test_takes_it_down_and_is_named(env):
    reports = [SurvivalReport(r.test_id, r.test_id != "crisis", r.metrics) for r in good_reports()]
    got = level_of(env, reports=reports, lockbox="same")
    assert got.level == "tested"
    assert got.failed_tests == ("crisis",)


def test_a_missing_test_or_free_trading_takes_it_down(env):
    assert level_of(env, reports=good_reports()[:-1]).level == "tested"
    assert level_of(env, costs=ZERO_COSTS).level == "tested"


@pytest.mark.parametrize(
    ("answer", "level"),
    [(None, "robust"), ("too_little", "robust"), ("worse", "robust"), ("same", "lockbox")],
)
def test_only_an_answer_of_about_the_same_makes_it_held_up_in_its_lockbox(env, answer, level):
    short_book = FLAT[:30]
    assert level_of(env, points=short_book, lockbox=answer).level == level


def test_enough_days_on_track_make_it_held_up_on_paper(env):
    got = level_of(env, lockbox="same")
    assert got.level == "paper"
    assert (got.days_on_paper, got.fell_short_on) == (80, None)


def test_paper_alone_never_skips_a_level(env):
    assert level_of(env, lockbox=None).level == "robust"


def test_a_fall_on_paper_takes_the_last_level_and_keeps_the_first_day(env):
    got = level_of(env, points=FALLS, lockbox="same")
    assert got.level == "lockbox"
    assert got.fell_short_on == days(80)[70]
    assert got.days_on_paper == 0


def test_a_fall_of_an_approved_strategy_counts_the_same(env):
    got = level_of(env, status="active", sleeve=FALLS, lockbox="same")
    assert got.level == "lockbox"
    assert got.fell_short_on == days(80)[70]


def test_an_approved_strategy_within_its_test_keeps_the_level(env):
    assert level_of(env, status="active", sleeve=FLAT[:5], lockbox="same").level == "paper"


def test_a_result_that_came_back_over_its_low_end_starts_a_new_stretch(env):
    """The return can climb back over the low end. The date is the first day
    of the stretch that is still below, not of one that ended."""
    reports = promotion_reports(mc=mc_report(0.90, p05_return=-0.05))
    curve = [10_000.0] * 65 + [8_000.0] * 5 + [10_000.0] * 5 + [8_000.0] * 5
    points = list(zip(days(80), curve, strict=True))
    got = level_of(env, reports=reports, points=points, lockbox="same")
    assert got.fell_short_on == days(80)[75]


def test_a_book_that_trades_another_universe_does_not_change_the_level(env):
    """What follows a strategy never shows in its level (REQ-LEAD-LIB-5)."""
    state, registry = env
    seed_portfolio(state, FLAT[:3])
    before = level_of(env)
    sid = registry.list_all()[0].id
    state.execute("UPDATE portfolios SET universe = '[\"OTHER.US\"]' WHERE id = 'pf_default'")
    state.execute(
        "INSERT INTO subscriptions (id, user_id, strategy_id, portfolio_id, mode, enabled,"
        " created_at, updated_at) SELECT 'sub_x', owner_id, ?, 'pf_default', 'paper', 1,"
        " created_at, created_at FROM portfolios WHERE id = 'pf_default'",
        [sid],
    )
    period = load_paper_period(state, registry, sid)
    assert period.traded
    after = evidence_level(period, load_pnl(state, strategy_id=sid), POLICY)
    assert after == before
