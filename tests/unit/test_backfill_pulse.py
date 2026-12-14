"""The pulse of a running backfill (REQ-DATA-BF-13): when the work last
moved, over processes and restarts, without a scan of the units."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from stonks.ingest.backfill import pulse as pulse_mod
from stonks.ingest.backfill.pulse import (
    PulseWriter,
    end_stale_pulse,
    pulse_path,
    read_pulse,
)

NOW = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)


class _Clock:
    now = NOW

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def state_path(tmp_path):
    return tmp_path / "state.sqlite"


def test_a_run_is_active_from_start_to_end(state_path):
    assert read_pulse(state_path) is None
    writer = PulseWriter(state_path, clock=_Clock())
    writer.start()
    pulse = read_pulse(state_path)
    assert pulse is not None and pulse.active and pulse.moved_at == NOW
    writer.end()
    ended = read_pulse(state_path)
    assert ended is not None and not ended.active


def test_quiet_time_counts_from_the_last_move(state_path, monkeypatch):
    monkeypatch.setattr(pulse_mod, "_WRITE_SECONDS", 0.0)
    clock = _Clock()
    writer = PulseWriter(state_path, clock=clock)
    writer.start()
    clock.now = NOW + timedelta(minutes=10)
    writer.moved()
    pulse = read_pulse(state_path)
    assert pulse is not None
    assert pulse.quiet_seconds(NOW + timedelta(minutes=30)) == 20 * 60


def test_a_wait_on_purpose_is_not_quiet_time(state_path):
    """The run sleeps for hours until the budget resets: no stall."""
    writer = PulseWriter(state_path, clock=_Clock())
    writer.start()
    writer.waiting(NOW + timedelta(hours=12))
    pulse = read_pulse(state_path)
    assert pulse is not None
    assert pulse.quiet_seconds(NOW + timedelta(hours=11)) == 0
    assert pulse.quiet_seconds(NOW + timedelta(hours=14)) == 2 * 3600
    writer.moved()  # back at work: the wait is forgotten at once
    moved = read_pulse(state_path)
    assert moved is not None and moved.waiting_until is None


@pytest.mark.parametrize("alive", [True, None])
def test_a_run_whose_process_died_is_over(state_path, monkeypatch, alive):
    PulseWriter(state_path, clock=_Clock()).start()
    pulse = read_pulse(state_path)
    assert pulse is not None
    monkeypatch.setattr(pulse_mod, "owner_alive", lambda owner: alive)
    assert pulse.active
    monkeypatch.setattr(pulse_mod, "owner_alive", lambda owner: False)
    assert not pulse.active


def test_a_torn_file_accuses_nobody(state_path):
    pulse_path(state_path).write_text('{"owner": "x"', encoding="utf-8")
    assert read_pulse(state_path) is None


def test_a_pulse_that_cannot_be_written_never_raises(tmp_path):
    writer = PulseWriter(tmp_path / "missing" / "state.sqlite", clock=_Clock())
    writer.start()
    writer.moved()
    writer.end()


def test_app_start_ends_only_a_run_whose_process_is_gone(state_path, monkeypatch):
    PulseWriter(state_path, clock=_Clock()).start()
    end_stale_pulse(state_path)  # this process lives: left alone
    assert read_pulse(state_path) is not None
    monkeypatch.setattr(pulse_mod, "owner_alive", lambda owner: None)
    end_stale_pulse(state_path)
    assert read_pulse(state_path) is None
