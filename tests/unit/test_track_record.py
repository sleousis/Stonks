"""REQ-LEAD-LIB-9: how many strategies that finished their paper period did
as well as their test suggested, stopped and retired ones counted, and no
share below 10."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from stonks.app.track_record import (
    MIN_SHOWN,
    PaperEntry,
    paper_outcome,
    track_record,
)
from stonks.config import GoLivePolicy
from stonks.core.protocols import SurvivalReport

POLICY = GoLivePolicy(min_days=5, use_min_trl=False, max_drift=0.10)


def _oos(cagr: float | None) -> list[SurvivalReport]:
    metrics = {} if cagr is None else {"cagr_oos": cagr}
    return [SurvivalReport(test_id="oos", passed=True, metrics=metrics, notes="")]


def _book(values: list[float]) -> list[tuple[date, float]]:
    start = date(2026, 2, 2)
    return [(start + timedelta(days=i), v) for i, v in enumerate(values)]


def _entry(values, *, cagr=0.0, status="shadow") -> PaperEntry:
    return PaperEntry(status=status, points=_book(values), reports=_oos(cagr))


def test_a_strategy_still_in_its_paper_period_is_not_counted():
    assert paper_outcome(_entry([100, 101, 102]), POLICY) == "running"
    assert paper_outcome(_entry([]), POLICY) == "running"


def test_a_paper_result_close_to_or_above_its_test_held_up():
    assert paper_outcome(_entry([100, 101, 99, 100, 95]), POLICY) == "held_up"  # -5%, gap -5%
    assert paper_outcome(_entry([100, 110, 120, 130, 140]), POLICY) == "held_up"


def test_a_paper_result_well_below_its_test_fell_short():
    assert paper_outcome(_entry([100, 95, 90, 88, 85]), POLICY) == "fell_short"  # -15%


def test_only_the_paper_period_counts_not_the_days_after_it():
    later_crash = [100, 101, 102, 103, 104, 50, 40]
    assert paper_outcome(_entry(later_crash), POLICY) == "held_up"


def test_without_a_test_expectation_it_never_counts_as_held_up():
    entry = PaperEntry(status="shadow", points=_book([100, 101, 102, 103, 104]), reports=[])
    assert paper_outcome(entry, POLICY) == "fell_short"
    assert paper_outcome(_entry([100, 101, 102, 103, 104], cagr=None), POLICY) == "fell_short"


def test_retired_ones_are_counted_and_ending_early_is_falling_short():
    assert paper_outcome(_entry([100, 110, 120, 130, 140], status="retired"), POLICY) == "held_up"
    assert paper_outcome(_entry([100, 99], status="retired"), POLICY) == "fell_short"
    # retired before its first paper day: it never had a paper period
    assert paper_outcome(_entry([], status="retired"), POLICY) == "running"


def test_the_share_is_shown_only_from_ten_finished():
    good = _entry([100, 101, 102, 103, 104])
    bad = _entry([100, 90, 85, 80, 75])
    running = _entry([100])
    nine = track_record([good] * 6 + [bad] * 3 + [running] * 4, POLICY)
    assert (nine.finished, nine.held_up, nine.shown) == (9, None, False)
    assert nine.min_shown == MIN_SHOWN == 10
    ten = track_record([good] * 7 + [bad] * 3 + [running], POLICY)
    assert (ten.finished, ten.held_up, ten.shown) == (10, 7, True)


def test_an_empty_install_has_nothing_to_show():
    got = track_record([], POLICY)
    assert (got.finished, got.held_up, got.shown) == (0, None, False)


@pytest.mark.parametrize("status", ["shadow", "active", "retired"])
def test_every_status_counts(status):
    got = track_record([_entry([100, 101, 102, 103, 104], status=status)] * 10, POLICY)
    assert (got.finished, got.held_up) == (10, 10)
