"""The limits of a trading run are stored once per set and named by hash
(REQ-PORT-RULE-21)."""

from __future__ import annotations

import sqlite3

import pytest

from stonks.production.risk_limit_sets import limits_entry, with_limits

LIMITS = {"policy": {"max_weight_per_ticker": 0.05}, "strategies": {}}
OTHER = {"policy": {"max_weight_per_ticker": 0.1}, "strategies": {}}


def test_the_same_limits_are_stored_once(state):
    first, again, other = (limits_entry(state, x) for x in (LIMITS, dict(LIMITS), OTHER))
    assert first == again != other
    assert state.count_rows("risk_limit_sets") == 2


def test_a_summary_reads_its_limits_in_full_again(state):
    one, two = limits_entry(state, LIMITS), limits_entry(state, OTHER)
    assert with_limits(state, {"fills": 1, **one}) == {"fills": 1, "risk_limits": LIMITS}
    books = {"a": {"fills": 1, **one}, "b": {**two}, "c": {"risk_limits": OTHER}, "d": {}}
    assert with_limits(state, {"portfolios": books})["portfolios"] == {
        "a": {"fills": 1, "risk_limits": LIMITS},
        "b": {"risk_limits": OTHER},
        "c": {"risk_limits": OTHER},  # a run from before the sets
        "d": {},
    }


def test_a_name_with_no_set_stays_so_the_gap_shows(state):
    summary = {"risk_limits_hash": "gone"}
    assert with_limits(state, summary) == summary


def test_a_set_that_cannot_be_stored_stays_in_the_summary(state):
    state.execute("DROP TABLE risk_limit_sets")
    assert limits_entry(state, LIMITS) == {"risk_limits": LIMITS}


@pytest.mark.parametrize(
    "statement", ["DELETE FROM risk_limit_sets", "UPDATE risk_limit_sets SET limits_json = '{}'"]
)
def test_a_stored_set_never_changes(state, statement):
    limits_entry(state, LIMITS)
    with pytest.raises(sqlite3.Error, match="never"):
        state.execute(statement)
