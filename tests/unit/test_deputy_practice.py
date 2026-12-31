"""The yearly practice's record and its health check (REQ-OPS-ABS-6)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from stonks.config import HealthConfig, Settings
from stonks.production import deputy_practice as practice
from stonks.production.deputy_practice import PracticeError, practice_check
from stonks.store.state import SqliteState

NOW = datetime(2026, 12, 29, 12, tzinfo=UTC)


@pytest.fixture
def state(tmp_path):
    with SqliteState(tmp_path / "state.sqlite") as s:
        s.migrate()
        yield s


@pytest.fixture
def real_money(monkeypatch):
    monkeypatch.setattr(practice, "real_money_portfolios", lambda state, settings: ["pf_default"])


def _check(state, now=NOW):
    return practice_check(state, Settings(), HealthConfig(), now)


def _practise(state, at: datetime):
    practice.arrange(state, "pf_paper", actor="user:admin", now=at)
    practice.start(state, actor="user:deputy", now=at)
    practice.record_stop(state, 7, actor="user:deputy", now=at + timedelta(seconds=42))
    return practice.finish(state, "", actor="user:deputy", now=at + timedelta(minutes=2))


def test_the_time_from_start_to_stop_is_kept(state):
    done = _practise(state, NOW)
    assert (done.status, done.seconds, done.halt_id, done.unclear) == ("done", 42.0, 7, "")
    assert practice.open_practice(state) is None


def test_steps_out_of_order_and_another_deputy_are_refused(state):
    with pytest.raises(PracticeError, match="no practice is waiting"):
        practice.start(state, actor="user:deputy", now=NOW)
    practice.arrange(state, "pf_paper", actor="user:admin", now=NOW)
    with pytest.raises(PracticeError, match="already waiting"):
        practice.arrange(state, "pf_other", actor="user:admin", now=NOW)
    with pytest.raises(PracticeError, match="arranged"):
        practice.finish(state, "", actor="user:deputy", now=NOW)
    practice.start(state, actor="user:deputy", now=NOW)
    with pytest.raises(PracticeError, match="another deputy"):
        practice.record_stop(state, 1, actor="user:other", now=NOW)


def test_paper_only_installs_owe_no_practice(state):
    check = _check(state)
    assert check.ok and "no portfolio trades real money" in check.detail


def test_real_money_without_a_practice_warns_and_never_fails(state, real_money):
    check = _check(state)
    assert not check.ok and check.warning and "never practised" in check.detail


def test_a_practice_counts_for_a_year(state, real_money):
    done = _practise(state, NOW)
    finished = datetime.fromisoformat(done.finished_at)
    assert _check(state, finished + timedelta(days=365)).ok
    late = _check(state, finished + timedelta(days=366))
    assert not late.ok and late.warning and "due" in late.detail


def test_a_practice_called_off_does_not_count(state, real_money):
    practice.arrange(state, "pf_paper", actor="user:admin", now=NOW)
    practice.call_off(state, now=NOW)
    assert not _check(state).ok
