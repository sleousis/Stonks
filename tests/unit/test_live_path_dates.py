"""The earliest dates on the path to real money (REQ-LEAD-START-1)."""

from __future__ import annotations

from datetime import date

import pytest

from stonks.config import GoLivePolicy
from stonks.production.golive import IncubationPolicy, required_paper_days
from stonks.production.live.path_dates import (
    PathTimeline,
    StrategyPaper,
    nth_session,
    path_dates,
    path_sessions,
)
from stonks.production.live.settings import StageGateSettings
from stonks.scheduling.calendar import get_calendar
from tests.fixtures.w2_6 import oos_report

SETTINGS = StageGateSettings()
XNYS = get_calendar("XNYS")
#: A Friday before a long weekend: 2026-12-25 is a holiday at New York.
TODAY = date(2026, 12, 18)


@pytest.mark.parametrize(("sharpe", "days"), [(1.0, 252), (2.0, 173), (3.3, 65)])
def test_the_paper_count_is_the_approval_checks_own(sharpe, days):
    # the longer of 63 days and the minimum track record at the
    # strategy's own Sharpe ratio, at most 252 (normal returns)
    policy = IncubationPolicy()
    report = oos_report(sharpe=sharpe, skew=0.0, kurtosis=3.0)
    assert required_paper_days([report], policy) == days


def test_without_incubation_the_check_counts_its_plain_minimum():
    assert required_paper_days([oos_report(sharpe=2.0)], GoLivePolicy(incubation=False)) == (
        GoLivePolicy(incubation=False).min_days
    )


def _paper(days: int, need: int, active: bool = False) -> StrategyPaper:
    return StrategyPaper("mom", days=days, need=need, active=active)


def test_sessions_add_up_gate_by_gate_from_today():
    counts, first = path_sessions(
        stage="sim_paper",
        fewest_paper_days=5,
        strategies=[_paper(100, 173)],
        metrics={},
        settings=SETTINGS,
    )
    # the approval check needs 73 more days, longer than the 15 paper days
    assert counts["paper_days"] == 15
    assert counts["go_live"] == 73
    assert counts["stage_gateway_readonly"] == 73
    assert counts["stage_broker_paper"] == 73 + SETTINGS.min_gateway_readonly_sessions
    assert counts["stage_live_small"] == 73 + 5 + 20
    assert first == 73 + 5 + 20 + 1


def test_a_higher_sharpe_ratio_brings_every_date_forward():
    slow, _ = path_sessions(
        stage="sim_paper", fewest_paper_days=0, strategies=[_paper(0, 252)], metrics={},
        settings=SETTINGS,
    )  # fmt: skip
    fast, _ = path_sessions(
        stage="sim_paper", fewest_paper_days=0, strategies=[_paper(0, 65)], metrics={},
        settings=SETTINGS,
    )  # fmt: skip
    assert slow["stage_live_small"] - fast["stage_live_small"] == 252 - 65


def test_a_dirty_session_restarts_the_clean_count_the_same_day():
    clean = {"sessions": 15, "clean_streak": 15}
    dirty = {"sessions": 15, "clean_streak": 0}
    before, _ = path_sessions(
        stage="broker_paper", fewest_paper_days=0, strategies=[], metrics=clean, settings=SETTINGS
    )
    after, first = path_sessions(
        stage="broker_paper", fewest_paper_days=0, strategies=[], metrics=dirty, settings=SETTINGS
    )
    assert before["stage_live_small"] == 5
    assert after["stage_live_small"] == 20
    assert first == 21
    # gates already passed carry no date
    assert "stage_gateway_readonly" not in after and "go_live" not in after


def test_real_money_has_no_first_order_date_left():
    counts, first = path_sessions(
        stage="live_small", fewest_paper_days=0, strategies=[], metrics={}, settings=SETTINGS
    )
    assert counts == {} and first is None


def test_dates_are_sessions_of_the_exchange():
    # the 5th session after Friday 18 Dec skips the weekends and Christmas
    assert nth_session(XNYS, TODAY, 1) == date(2026, 12, 21)
    assert nth_session(XNYS, TODAY, 5) == date(2026, 12, 28)
    assert nth_session(XNYS, TODAY, 0) == TODAY


def test_path_dates_give_each_gate_and_the_first_real_order_a_date():
    timeline = PathTimeline(strategies=(_paper(60, 65),), calendar=XNYS)
    dates = path_dates(
        stage="sim_paper",
        fewest_paper_days=20,
        timeline=timeline,
        metrics={},
        settings=SETTINGS,
        today=TODAY,
    )
    assert dates.sessions["stage_gateway_readonly"] == 5
    assert dates.due["stage_gateway_readonly"] == date(2026, 12, 28)
    assert dates.first_real_order_sessions == 5 + 5 + 20 + 1
    assert dates.first_real_order == nth_session(XNYS, TODAY, 31)
    assert dates.first_real_order > dates.due["stage_live_small"]
