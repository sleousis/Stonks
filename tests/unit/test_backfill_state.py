"""Backfill progress in the state database (migration 061)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest

from stonks.ingest.backfill.state import BackfillState, UnitSpec


class _Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 10, 12, 12, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def clock() -> _Clock:
    return _Clock()


@pytest.fixture
def bstate(state, clock) -> BackfillState:
    return BackfillState(state, clock=clock)


def test_ready_after_migration(bstate):
    assert bstate.ready()


def test_listing_twice_keeps_progress(bstate):
    assert bstate.add_units("daily", [UnitSpec("A.US", "US"), UnitSpec("B.US", "US")]) == 2
    unit = bstate.next_units("daily", 1)[0]
    bstate.mark_done(unit, calls=1, rows=10)
    assert bstate.add_units("daily", [UnitSpec("A.US", "US"), UnitSpec("C.US", "US")]) == 1
    summary = bstate.summary()["daily"]
    assert (summary.done, summary.pending, summary.calls, summary.rows) == (1, 2, 1, 10)
    assert bstate.listed_at("daily") is not None


def test_units_run_by_priority_then_key_and_skip_those_in_flight(bstate):
    bstate.add_units(
        "daily",
        [UnitSpec("Z.US", "US", 0), UnitSpec("A.LSE", "LSE", 1), UnitSpec("B.US", "US", 0)],
    )
    assert [u.key for u in bstate.next_units("daily", 10)] == ["B.US", "Z.US", "A.LSE"]
    assert [u.key for u in bstate.next_units("daily", 10, exclude=["B.US"])] == ["Z.US", "A.LSE"]


def test_the_exchange_filter_keeps_market_wide_units(bstate):
    bstate.add_units(
        "mixed", [UnitSpec("A.US", "US"), UnitSpec("B.LSE", "LSE"), UnitSpec("earnings")]
    )
    keys = [u.key for u in bstate.next_units("mixed", 10, exchanges=["US"])]
    assert keys == ["A.US", "earnings"]


def test_failures_back_off_then_give_up(bstate, clock):
    bstate.add_units("daily", [UnitSpec("A.US", "US")])
    unit = bstate.next_units("daily", 1)[0]
    status = bstate.mark_failure(
        unit, error="boom", calls=1, max_attempts=3, backoff=timedelta(minutes=10)
    )
    assert status == "retry"
    assert bstate.next_units("daily", 1) == []  # waiting
    clock.now += timedelta(minutes=11)
    unit = bstate.next_units("daily", 1)[0]
    assert unit.attempts == 1
    bstate.mark_failure(unit, error="boom", calls=1, max_attempts=3, backoff=timedelta(minutes=10))
    clock.now += timedelta(minutes=19)
    assert bstate.next_units("daily", 1) == []  # the wait doubled to 20 minutes
    clock.now += timedelta(minutes=2)
    unit = bstate.next_units("daily", 1)[0]
    assert (
        bstate.mark_failure(
            unit, error="x" * 900, calls=1, max_attempts=3, backoff=timedelta(minutes=10)
        )
        == "failed"
    )
    summary = bstate.summary()["daily"]
    assert (summary.failed, summary.calls, summary.remaining) == (1, 3, 0)
    assert bstate.retry_failed(["daily"]) == 1
    assert bstate.next_units("daily", 1)[0].attempts == 0
    # due now, so a run already past the phase comes back to it
    assert bstate.next_retry_at(["daily"]) == clock.now


def test_failed_units_are_listed_with_their_last_error(bstate, clock):
    """REQ-DATA-BF-12: what failed and why, without SQL."""
    assert bstate.failed_units(limit=10) == ([], 0)
    for phase, keys in (("daily", ["A.US", "B.US", "C.US"]), ("news", ["A.US"])):
        bstate.add_units(phase, [UnitSpec(k, "US") for k in keys])
    for phase, key in (("daily", "A.US"), ("daily", "B.US"), ("news", "A.US")):
        unit = next(u for u in bstate.next_units(phase, 5) if u.key == key)
        clock.now += timedelta(minutes=1)
        bstate.mark_failure(unit, error=f"no {key}", calls=1, max_attempts=1, backoff=timedelta(0))
    units, total = bstate.failed_units(limit=2)
    assert total == 3
    assert [(u.phase, u.key, u.error) for u in units] == [
        ("daily", "B.US", "no B.US"),
        ("daily", "A.US", "no A.US"),
    ]
    assert units[0].attempts == 1 and units[0].exchange == "US"
    assert [u.phase for u in bstate.failed_units(limit=2, offset=2)[0]] == ["news"]
    assert bstate.failed_units(["news"], limit=5)[1] == 1
    assert bstate.failed_units(["fx"], limit=5) == ([], 0)


def test_next_retry_at_names_the_earliest_wait(bstate, clock):
    bstate.add_units("daily", [UnitSpec("A.US", "US")])
    unit = bstate.next_units("daily", 1)[0]
    bstate.mark_failure(unit, error="e", calls=0, max_attempts=5, backoff=timedelta(minutes=30))
    assert bstate.next_retry_at(["daily"]) == clock.now + timedelta(minutes=30)
    assert bstate.next_retry_at(["other"]) is None


def test_progress_keeps_the_cursor_and_the_unit_pending(bstate):
    bstate.add_units("intraday_1h", [UnitSpec("A.US", "US")])
    unit = bstate.next_units("intraday_1h", 1)[0]
    bstate.mark_progress(unit, cursor="2021-01-01", calls=5, rows=100)
    again = bstate.next_units("intraday_1h", 1)[0]
    assert again.cursor == "2021-01-01"
    summary = bstate.summary()["intraday_1h"]
    assert (summary.pending, summary.calls, summary.done_calls) == (1, 5, 0)


def test_calls_per_day_and_vendor_readings(bstate, clock):
    day = date(2026, 10, 12)
    bstate.add_calls(day, 40)
    bstate.add_calls(day, 2)
    bstate.record_vendor_usage(day, 500, 100_000, clock.now)
    calls = bstate.calls_on(day)
    assert (calls.calls, calls.vendor_used, calls.vendor_limit) == (42, 500, 100_000)
    assert bstate.calls_on(date(2026, 10, 13)).calls == 0
    assert [c.day for c in bstate.recent_calls(5)] == [day]


def test_done_since_names_the_day_each_unit_finished(bstate):
    bstate.add_units("daily", [UnitSpec("A.US", "US")])
    bstate.mark_done(bstate.next_units("daily", 1)[0], calls=1, rows=1)
    assert bstate.done_since("daily") == {"A.US": date(2026, 10, 12)}


# ---- the in-flight guard (a hard crash while writing) ---------------------------


def test_a_write_marks_units_in_flight_and_counts_an_attempt(bstate):
    bstate.add_units("edgar", [UnitSpec("A.US", "US"), UnitSpec("B.US", "US")])
    units = bstate.next_units("edgar", 2)
    bstate.begin_write(units)
    assert sorted(bstate.in_flight("edgar")) == ["A.US", "B.US"]
    bstate.end_write(units)
    assert bstate.in_flight("edgar") == []
    assert [u.attempts for u in bstate.next_units("edgar", 2)] == [1, 1]


def test_an_outcome_clears_the_marker(bstate):
    bstate.add_units("edgar", [UnitSpec("A.US"), UnitSpec("B.US"), UnitSpec("C.US")])
    a, b, c = bstate.next_units("edgar", 3)
    bstate.begin_write([a, b, c])
    bstate.mark_done(a, calls=1, rows=1)
    bstate.mark_progress(b, cursor="x", calls=1, rows=1)
    bstate.mark_failure(c, error="e", calls=1, max_attempts=5, backoff=timedelta(minutes=1))
    assert bstate.in_flight("edgar") == []


def test_a_crash_once_retries_the_unit_alone_and_twice_fails_it(bstate):
    bstate.add_units("edgar", [UnitSpec("GS.US", "US"), UnitSpec("GT.US", "US")])
    units = bstate.next_units("edgar", 2)
    bstate.begin_write(units)
    # the process dies here: no end_write, no outcome

    recovered = bstate.recover_crashed()
    assert sorted(u.key for u in recovered) == ["GS.US", "GT.US"]
    assert all(u.status == "retry" for u in recovered)
    assert bstate.in_flight("edgar") == []
    again = bstate.next_units("edgar", 2)
    assert [u.crashes for u in again] == [1, 1]  # the runner writes these alone

    gs = next(u for u in again if u.key == "GS.US")
    gt = next(u for u in again if u.key == "GT.US")
    bstate.begin_write([gt])
    bstate.mark_done(gt, calls=1, rows=3)  # GT stores fine on its own
    bstate.begin_write([gs])
    # crashes again
    recovered = bstate.recover_crashed()
    assert [(u.key, u.status) for u in recovered] == [("GS.US", "failed")]
    assert bstate.next_units("edgar", 2) == []
    summary = bstate.summary()["edgar"]
    assert (summary.done, summary.failed) == (1, 1)
    row = bstate._state.sql("SELECT last_error FROM backfill_units WHERE unit_key = 'GS.US'")[0]
    assert row["last_error"] == "the process crashed while writing this unit"

    # retry gives it a fresh start
    assert bstate.retry_failed(["edgar"]) == 1
    fresh = bstate.next_units("edgar", 1)[0]
    assert (fresh.key, fresh.crashes, fresh.attempts) == ("GS.US", 0, 0)


def test_recovery_with_nothing_in_flight_does_nothing(bstate):
    bstate.add_units("edgar", [UnitSpec("A.US")])
    assert bstate.recover_crashed() == []
    assert bstate.next_units("edgar", 1)[0].crashes == 0


# ---- P49: the status and crash recovery read an index, never the whole table ---------


def _plan(state, query: str, params: list[str] | None = None) -> str:
    return " | ".join(str(r[3]) for r in state.sql("EXPLAIN QUERY PLAN " + query, params))


def test_the_summary_reads_a_covering_index(state):
    # 671,107 units on the owner's state made a table scan of 117 MB per
    # status poll; a covering index answers from the index alone
    from stonks.ingest.backfill.state import SUMMARY_SQL

    assert "COVERING INDEX ix_backfill_units_summary" in _plan(state, SUMMARY_SQL)


def test_the_refresh_figures_read_an_index(state):
    from stonks.ingest.backfill.state import FETCHED_SQL

    assert "COVERING INDEX ix_backfill_units_fetched" in _plan(state, FETCHED_SQL)


def _finish(bstate, *specs):
    bstate.add_units("p", specs)
    for unit in bstate.next_units("p", 99):
        bstate.mark_done(unit, calls=1, rows=1)


def test_a_finished_unit_goes_back_in_the_queue_once_it_is_old(bstate, clock):
    week = timedelta(days=7)
    listed = [UnitSpec("A.US", "US"), UnitSpec("GONE.US", "US", refresh=False)]
    _finish(bstate, *listed, UnitSpec("UNLISTED.US", "US"))
    clock.now += week - timedelta(minutes=1)
    assert not bstate.refresh_due("p", week)
    bstate.add_units("p", listed, refresh_after=week)
    assert bstate.next_units("p", 9) == []
    fetched, clock.now = clock.now - week + timedelta(minutes=1), clock.now + timedelta(hours=1)
    assert bstate.refresh_due("p", week)
    assert not bstate.refresh_due("p", None)
    # one new unit, which goes first however low its priority
    bstate.add_units("p", [*listed, UnitSpec("NEW.LSE", "LSE", 9)], refresh_after=week)
    new, old = bstate.next_units("p", 9)
    assert (new.key, new.fetched_at) == ("NEW.LSE", None)
    assert (old.key, old.fetched_at, old.rows, old.attempts) == ("A.US", fetched, 1, 0)
    summary = bstate.summary()["p"]
    assert (summary.refresh_left, summary.remaining, summary.fetched_at) == (1, 2, fetched)


def test_a_refresh_that_failed_for_good_is_due_again_later(bstate, clock):
    week = timedelta(days=7)
    _finish(bstate, UnitSpec("A.US"))
    clock.now += timedelta(days=8)
    bstate.add_units("p", [UnitSpec("A.US")], refresh_after=week)
    [unit] = bstate.next_units("p", 9)
    assert bstate.mark_failure(
        unit, error="down", calls=1, max_attempts=1, backoff=timedelta(0)
    ) == ("failed")
    assert not bstate.refresh_due("p", week)
    clock.now += timedelta(days=8)
    bstate.add_units("p", [UnitSpec("A.US")], refresh_after=week)
    assert [u.key for u in bstate.next_units("p", 9)] == ["A.US"]


def test_a_unit_that_never_worked_is_not_asked_again_by_itself(bstate, clock):
    bstate.add_units("p", [UnitSpec("A.US")])
    [unit] = bstate.next_units("p", 9)
    bstate.mark_failure(unit, error="down", calls=1, max_attempts=1, backoff=timedelta(0))
    clock.now += timedelta(days=99)
    bstate.add_units("p", [UnitSpec("A.US")], refresh_after=timedelta(days=7))
    assert bstate.next_units("p", 9) == []


def test_crash_recovery_reads_only_the_units_in_flight(state):
    from stonks.ingest.backfill.state import IN_FLIGHT_SQL, PHASE_IN_FLIGHT_SQL

    assert "ix_backfill_units_in_flight" in _plan(state, IN_FLIGHT_SQL)
    assert "ix_backfill_units_in_flight" in _plan(state, PHASE_IN_FLIGHT_SQL, ["daily"])
