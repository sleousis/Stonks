"""Lab governance rules from the owner's decisions of 2026-12-06: the
hypothesis rule (REQ-LAB-RUN-12), request limits (REQ-LAB-PERF-1,
REQ-LAB-SWEEP-6) and the lockbox dates (REQ-LAB-DATA-12)."""

from __future__ import annotations

from datetime import date

import pytest
from pydantic import ValidationError

from stonks.app.lab import LabRunRequest
from stonks.app.strategies import StrategyRef
from stonks.app.sweep import SweepRequest
from stonks.lab.governance import (
    LabLimitSettings,
    check_request_limits,
    check_sweep_limits,
    hypothesis_problem,
    lockbox_start,
)

GOOD = "Winners keep winning for months"
MOMENTUM = "stonks.strategies.examples.momentum:Momentum"


def _run(**extra) -> LabRunRequest:
    return LabRunRequest(
        strategy=StrategyRef(class_path=MOMENTUM),
        universe=["A.US"],
        start=date(2025, 1, 1),
        end=date(2025, 6, 1),
        **extra,
    )


def _sweep(**extra) -> SweepRequest:
    return SweepRequest(universe=["A.US"], start=date(2025, 1, 1), end=date(2025, 6, 1), **extra)


# ---- REQ-LAB-RUN-12: the hypothesis rule ---------------------------------------------


def test_a_hypothesis_needs_20_characters_and_a_premortem():
    assert hypothesis_problem(GOOD, "Chop") is None
    assert "at least 20 characters" in (hypothesis_problem("too short", "Chop") or "")
    assert "at least 20 characters" in (hypothesis_problem("   ", "Chop") or "")
    assert "premortem" in (hypothesis_problem(GOOD, None) or "")
    assert "premortem" in (hypothesis_problem(GOOD, "  ") or "")


@pytest.mark.parametrize("flag", ["register_strategy", "register_if_passes"])
def test_a_registering_run_without_a_hypothesis_is_refused(flag):
    """REQ-LAB-RUN-12: a registering run commits to a hypothesis first (P1)."""
    with pytest.raises(ValidationError, match="hypothesis"):
        _run(**{flag: True})
    with pytest.raises(ValidationError, match="20 characters"):
        _run(**{flag: True}, hypothesis="short", premortem="Chop")
    with pytest.raises(ValidationError, match="premortem"):
        _run(**{flag: True}, hypothesis=GOOD)
    assert _run(**{flag: True}, hypothesis=GOOD, premortem="Chop").registers


def test_an_exploratory_run_may_leave_the_hypothesis_empty():
    assert _run().hypothesis is None


def test_every_sweep_needs_a_hypothesis_and_a_premortem():
    """REQ-LAB-RUN-12 (owner LAB4): the rule also applies to sweeps."""
    with pytest.raises(ValidationError, match="hypothesis"):
        _sweep()
    with pytest.raises(ValidationError, match="premortem"):
        _sweep(hypothesis=GOOD)
    assert _sweep(hypothesis=GOOD, premortem="Chop").hypothesis == GOOD


# ---- REQ-LAB-PERF-1 and REQ-LAB-SWEEP-6: request limits ---------------------------------


def test_the_default_limits_are_the_owners():
    limits = LabLimitSettings()
    assert limits.max_tickers == 1_000
    assert limits.max_window_years_daily == 30
    assert limits.max_window_years_intraday == 2
    assert limits.max_sweep_strategies == 50
    assert limits.max_sweep_tickers == 500


def test_more_than_1000_tickers_is_refused_in_words():
    limits = LabLimitSettings()
    check_request_limits(
        limits, intraday=False, start=date(2020, 1, 1), end=date(2021, 1, 1), n_tickers=1_000
    )
    with pytest.raises(ValueError, match=r"1,001 tickers is more than the 1,000"):
        check_request_limits(
            limits, intraday=False, start=date(2020, 1, 1), end=date(2021, 1, 1), n_tickers=1_001
        )


def test_ranking_on_daily_bars_takes_5000_tickers():
    """Owner LEAD8 (REQ-LAB-PERF-1): only a ranking run on daily bars."""
    limits = LabLimitSettings()
    day = {"start": date(2020, 1, 1), "end": date(2025, 1, 1)}
    check_request_limits(limits, intraday=False, n_tickers=5_000, ranking=True, **day)
    with pytest.raises(ValueError, match=r"5,001 tickers is more than the 5,000"):
        check_request_limits(limits, intraday=False, n_tickers=5_001, ranking=True, **day)
    short = {"start": date(2024, 6, 1), "end": date(2025, 1, 1)}
    with pytest.raises(ValueError, match="daily bars only"):
        check_request_limits(limits, intraday=True, n_tickers=1_001, ranking=True, **short)


def test_only_the_strategies_that_rank_their_universe_say_so():
    from stonks.lab.governance import ranks_universe
    from stonks.strategies.examples.factor_strategy import FactorStrategy
    from stonks.strategies.examples.learning_ranker import LearningRanker
    from stonks.strategies.examples.momentum import Momentum

    assert ranks_universe(FactorStrategy) and ranks_universe(LearningRanker)
    assert not ranks_universe(Momentum)


def test_the_window_is_capped_per_interval():
    limits = LabLimitSettings()
    check_request_limits(
        limits, intraday=False, start=date(1996, 1, 1), end=date(2025, 12, 1), n_tickers=1
    )
    with pytest.raises(ValueError, match="30 years of daily bars"):
        check_request_limits(
            limits, intraday=False, start=date(1990, 1, 1), end=date(2025, 1, 1), n_tickers=1
        )
    check_request_limits(
        limits, intraday=True, start=date(2024, 1, 2), end=date(2025, 12, 1), n_tickers=1
    )
    with pytest.raises(ValueError, match="2 years of intraday bars"):
        check_request_limits(
            limits, intraday=True, start=date(2022, 1, 1), end=date(2025, 1, 1), n_tickers=1
        )


def test_a_sweep_takes_at_most_50_strategies_and_500_tickers():
    limits = LabLimitSettings()
    check_sweep_limits(limits, n_strategies=50, n_tickers=500)
    with pytest.raises(ValueError, match="51 strategies is more than the 50"):
        check_sweep_limits(limits, n_strategies=51, n_tickers=1)
    with pytest.raises(ValueError, match="501 tickers is more than the 500"):
        check_sweep_limits(limits, n_strategies=1, n_tickers=501)


# ---- REQ-LAB-DATA-12: the lockbox dates ----------------------------------------------------


def test_the_lockbox_is_the_last_12_months():
    assert lockbox_start(date(2026, 12, 6), 12) == date(2025, 12, 6)
    assert lockbox_start(date(2026, 3, 31), 1) == date(2026, 2, 28)
    assert lockbox_start(date(2024, 3, 31), 1) == date(2024, 2, 29)
    assert lockbox_start(date(2026, 1, 15), 14) == date(2024, 11, 15)
    assert lockbox_start(date(2026, 12, 6), 0) is None
