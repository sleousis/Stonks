"""The scheduler's run records stay quick to read and small as they age.

A default install writes about 2,500 rows a day, most of them "nothing to
do". The readers behind Today, the health report, the metrics and the tick
must not read them all, and the daily retention job drops the old ones."""

from __future__ import annotations

import random
import re
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from stonks.config import HealthConfig
from stonks.ops.upgrade_hold import clean_trading_day
from stonks.production.ops_checks import missed_fires_check
from stonks.production.price_loss import _asked_at
from stonks.production.prices_job import prices_job_note
from stonks.retention import RetentionContext, RetentionSettings, retention_rules
from stonks.scheduling.calendar import get_calendar
from stonks.scheduling.runs import RunStore
from stonks.store.state import SqliteState

NOW = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)
INSERT = (
    "INSERT INTO scheduled_runs (id, job_name, action, run_key, scheduled_for, as_of, status,"
    " catch_up, instance_id, started_at, finished_at, detail_json)"
    " VALUES (?, ?, ?, ?, ?, ?, ?, 0, 'i', ?, ?, ?)"
)


def _iso(when: datetime) -> str:
    return when.isoformat(timespec="microseconds")


@pytest.fixture
def db(tmp_path) -> Path:
    path = tmp_path / "state.sqlite"
    with SqliteState(path) as state:
        state.migrate()
    return path


class _Runs:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.rows: list[tuple[Any, ...]] = []

    def add(
        self,
        job: str,
        *,
        days: float = 0.0,
        at: datetime | None = None,
        action: str | None = None,
        status: str = "succeeded",
        key: str | None = None,
        interval: bool = False,
        attempts: int = 1,
        started: datetime | None = None,
    ) -> str:
        when = at or NOW - timedelta(days=days)
        run_id = f"r{len(self.rows)}"
        run_key = key or (when.isoformat() if interval else when.date().isoformat())
        started = started or when + timedelta(seconds=1)
        self.rows.append(
            (
                run_id,
                job,
                action or job,
                run_key,
                _iso(when),
                when.date().isoformat(),
                status,
                _iso(started),
                None if status == "running" else _iso(started + timedelta(seconds=2)),
                f'{{"attempts": {attempts}}}',
            )
        )
        return run_id

    def save(self) -> None:
        with SqliteState(self.path) as state:
            state.con.executemany(INSERT, self.rows)

    def left(self) -> set[str]:
        with SqliteState(self.path) as state:
            return {r["id"] for r in state.sql("SELECT id FROM scheduled_runs")}


@pytest.fixture
def runs(db) -> _Runs:
    return _Runs(db)


def _prune(db: Path, *, dry_run: bool = False, **settings: int) -> dict[str, int]:
    rule = next(r for r in retention_rules() if r.id == "scheduled_runs")
    with SqliteState(db) as state:
        ctx = RetentionContext(
            settings=RetentionSettings(**settings), now=NOW, state=state, dry_run=dry_run
        )
        return rule.apply(ctx)


# ---- the readers ----------------------------------------------------------------------


def _plans(db: Path, monkeypatch, read) -> list[str]:
    """The query plan of every statement on ``scheduled_runs`` that ``read``
    runs, one string per statement."""
    asked: list[tuple[str, list[Any]]] = []
    real = SqliteState.sql

    def recording(self, query, params=None):
        if "scheduled_runs" in query:
            asked.append((query, list(params or [])))
        return real(self, query, params)

    monkeypatch.setattr(SqliteState, "sql", recording)
    with SqliteState(db) as state:
        read(state)
    monkeypatch.setattr(SqliteState, "sql", real)
    assert asked, "the reader did not touch scheduled_runs"
    with SqliteState(db) as state:
        return [
            "\n".join(r["detail"] for r in state.sql(f"EXPLAIN QUERY PLAN {q}", p))
            for q, p in asked
        ]


READERS = {
    "the missed runs of the health report": lambda db, s: missed_fires_check(
        s, HealthConfig(), NOW
    ),
    "the prices note of the tick": lambda db, s: prices_job_note(s, date(2026, 12, 24)),
    "the prices job behind the price check": lambda db, s: _asked_at(s, NOW),
    "the upgrade hold": lambda db, s: clean_trading_day(
        s, get_calendar("XNYS"), since=NOW - timedelta(days=3), now=NOW
    ),
    "the job metrics": lambda db, s: RunStore(db).job_summaries(),
}


@pytest.mark.parametrize("name", READERS)
def test_no_reader_goes_through_every_run_ever_made(db, runs, monkeypatch, name):
    for day in range(5):
        runs.add("ingest_prices", days=day)
        runs.add("health", days=day)
    runs.save()
    for plan in _plans(db, monkeypatch, lambda s: READERS[name](db, s)):
        # the index of the runs that were tried again holds only those
        scans = [
            line
            for line in plan.splitlines()
            if re.match(r"SCAN (scheduled_runs|r)\b(?!.*idx_scheduled_runs_tries)", line)
        ]
        assert scans == [], plan


def test_the_newest_runs_are_read_in_order_not_sorted(db, runs, monkeypatch):
    runs.add("health")
    runs.save()
    [plan] = _plans(db, monkeypatch, lambda s: RunStore(db).recent(limit=50))
    assert "TEMP B-TREE" not in plan, plan


def test_a_run_caught_up_late_is_the_last_one(db, runs):
    """Started by hand while the scheduler was off, then the missed run was
    made up for: the job's last word is the later start."""
    runs.add("report", at=NOW - timedelta(hours=1), key="manual:x")
    runs.add("report", at=NOW - timedelta(hours=3), started=NOW, status="failed")
    runs.save()
    seen = RunStore(db).job_summaries()["report"]
    assert (seen["last_status"], seen["last_started"]) == ("failed", NOW)


def test_the_summaries_match_a_plain_count_of_every_row(db, runs):
    rng = random.Random(7)
    for minute in range(400):
        runs.add(
            rng.choice(["a", "b", "c"]),
            at=NOW - timedelta(minutes=400 - minute),
            status=rng.choice(["succeeded", "skipped", "failed"]),
            interval=True,
            attempts=rng.choice([1, 1, 2]),
        )
    runs.add("only_skips", days=1, status="skipped")
    runs.add("a", at=NOW, status="running", interval=True)
    runs.save()
    got = RunStore(db).job_summaries()
    assert set(got) == {"a", "b", "c", "only_skips"}
    for job, seen in got.items():
        rows = [r for r in runs.rows if r[1] == job]
        good = [r for r in rows if r[6] == "succeeded"]
        assert seen["last_started"] == max(datetime.fromisoformat(r[7]) for r in rows)
        assert seen["last_status"] == rows[-1][6]
        assert seen["running"] == sum(r[6] == "running" for r in rows)
        assert seen["recovered"] == sum('"attempts": 2' in r[9] for r in good)
        assert seen["last_success"] == (
            max(datetime.fromisoformat(r[8]) for r in good) if good else None
        )


# ---- what the retention job removes ----------------------------------------------------


def test_old_runs_go_and_recent_ones_stay(db, runs):
    old = [runs.add("report", days=d) for d in (121, 200, 400)]
    young = [runs.add("report", days=d) for d in (1, 60, 119)]
    runs.save()
    assert _prune(db) == {"pruned": len(old)}
    assert runs.left() == set(young)
    assert _prune(db) == {"pruned": 0}


def test_each_job_keeps_its_newest_run_and_its_newest_success(db, runs):
    """A job that runs twice a year still says when it last worked, and a
    scheduler that was off for months still knows where it stopped."""
    runs.add("restore_drill", days=900)
    success = runs.add("restore_drill", days=500)
    runs.add("restore_drill", days=300, status="failed")
    triggered = runs.add("restore_drill", days=200, status="failed")
    by_hand = runs.add("restore_drill", days=150, status="failed", key="manual:x")
    runs.save()
    before = RunStore(db).last_scheduled_for("restore_drill")
    _prune(db)
    assert runs.left() == {success, triggered, by_hand}
    assert RunStore(db).last_scheduled_for("restore_drill") == before
    assert RunStore(db).job_summaries()["restore_drill"]["last_success"] is not None


@pytest.mark.parametrize(
    "action",
    [
        "tick",
        "live_submit",
        "live_stops",
        "algo_slices",
        "options_live",
        "halt_cancels",
        "plans",
        "engine_start",
        "engine_stop",
    ],
)
def test_runs_that_could_send_or_cancel_orders_are_never_removed(db, runs, action):
    """They belong to the trading history, a day that was skipped too. Only
    the fires of an all-day job that had nothing to do go, and not even
    those of the trading run, which a service level counts."""
    ended = ((3000, "succeeded"), (900, "failed"), (800, "skipped"))
    kept = [runs.add(action, days=d, status=s) for d, s in ended]
    kept += [runs.add(action, days=500, interval=True), runs.add(action, days=1)]
    idle = runs.add(action, days=700, status="skipped", interval=True)
    runs.save()
    _prune(db)
    assert runs.left() == set(kept) | ({idle} if action == "tick" else set())


def test_a_run_still_marked_running_is_never_removed(db, runs):
    stuck = runs.add("backup", days=400, status="running")
    newer = runs.add("backup", days=1)
    runs.save()
    _prune(db)
    assert runs.left() == {stuck, newer}


def test_the_count_of_runs_that_passed_on_a_retry_never_goes_down(db, runs):
    """It is a counter in the metrics, and a counter that drops reads as a
    restart."""
    retried = runs.add("ingest_metadata", days=300, attempts=2)
    runs.add("ingest_metadata", days=299)
    last = runs.add("ingest_metadata", days=1)
    runs.save()
    _prune(db)
    assert runs.left() == {retried, last}
    assert RunStore(db).job_summaries()["ingest_metadata"]["recovered"] == 1


def test_idle_runs_of_jobs_that_fire_all_day_go_after_a_week(db, runs):
    runs.add("halt_cancels", days=8, status="skipped", interval=True)
    kept = [
        runs.add("halt_cancels", days=6, status="skipped", interval=True),
        runs.add("halt_cancels", days=1, status="skipped", interval=True),
        # one run a day: "nothing to do" is part of what the service levels
        # count for the whole quarter
        runs.add("ingest_prices", days=60, status="skipped"),
        runs.add("ingest_prices", days=1),
        # it did something
        runs.add("platform_alerts", days=60, interval=True),
        runs.add("platform_alerts", days=1, interval=True),
    ]
    runs.save()
    assert _prune(db) == {"pruned": 1}
    assert runs.left() == set(kept)


def test_a_dry_run_only_counts(db, runs):
    runs.add("report", days=300)
    runs.add("report", days=1)
    runs.save()
    assert _prune(db, dry_run=True) == {"pruned": 1}
    assert len(runs.left()) == 2


def test_a_long_first_run_removes_every_old_row(db, runs):
    for minute in range(1700):
        runs.add("platform_alerts", at=NOW - timedelta(days=200, minutes=5 * minute), interval=True)
    runs.add("platform_alerts", days=1, interval=True)
    runs.save()
    assert _prune(db) == {"pruned": 1700}
    assert len(runs.left()) == 1


def test_the_settings_keep_what_the_service_levels_read():
    """The board measures a whole quarter, and the health report the last day."""
    with pytest.raises(ValueError):
        RetentionSettings(scheduled_run_days=99)
    with pytest.raises(ValueError):
        RetentionSettings(skipped_run_days=1)
