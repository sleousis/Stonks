"""What the months kept back say (REQ-FLOW-HONEST-9)."""

from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pytest

from stonks.lab.final_check import judge

DAYS = [date(2023, 1, 2) + timedelta(days=i) for i in range(1000)]
FIRST_KEPT = DAYS[750]


def _run(before: float, after: float, *, trades: int = 40, kept: int = 250, seed: int = 3):
    rng = np.random.default_rng(seed)
    n = 749 + kept
    noise = rng.normal(0, 0.01, n)
    noise -= np.r_[np.full(749, noise[:749].mean()), np.full(kept, noise[749:].mean())]
    drift = np.r_[np.full(749, before), np.full(kept, after)]
    equity = np.cumprod(np.r_[1.0, 1 + drift + noise])
    exits = [FIRST_KEPT + timedelta(days=i % kept) for i in range(trades)] + DAYS[:50]
    return judge(DAYS[: n + 1], equity, exits, first_kept=FIRST_KEPT, per_year=252)


def test_about_the_same_when_it_goes_on():
    found = _run(0.0008, 0.0006)
    assert found.answer == "same"
    assert (found.practice.days, found.kept_back.days) == (749, 250)
    assert found.kept_back.trades == 40 and found.practice.trades == 50


def test_a_better_year_is_not_said_to_be_better():
    assert _run(0.0002, 0.003).answer == "same"


def test_worse_when_far_below_and_when_it_turns_into_a_loss():
    assert _run(0.002, 0.0003).answer == "worse"
    lost = _run(0.0003, -0.0001)
    assert lost.apart is not None and lost.apart > -1
    assert lost.answer == "worse"


@pytest.mark.parametrize("how", [{"trades": 9}, {"kept": 60}])
def test_too_little_to_tell(how):
    assert _run(0.001, -0.01, **how).answer == "too_little"


def test_an_account_that_never_moved_says_nothing():
    found = judge(DAYS, [1.0] * len(DAYS), [], first_kept=FIRST_KEPT, per_year=252)
    assert found.answer == "too_little" and found.apart is None
    empty = judge([], [], [], first_kept=FIRST_KEPT, per_year=252)
    assert empty.answer == "too_little"
