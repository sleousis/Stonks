"""A capability only known by asking (REQ-ADV-OPTLIVE-12): the last answer
per portfolio, replaced at each check."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from stonks.core.clock import FakeClock
from stonks.execution.brokers.capability_checks import last_check, record_check
from stonks.store.state import SqliteState

T1 = datetime(2026, 10, 15, 13, 0, tzinfo=UTC)


@pytest.fixture
def state(tmp_path):
    with SqliteState(tmp_path / "s.sqlite") as s:
        s.migrate()
        yield s


def test_no_check_reads_as_unknown(state):
    assert last_check(state, "pf_default", "option_quotes") is None


def test_the_last_answer_wins(state):
    record_check(state, "pf_default", "option_quotes", False, "none came back", clock=FakeClock(T1))
    got = last_check(state, "pf_default", "option_quotes")
    assert got is not None and got.available is False and got.detail == "none came back"
    assert got.checked_at.startswith("2026-10-15")
    record_check(state, "pf_default", "option_quotes", True, clock=FakeClock(T1))
    got = last_check(state, "pf_default", "option_quotes")
    assert got is not None and got.available is True and got.detail is None


def test_before_the_migration_nothing_is_recorded_or_read(tmp_path):
    with SqliteState(tmp_path / "bare.sqlite") as bare:
        record_check(bare, "pf_default", "option_quotes", False)
        assert last_check(bare, "pf_default", "option_quotes") is None
