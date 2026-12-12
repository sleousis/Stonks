"""The install's tick lock (REQ-PORT-TICK-9): one real tick at a time
across the API, the schedulers and the CLI."""

from __future__ import annotations

import json

import pytest

from stonks.production import tick_lock as tl
from stonks.store.filelock import FileLock
from stonks.store.state import SqliteState


@pytest.fixture
def state(tmp_path):
    s = SqliteState(tmp_path / "state.sqlite")
    s.migrate()
    yield s
    s.close()


def test_the_lock_file_sits_next_to_the_state_file(tmp_path):
    assert tl.tick_lock_path(tmp_path / "state.sqlite") == tmp_path / "state.sqlite.tick.lock"


def test_a_second_holder_is_refused_with_the_running_tick_named(state):
    state.execute(
        "INSERT INTO tick_runs (id, started_at, status, summary_json) VALUES (?, ?, 'running', ?)",
        [
            "tick_2026-03-20_abc",
            "2026-03-20T21:00:00+00:00",
            json.dumps({"owner": {"host": "box", "pid": 4242}}),
        ],
    )
    other = FileLock(tl.tick_lock_path(state.path), timeout=0.0)  # another process
    other.acquire()
    try:
        assert tl.tick_running(state.path)
        with pytest.raises(tl.TickRunningError) as err, tl.tick_lock(state, wait=0.0):
            pass
    finally:
        other.release()
    message = str(err.value)
    assert "tick_2026-03-20_abc" in message and "4242" in message and "box" in message
    assert not tl.tick_running(state.path)


def test_a_held_lock_with_no_running_row_still_refuses_in_plain_words(state):
    with (
        tl.tick_lock(state),
        pytest.raises(tl.TickRunningError, match="try again"),
        tl.tick_lock(state, wait=0.0, action="a model swap"),
    ):
        pass


def test_the_lock_is_free_again_after_the_block_even_on_error(state):
    with pytest.raises(ValueError), tl.tick_lock(state):
        raise ValueError("boom")
    assert not tl.tick_running(state.path)
    with tl.tick_lock(state, wait=0.0):
        assert tl.tick_running(state.path)


def test_no_lock_file_reads_as_not_running(tmp_path):
    assert tl.tick_running(tmp_path / "state.sqlite") is False
