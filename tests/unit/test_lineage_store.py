"""Lineages and looks on a state store (REQ-FLOW-HONEST-2, -3, -16)."""

from __future__ import annotations

import sqlite3
from datetime import UTC, date, datetime, timedelta

import numpy as np
import pytest

from stonks.lab.lineage import LineageStore
from stonks.store.state import SqliteState

START, END = date(2024, 1, 1), date(2025, 12, 13)


@pytest.fixture
def state(tmp_path):
    with SqliteState(tmp_path / "state.sqlite") as s:
        s.migrate()
        yield s


def _look(store, lineage, key="k", **kw):
    return store.open_look(
        lineage.id, key, **({"meaning": "m", "kind": "backtest", "start": START, "end": END} | kw)
    )


def test_a_look_counts_while_it_runs_and_is_given_back_once(state):
    store = LineageStore(state)
    lineage = store.start(None, practice_end=END)
    look = _look(store, lineage)
    assert look.new and store.n_looks(lineage.id) == 1
    store.give_back(look)
    assert store.n_looks(lineage.id) == 0
    again = _look(store, lineage)
    store.show(again)
    store.give_back(again)  # too late: it was shown
    assert store.n_looks(lineage.id) == 1
    assert not _look(store, lineage).new


def test_a_job_that_goes_on_after_a_restart_is_one_run(state):
    store = LineageStore(state)
    lineage = store.start(None, practice_end=END)
    for _ in range(2):
        look = _look(store, lineage, run_key="job")
    store.show(look)
    assert [r["status"] for r in state.sql("SELECT status FROM flow_look_runs")] == ["shown"]


def test_a_shell_run_that_never_ended_is_given_back_after_a_day(state):
    store = LineageStore(state)
    lineage = store.start(None, practice_end=END)
    _look(store, lineage)
    store.settle_stopped()
    assert store.n_looks(lineage.id) == 1
    LineageStore(state, now=datetime.now(UTC) + timedelta(hours=25)).settle_stopped()
    assert store.n_looks(lineage.id) == 0


def test_the_evidence_leaves_the_judged_look_out(state):
    store = LineageStore(state)
    lineage = store.start(None, practice_end=END)
    first, second = _look(store, lineage, "a"), _look(store, lineage, "b")
    store.show(first, returns=np.array([0.01, -0.02, 0.03]), per_year=365.0, n_trials=12)
    store.show(second, returns=np.array([0.0, 0.1, 0.2]))
    evidence = store.evidence(lineage.id, without=second.id)
    assert evidence.n_before == 12
    (series,) = evidence.series
    np.testing.assert_allclose(series.returns, [0.01, -0.02, 0.03], rtol=1e-6)
    assert series.per_year == 365.0


def test_joining_keeps_every_look_once_and_the_later_practice_end(state):
    store = LineageStore(state)
    old, new = store.start(None, practice_end=END), store.start(None, practice_end=END)
    store.move_practice_end(new.id, date(2026, 1, 10), moved_by=None)
    store.give_back(_look(store, old, "same"))
    for lineage, key in ((new, "same"), (old, "a"), (new, "b")):
        store.show(_look(store, lineage, key))
    joined = store.join(store.get(new.id), old)
    assert joined.id == old.id == store.get(new.id).id
    assert store.n_looks(old.id) == 3
    assert joined.practice_end == date(2026, 1, 10)
    assert [m.to_day for m in store.moves(old.id)] == [date(2026, 1, 10)] * 2


def test_the_practice_end_never_moves_back_even_in_sql(state):
    store = LineageStore(state)
    lineage = store.start(None, practice_end=END)
    for day in (END, END - timedelta(days=1)):
        with pytest.raises(ValueError, match="only moves forward"):
            store.move_practice_end(lineage.id, day, moved_by=None)
    for value in ("2020-01-01", None):
        with pytest.raises(sqlite3.IntegrityError, match="only moves forward"):
            state.execute("UPDATE flow_lineages SET practice_end = ?", [value])
