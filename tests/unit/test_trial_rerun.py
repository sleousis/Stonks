"""The version on trial, rerun over its days on trial (REQ-LEAD-GAP-9):
revised data moves a past value and is named, a new version of the code is
no revision, and the rerun counts no look."""

from __future__ import annotations

import sqlite3
from datetime import UTC, date, datetime, timedelta

import pytest

from stonks.core.clock import FixedClock
from stonks.production.trial_rerun import latest_rerun, on_trial_since, rerun_trials
from stonks.registry.store import StrategyRegistry
from stonks.strategies.examples.buy_and_hold import BuyAndHold

SINCE = date(2026, 3, 2)
CASH = 10_000.0


def _at(day: date) -> FixedClock:
    return FixedClock(datetime(day.year, day.month, day.day, 9, 0, tzinfo=UTC))


@pytest.fixture
def registry(state, tmp_path):
    reg = StrategyRegistry(state=state, artifacts_dir=tmp_path / "artifacts", clock=_at(SINCE).now)
    reg.register(BuyAndHold({"ticker": "UP.US", "allocation": 1.0}), reports=[], strategy_id="mom")
    return reg


class Runner:
    """A backtest over given daily returns, with what it was asked."""

    def __init__(self, returns):
        self.returns = returns
        self.asked = []

    def __call__(self, strategies, weights, book, start, end, currency):
        self.asked.append((len(strategies), weights, book.cash, start, end))
        days, curve = [start], [book.cash]
        for i, r in enumerate(self.returns, start=1):
            days.append(start + timedelta(days=i))
            curve.append(curve[-1] * (1 + r))
        return days, curve, []


def _rerun(state, registry, run, through, code="c1"):
    return rerun_trials(state, registry, run, through=through, initial_cash=CASH, code=code,
                        clock=_at(through))  # fmt: skip


def test_it_covers_the_days_on_trial(state, registry):
    assert on_trial_since(state, "mom") == SINCE
    run = Runner([0.01, 0.02])
    out = _rerun(state, registry, run, SINCE + timedelta(days=2))
    assert out.ran == ["mom"] and out.moved == {}
    assert run.asked == [(1, [1.0], CASH, SINCE, SINCE + timedelta(days=2))]
    found = latest_rerun(state, "mom")
    assert found.on_trial_since == SINCE and found.missing is None
    assert [round(v, 6) for _, v in found.points] == [1.0, 1.01, 1.0302]


def test_revised_data_names_the_day_once_with_both_values(state, registry):
    _rerun(state, registry, Runner([0.01, 0.02, 0.0]), SINCE + timedelta(days=3))
    out = _rerun(state, registry, Runner([0.01, 0.05, 0.0, 0.01]), SINCE + timedelta(days=4))
    assert out.moved == {"mom": 1}  # the day after it moved only because of it
    [move] = latest_rerun(state, "mom").moves
    assert move.day == SINCE + timedelta(days=2)
    assert (round(move.old_growth, 4), round(move.new_growth, 4)) == (1.0302, 1.0605)
    again = _rerun(state, registry, Runner([0.01, 0.05, 0.0, 0.01]), SINCE + timedelta(days=5))
    assert again.moved == {}
    assert len(latest_rerun(state, "mom").moves) == 1
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        state.execute("DELETE FROM trial_rerun_moves")


def test_another_code_version_is_no_revision(state, registry):
    _rerun(state, registry, Runner([0.01, 0.02]), SINCE + timedelta(days=2), code="c1")
    out = _rerun(state, registry, Runner([0.03, 0.02]), SINCE + timedelta(days=3), code="c2")
    assert out.moved == {} and latest_rerun(state, "mom").moves == ()


def test_a_rerun_that_fails_says_so_and_keeps_the_last_line(state, registry):
    _rerun(state, registry, Runner([0.01]), SINCE + timedelta(days=1))

    def broken(*a):
        raise RuntimeError("no prices for UP.US")

    out = _rerun(state, registry, broken, SINCE + timedelta(days=8))
    assert out.failed == ["mom"]
    found = latest_rerun(state, "mom")
    assert found.missing and "UP.US" not in found.missing
    assert len(found.points) == 2


def test_its_first_session_is_still_ahead(state, registry):
    assert _rerun(state, registry, Runner([]), SINCE).ran == []
    assert latest_rerun(state, "mom") is None


def test_it_counts_no_look_and_writes_nothing_else(state, registry):
    def counts():
        tables = [r["name"] for r in state.sql("SELECT name FROM sqlite_master WHERE type='table'")]
        return {t: state.sql(f'SELECT COUNT(*) AS n FROM "{t}"')[0]["n"] for t in tables}

    before = counts()
    _rerun(state, registry, Runner([0.01]), SINCE + timedelta(days=1))
    _rerun(state, registry, Runner([0.02]), SINCE + timedelta(days=2))
    after = counts()
    changed = {t for t in after if after[t] != before[t]}
    assert changed <= {"trial_reruns", "trial_rerun_moves", "sqlite_sequence"}


def test_an_approved_strategy_followed_on_paper_is_rerun_too(state, registry):
    """REQ-LEAD-GAP-2: its followers see their result next to the replay."""
    registry.set_status(
        "mom", "active", actor="user:o", reason="its trial went well enough", override=True
    )
    through = SINCE + timedelta(days=2)
    assert _rerun(state, registry, Runner([0.01, 0.02]), through).ran == []
    state.execute(
        "INSERT INTO subscriptions (id, user_id, strategy_id, portfolio_id, mode, created_at,"
        " updated_at) SELECT 'sub_1', owner_id, 'mom', id, 'paper', 'x', 'x' FROM portfolios"
        " WHERE id = 'pf_default'"
    )
    assert _rerun(state, registry, Runner([0.01, 0.02]), through).ran == ["mom"]
