"""CHAT-PERF-14: the first words of a warm model, against the 3 s and 8 s goal."""

from __future__ import annotations

import pytest

from stonks.assistant.first_words import MIN_ANSWERS, first_words


def test_a_cold_load_and_a_turn_with_no_words_do_not_count():
    got = first_words([(2000, 40), (60_000, 55_000), (None, None), (1000, None)])
    assert (got.answers, got.p50_ms, got.p95_ms) == (2, 1000, 2000)


def test_no_warm_answers_say_nothing():
    got = first_words([(60_000, 55_000)])
    assert (got.answers, got.p50_ms, got.on_goal) == (0, None, None)


def test_too_few_answers_give_figures_and_no_verdict():
    assert first_words([(1000, 0)] * (MIN_ANSWERS - 1)).on_goal is None


@pytest.mark.parametrize(
    ("times", "on_goal"),
    [
        ([3000] * 19 + [60_000], True),  # one slow answer in twenty is allowed
        ([3001] * 20, False),  # the middle one is late
        ([1000] * 18 + [8001] * 2, False),  # two in twenty are too slow
        ([1000] * 18 + [8000] * 2, True),
    ],
)
def test_both_halves_of_the_goal_count(times, on_goal):
    assert first_words([(t, 0) for t in times]).on_goal is on_goal
