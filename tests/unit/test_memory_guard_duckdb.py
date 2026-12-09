"""The memory guard leaves DuckDB's cache out (2026-12-09 false trip).

On 2026-12-09 a small backtest stopped within 4 seconds of its start: "the
app's memory reached 19.9 GB, over the 15.6 GB limit for jobs". No job was
running, the in-app backfill was. DuckDB keeps the blocks it reads in its
buffer pool after a query ends, and that cache counts in the app's private
bytes. With no ``[lake] duckdb_memory_limit`` DuckDB may hold 80 percent of
RAM (25 GB on a 31 GB PC), while the guard tripped at half of RAM. So the
lake's normal cache alone passed the guard's limit and every new job was
stopped.

DuckDB is capped by its own ``memory_limit``: it spills or fails a query
and cannot run away. The guard is for what nothing else caps, the Python
heap of a job (the 2026-12-08 incident). So it measures the app's private
bytes minus the memory DuckDB reports it holds."""

from __future__ import annotations

import gc
import threading
from datetime import UTC, datetime, timedelta

import duckdb

from stonks.app import memory_guard
from stonks.app.memory_guard import MemoryGuard, job_memory_bytes
from stonks.memory import process_private_bytes
from stonks.store import duck
from stonks.store.lake import DuckDBLake

GB = 2**30
#: Half of RAM on the 31 GB PC of the incident.
LIMIT = int(15.6 * GB)
T0 = datetime(2026, 12, 9, 11, 3, tzinfo=UTC)


class FakeRunner:
    def __init__(self) -> None:
        self.jobs: dict[str, datetime] = {}
        self.stopped: list[str] = []

    def abort_research(self, reason: str, *, started_after: datetime | None = None) -> list[str]:
        out = [j for j, at in self.jobs.items() if j not in self.stopped]
        out = [j for j in out if started_after is None or self.jobs[j] > started_after]
        self.stopped.extend(out)
        return out


def _guard(runner: FakeRunner, private: dict[str, int], held: dict[str, int | None]):
    clock = {"now": T0}

    def probe() -> int | None:
        return job_memory_bytes(private=lambda: private["bytes"], duckdb=lambda: held["bytes"])

    guard = MemoryGuard(
        runner,  # type: ignore[arg-type]
        limit=lambda: LIMIT,
        probe=probe,
        collect=lambda: None,
        now=lambda: clock["now"],
    )
    return guard, clock


def test_a_full_duckdb_cache_does_not_trip_the_guard():
    """The incident: 19.9 GB private, almost all of it DuckDB's cache."""
    runner = FakeRunner()
    private, held = {"bytes": int(19.9 * GB)}, {"bytes": int(18.5 * GB)}
    guard, clock = _guard(runner, private, held)
    runner.jobs["backtest"] = T0
    for _ in range(10):
        clock["now"] += timedelta(seconds=5)
        private["bytes"] += GB // 2  # loading data fills the cache further
        held["bytes"] += GB // 2
        assert guard.check() == []
    assert runner.stopped == []
    assert not guard.tripped


def test_a_runaway_job_still_trips_the_guard():
    """The 2026-12-08 incident: the Python heap of one job grew the app to 28 GB."""
    runner = FakeRunner()
    private, held = {"bytes": 4 * GB}, {"bytes": 2 * GB}
    guard, clock = _guard(runner, private, held)
    runner.jobs["runaway"] = T0
    stopped: list[str] = []
    while private["bytes"] < 28 * GB and not stopped:
        clock["now"] += timedelta(seconds=5)
        private["bytes"] += GB
        stopped = guard.check()
    assert stopped == ["runaway"]
    # it tripped once the heap outside DuckDB passed the limit, not at 28 GB
    assert private["bytes"] - held["bytes"] > LIMIT
    assert private["bytes"] - held["bytes"] <= LIMIT + GB


def test_without_a_duckdb_reading_the_guard_counts_all_private_memory():
    assert job_memory_bytes(private=lambda: 20 * GB, duckdb=lambda: None) == 20 * GB
    assert job_memory_bytes(private=lambda: None, duckdb=lambda: GB) is None


def test_a_reading_over_private_bytes_never_goes_below_zero():
    assert job_memory_bytes(private=lambda: GB, duckdb=lambda: 2 * GB) == 0


def test_a_failing_duckdb_reading_falls_back_to_private_bytes():
    def broken() -> int:
        raise RuntimeError("boom")

    assert job_memory_bytes(private=lambda: 5 * GB, duckdb=broken) == 5 * GB


def test_the_default_probe_leaves_duckdb_out():
    assert memory_guard.MemoryGuard.__init__.__kwdefaults__["probe"] is job_memory_bytes


def _fill(path) -> None:
    lake = DuckDBLake(path)
    try:
        lake.con.execute(
            "CREATE TABLE fill AS SELECT i AS a, random() AS b, random() AS c "
            "FROM range(3000000) r(i)"
        )
        lake.con.execute("CHECKPOINT")
    finally:
        lake.close()


def test_duckdb_reports_the_cache_a_scan_leaves_behind(tmp_path):
    path = tmp_path / "lake.duckdb"
    _fill(path)
    lake = DuckDBLake(path)
    try:
        before = duck.duckdb_held_bytes()
        lake.con.execute("SELECT sum(a + b + c) FROM fill").fetchall()
        after = duck.duckdb_held_bytes()
        assert after - before > 20 * 2**20  # the scanned blocks stay cached
        assert after <= process_private_bytes()  # type: ignore[operator]
    finally:
        lake.close()
    # a closed lake is no longer read
    assert duck.duckdb_held_bytes() < after


def test_a_real_duckdb_cache_over_the_limit_does_not_trip_the_guard(tmp_path):
    """The steady state on a real buffer pool: private bytes pass the limit
    only because of DuckDB's cache, so the guard must not stop the job."""
    path = tmp_path / "lake.duckdb"
    _fill(path)
    lake = DuckDBLake(path)
    try:
        lake.con.execute("SELECT sum(a + b + c) FROM fill").fetchall()
        held = duck.duckdb_held_bytes()
        outside = job_memory_bytes()
        assert held > 20 * 2**20 and outside is not None
        limit = outside + held // 2  # private bytes are over it, the heap is not
        assert process_private_bytes() > limit  # type: ignore[operator]
        runner = FakeRunner()
        runner.jobs["backtest"] = T0
        guard = MemoryGuard(runner, limit=lambda: limit, collect=lambda: None)  # type: ignore[arg-type]
        assert guard.check() == []
        assert runner.stopped == []
    finally:
        lake.close()


def test_connections_to_one_lake_file_count_once(tmp_path):
    path = tmp_path / "lake.duckdb"
    _fill(path)
    first = DuckDBLake(path)
    try:
        first.con.execute("SELECT sum(a + b + c) FROM fill").fetchall()
        one = duck.duckdb_held_bytes()
        second = DuckDBLake(path)  # the same database in this process
        try:
            assert duck.duckdb_held_bytes() < one + 10 * 2**20
        finally:
            second.close()
        # the first lake is still open and still counted
        assert duck.duckdb_held_bytes() > one - 10 * 2**20
    finally:
        first.close()


def test_the_guard_thread_never_breaks_the_lake(tmp_path):
    """DuckDB 2.0 refuses a call on a busy connection and refuses to close
    a connection while a cursor of it runs. The first cut of this fix read
    through ``con.cursor()`` from the guard thread and failed app queries
    in CI. Reads and closes must never collide."""
    path = tmp_path / "lake.duckdb"
    _fill(path)
    stop = threading.Event()
    errors: list[BaseException] = []

    def guard_thread() -> None:
        while not stop.is_set():
            try:
                duck.duckdb_held_bytes()
            except BaseException as exc:  # pragma: no cover - the failure
                errors.append(exc)

    reader = threading.Thread(target=guard_thread, daemon=True)
    reader.start()
    try:
        for _ in range(40):
            lake = DuckDBLake(path)
            lake.con.execute("SELECT count(*) FROM fill").fetchall()
            cur = lake.con.cursor()
            cur.execute("SELECT max(a) FROM fill").fetchall()
            cur.close()
            lake.close()
    finally:
        stop.set()
        reader.join(timeout=10)
    assert errors == []


def test_a_lake_dropped_without_close_releases_its_file(tmp_path):
    path = tmp_path / "lake.duckdb"
    _fill(path)
    lake = DuckDBLake(path)
    lake.con.execute("SELECT count(*) FROM fill").fetchall()
    del lake
    gc.collect()
    # another configuration of the same file opens only once the database is gone
    reader = DuckDBLake(path, read_only=True)
    reader.close()


def test_a_closed_watch_reads_nothing():
    con = duckdb.connect()
    w = duck.watch(con, key="closed-watch-test")
    assert w is not None
    assert w.held_bytes() == 0 or isinstance(w.held_bytes(), int)
    w.close()
    assert w.held_bytes() is None
    w.close()  # twice is harmless
    con.close()


def test_a_connection_that_cannot_make_a_cursor_is_not_watched():
    con = duckdb.connect()
    con.close()
    assert duck.watch(con, key="refused-watch-test") is None
