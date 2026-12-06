"""Data updates left ``running`` by a process that died are closed as
interrupted, and only a real hang counts as a stuck data update.

The 2026-12-06 dashboard showed 92 stuck data updates and a global
trading halt: every hard kill of ``stonks serve`` (and the out-of-memory
kill) left the update in flight at ``running`` for ever, because the
pipeline closes its row in a ``finally`` a killed process never reaches.
"""

from __future__ import annotations

import socket
from datetime import UTC, datetime, timedelta

from stonks.config import HealthConfig
from stonks.production.halts import list_halts, run_health
from stonks.production.health import check_health
from stonks.store.ingest_runs import (
    INTERRUPTED_STATUS,
    recover_interrupted_ingest_runs,
)
from stonks.store.lake import DuckDBLake

NOW = datetime(2026, 12, 6, 16, 0, tzinfo=UTC)
#: A pid no process has (Windows and POSIX pids are far below this).
DEAD_PID = 2**31 - 7


def _row(lake: DuckDBLake, run_id: int) -> dict:
    df = lake.sql("SELECT * FROM ingest_runs WHERE id = ?", [run_id])
    return df.to_dict("records")[0]


def _orphan(
    lake: DuckDBLake,
    *,
    owner: str | None,
    started: datetime,
    heartbeat: datetime | None = None,
) -> int:
    """A ``running`` row as a killed process leaves it."""
    return int(
        lake.con.execute(
            "INSERT INTO ingest_runs (source, kind, started_at, status, owner, heartbeat_at)"
            " VALUES ('eodhd', 'prices', ?, 'running', ?, ?) RETURNING id",
            [started, owner, heartbeat],
        ).fetchone()[0]
    )


def _health(lake, state, minutes: int = 180) -> dict[str, object]:
    report = check_health(state, lake, [], HealthConfig(stuck_ingest_minutes=minutes), now=NOW)
    return {c.name: c for c in report.checks}


# ---- ownership ---------------------------------------------------------------


def test_a_new_run_records_its_owner_and_a_heartbeat(lake):
    run_id = lake.open_ingest_run("eodhd", "prices")

    row = _row(lake, run_id)
    assert row["owner"].startswith(f"{socket.gethostname()}:")
    assert row["heartbeat_at"] is not None


def test_touch_moves_the_heartbeat(lake):
    run_id = lake.open_ingest_run("eodhd", "prices")
    lake.con.execute(
        "UPDATE ingest_runs SET heartbeat_at = ? WHERE id = ?", [datetime(2020, 1, 1), run_id]
    )

    lake.touch_ingest_run(run_id)

    assert _row(lake, run_id)["heartbeat_at"].year > 2020


# ---- recovery ----------------------------------------------------------------


def test_a_row_of_a_dead_process_is_closed_as_interrupted(lake):
    dead = _orphan(lake, owner=f"{socket.gethostname()}:{DEAD_PID}", started=NOW - timedelta(1))

    assert recover_interrupted_ingest_runs(lake, now=NOW) == [dead]

    row = _row(lake, dead)
    assert row["status"] == INTERRUPTED_STATUS
    assert row["finished_at"] is not None
    assert row["error"].startswith("interrupted:")
    assert recover_interrupted_ingest_runs(lake, now=NOW) == []  # idempotent


def test_a_row_written_before_owners_were_recorded_is_closed(lake):
    legacy = _orphan(lake, owner=None, started=NOW - timedelta(days=40))

    assert recover_interrupted_ingest_runs(lake, now=NOW) == [legacy]


def test_a_live_run_of_this_process_is_never_touched(lake):
    live = lake.open_ingest_run("eodhd", "prices")

    assert recover_interrupted_ingest_runs(lake, now=NOW) == []
    assert _row(lake, live)["status"] == "running"


def test_a_row_of_this_process_that_it_no_longer_runs_is_closed(lake):
    """A row this process opened and lost (closed nowhere) is an orphan too."""
    from stonks.processes import this_owner

    lost = _orphan(lake, owner=this_owner(), started=NOW - timedelta(hours=1))

    assert recover_interrupted_ingest_runs(lake, now=NOW) == [lost]


def test_a_finished_row_is_left_alone(lake):
    run_id = lake.open_ingest_run("eodhd", "prices")
    lake.close_ingest_run(run_id, tickers_ok=1, tickers_failed=0, status="ok")

    assert recover_interrupted_ingest_runs(lake, now=NOW) == []
    assert _row(lake, run_id)["status"] == "ok"


def test_a_young_row_of_another_host_is_kept_an_old_one_closed(lake):
    young = _orphan(lake, owner="elsewhere:1234", started=NOW - timedelta(hours=1))
    old = _orphan(lake, owner="elsewhere:1234", started=NOW - timedelta(days=2))

    assert recover_interrupted_ingest_runs(lake, now=NOW) == [old]
    assert _row(lake, young)["status"] == "running"


def test_recovery_on_a_read_only_lake_does_nothing(tmp_path):
    path = tmp_path / "lake.duckdb"
    with DuckDBLake(path) as lake:
        lake.migrate()
        dead = _orphan(lake, owner=None, started=NOW - timedelta(days=1))
    with DuckDBLake(path, read_only=True) as ro:
        assert recover_interrupted_ingest_runs(ro, now=NOW) == []
    with DuckDBLake(path) as lake:
        assert _row(lake, dead)["status"] == "running"


# ---- the stuck check ---------------------------------------------------------


def test_rows_of_dead_processes_are_not_stuck_updates(lake, state):
    _orphan(lake, owner=f"{socket.gethostname()}:{DEAD_PID}", started=NOW - timedelta(days=3))
    _orphan(lake, owner=None, started=NOW - timedelta(days=30))

    assert _health(lake, state)["stuck_ingest_runs"].ok


def test_a_live_run_with_a_stale_heartbeat_is_stuck(lake, state):
    run_id = lake.open_ingest_run("eodhd", "prices")
    lake.con.execute(
        "UPDATE ingest_runs SET started_at = ?, heartbeat_at = ? WHERE id = ?",
        [NOW - timedelta(hours=5), NOW - timedelta(hours=4), run_id],
    )

    check = _health(lake, state)["stuck_ingest_runs"]

    assert not check.ok
    assert f"#{run_id}" in check.detail


def test_a_long_run_that_keeps_making_progress_is_not_stuck(lake, state):
    run_id = lake.open_ingest_run("eodhd", "prices")
    lake.con.execute(
        "UPDATE ingest_runs SET started_at = ?, heartbeat_at = ? WHERE id = ?",
        [NOW - timedelta(hours=6), NOW - timedelta(minutes=1), run_id],
    )

    assert _health(lake, state)["stuck_ingest_runs"].ok


def test_the_health_run_sweeps_orphans_and_opens_no_halt(lake, state):
    """The 2026-12-06 halt: a health run over rows left by killed
    processes closes them and keeps trading open."""
    dead = [
        _orphan(lake, owner=f"{socket.gethostname()}:{DEAD_PID}", started=NOW - timedelta(days=d))
        for d in (1, 2, 3)
    ]

    report = run_health(state, lake, [], HealthConfig(), now=NOW)

    assert {c.name: c.ok for c in report.checks}["stuck_ingest_runs"] is True
    assert {_row(lake, i)["status"] for i in dead} == {INTERRUPTED_STATUS}
    assert list_halts(state, on=NOW.date()) == []
