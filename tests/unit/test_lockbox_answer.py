"""What the kept back months said, and the answer that counts
(REQ-LEAD-LIB-2)."""

from __future__ import annotations

import sqlite3
from datetime import date, datetime

import numpy as np
import pytest

from stonks.insights.lockbox import LockboxAnswer, lockbox_answer
from stonks.lab.lockbox_answers import first_answer, keep_answer, rules_key
from stonks.store.state import SqliteState
from stonks.strategies.examples.buy_and_hold import BuyAndHold
from tests.paper_seed import days

START = date(2026, 1, 1)
N = 500
SPLIT = days(N)[300]


def curve(practice: float, kept: float, noise: float = 0.01) -> list[float]:
    """Alternating daily steps around a mean, before and in the lockbox."""
    swing = np.where(np.arange(N) % 2 == 0, noise, -noise)
    steps = swing + np.where(np.arange(N) < 300, practice, kept)
    return list(10_000.0 * np.exp(np.cumsum(steps)))


def ask(values, *, stamps=None, start=SPLIT, min_sessions=63):
    return lockbox_answer(
        stamps or days(N), values, start, min_sessions=min_sessions, drop_multiple=1.5
    )


def test_the_same_pace_is_about_the_same():
    got = ask(curve(0.0005, 0.0005))
    assert (got.answer, got.sessions) == ("same", 200)


def test_a_slide_in_the_kept_back_months_is_worse():
    assert ask(curve(0.0005, -0.004)).answer == "worse"


def test_a_much_deeper_fall_is_worse_even_when_the_return_recovers():
    values = curve(0.0005, 0.0005)
    values[380] *= 0.6
    assert ask(values).answer == "worse"


@pytest.mark.parametrize("start", [days(N)[20], days(N)[470], date(2030, 1, 1)])
def test_too_few_sessions_on_either_side_is_too_little(start):
    assert ask(curve(0.0005, 0.0005), start=start).answer == "too_little"


def test_nothing_held_in_the_kept_back_months_is_too_little():
    values = curve(0.0005, 0.0005)
    values[299:] = [values[299]] * (N - 299)
    assert ask(values).answer == "too_little"


def test_a_test_that_lost_everything_is_no_answer():
    values = curve(0.0005, 0.0005)
    values[-1] = 0.0
    assert ask(values).answer == "too_little"


def test_intraday_bars_count_one_close_a_day():
    values = curve(0.0005, 0.0005)
    stamps, doubled = [], []
    for day, value in zip(days(N), values, strict=True):
        for hour, factor in ((10, 0.5), (16, 1.0)):
            stamps.append(datetime(day.year, day.month, day.day, hour))
            doubled.append(value * factor)
    got = ask(doubled, stamps=stamps)
    assert (got.answer, got.sessions) == ("same", 200)


# ---- on record ----------------------------------------------------------------


@pytest.fixture
def state(tmp_path):
    with SqliteState(tmp_path / "state.sqlite") as opened:
        opened.migrate()
        yield opened


def keep(state, key, answer, run="run_1"):
    keep_answer(
        state,
        key,
        LockboxAnswer(answer, 90, "why"),
        run_id=run,
        lockbox_start=SPLIT,
        window_end=days(N)[-1],
    )


def test_the_first_answer_that_says_something_counts(state):
    assert first_answer(state, "code:a") is None
    keep(state, "code:a", "too_little")
    assert first_answer(state, "code:a").answer == "too_little"
    keep(state, "code:a", "worse")
    keep(state, "code:a", "same")  # opened again until it pleased
    assert first_answer(state, "code:a").answer == "worse"
    assert first_answer(state, "code:b") is None


def test_an_answer_from_before_a_refit_does_not_count(state):
    keep(state, "code:a", "same")
    assert first_answer(state, "code:a", since="2999-01-01T00:00:00+00:00") is None


def test_answers_are_never_changed_or_deleted(state):
    keep(state, "code:a", "worse")
    for sql in (
        "UPDATE lab_lockbox_answers SET answer = 'same'",
        "DELETE FROM lab_lockbox_answers",
    ):
        with pytest.raises(sqlite3.DatabaseError, match="append-only"):
            state.execute(sql)


def test_the_key_is_the_same_for_the_same_rules_only():
    params = {"ticker": "UP.US", "allocation": 1.0}
    one = BuyAndHold(params)
    assert rules_key(one) == rules_key(BuyAndHold(dict(reversed(params.items()))))
    assert rules_key(one) != rules_key(BuyAndHold({"ticker": "UP.US", "allocation": 0.5}))
    assert "UP.US" not in rules_key(one)
