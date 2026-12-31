"""Do the reads people wait for stay quick as the state file ages?

    uv run python -m tools.benchmark aged
    uv run python -m tools.benchmark reads --aged

A new state answers every query in milliseconds, so a read that looks
through a table that only grows shows up after a year of use. This writes a
year of use into a fresh state with a few ``INSERT ... SELECT`` (seconds),
times the reads behind Today, the schedule and the audit log on it beside
the same reads on an empty state, and times the longest write of the daily
clean-up of old notifications, which everybody else waits for. A read over
:data:`READ_BUDGET` seconds or a write over :data:`WRITE_BUDGET` prints a
warning and never fails the run.

``tests/unit/test_growing_state_reads.py`` asks SQLite for the query plans
of the same reads (:data:`HOT_READS`) on every pull request.
"""

from __future__ import annotations

import statistics
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

#: Seconds a read of an aged state may take.
READ_BUDGET = 0.1
#: Seconds one write of the clean-up may keep the others waiting.
WRITE_BUDGET = 0.5

#: A year of use: what a default install writes.
TICK_RUNS = 750
SUMMARY_BYTES = 338_000
JOB_RUNS = 130_000
NOTIFICATIONS = 50_000
AUDIT_ROWS = 100_000


def _iso(when: datetime) -> str:
    return when.astimezone(UTC).isoformat(timespec="microseconds")


def seed_aged_state(
    state: Any,
    now: datetime,
    *,
    tick_runs: int = TICK_RUNS,
    summary_bytes: int = SUMMARY_BYTES,
    job_runs: int = JOB_RUNS,
    notifications: int = NOTIFICATIONS,
    audit_rows: int = AUDIT_ROWS,
) -> None:
    """Rows of the past year in the tables that grow every day, spread
    evenly over it. One notification in twenty is past its 180 days."""

    def rows(count: int) -> str:
        return f"WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < {count})"

    def when(count: int, days: float = 365.0, *, end: datetime = now) -> str:
        step = days * 86_400 / max(1, count)
        begin = (end - timedelta(days=days)).timestamp()
        return f"strftime('%Y-%m-%dT%H:%M:%S+00:00', {begin} + i * {step}, 'unixepoch')"

    owner = "aged_reader"
    old = notifications // 20
    sent = (
        f"CASE WHEN i <= {old} THEN '{_iso(now - timedelta(days=200))}'"
        f" ELSE {when(notifications, 170.0)} END"
    )
    with state.transaction():
        state.execute(
            "INSERT INTO users (id, email, display_name, role, status, password_hash, created_at)"
            " VALUES (?, 'aged@bench.test', 'Aged', 'trader', 'active', 'x', ?)",
            [owner, _iso(now)],
        )
        state.execute(
            "INSERT INTO tick_runs (id, started_at, finished_at, status, summary_json)"
            f" {rows(tick_runs)} SELECT 'aged_' || i, {when(tick_runs)}, {when(tick_runs)}, 'ok',"
            f" '{{\"pad\": \"' || hex(zeroblob({summary_bytes // 2})) || '\"}}' FROM n"
        )
        state.execute(
            "INSERT INTO scheduled_runs (id, job_name, action, run_key, scheduled_for, status,"
            f" instance_id, started_at, finished_at, detail_json) {rows(job_runs)}"
            " SELECT 'aged_' || i, 'job_' || (i % 40), 'health', 'k' || i,"
            f" {when(job_runs)}, CASE WHEN i % 10 THEN 'skipped' ELSE 'succeeded' END, 'aged',"
            f' {when(job_runs)}, {when(job_runs)}, \'{{"reason": "nothing to do"}}\' FROM n'
        )
        first = int(state.sql("SELECT COALESCE(MAX(id), 0) AS n FROM alerts")[0]["n"])
        state.execute(
            "INSERT INTO alerts (id, level, title, message, created_at, user_id, category)"
            f" {rows(notifications)} SELECT {first} + i, 'info', 't', 'm', {sent}, '{owner}',"
            " 'system' FROM n"
        )
        base = int(state.sql("SELECT COALESCE(MAX(id), 0) AS n FROM notification_outbox")[0]["n"])
        state.execute(
            "INSERT INTO notification_outbox (id, user_id, category, level, urgency, title, body,"
            f" alert_id, created_at) {rows(notifications)} SELECT {base} + i, '{owner}', 'system',"
            f" 'info', 'normal', 't', 'b', {first} + i, {sent} FROM n"
        )
        state.execute(
            "INSERT INTO notification_deliveries (notification_id, user_id, channel, status,"
            f" next_attempt_at, created_at, updated_at) {rows(notifications)}"
            f" SELECT {base} + i, '{owner}', 'email', 'sent', {sent}, {sent}, {sent} FROM n"
        )
        state.execute(
            "INSERT INTO audit_log (created_at, actor, action, target_kind, target_id)"
            f" {rows(audit_rows)} SELECT {when(audit_rows)}, 'service:aged',"
            " 'aged.' || (i % 60), 'thing', 'x' || (i % 5000) FROM n"
        )


# ---- the reads --------------------------------------------------------------------------


def _runs_page(ctx: Any, state: Any, status: Any = None) -> Any:
    from stonks.accounts.scope import Scope
    from stonks.app.ticks import TickService

    runner: Any = SimpleNamespace(register=lambda *a, **kw: None)
    orders: Any = None
    service = TickService(ctx, orders=orders, runner=runner)
    return service.list(Scope.service("system"), status=status, limit=10, offset=0)


def _outside_runs(ctx: Any, state: Any) -> Any:
    from stonks.app.schedule import outside_trading_runs

    return outside_trading_runs(state, job_name="tick", limit=1)


def _held_orders(ctx: Any, state: Any) -> Any:
    from stonks.app.data_holds import _dropped_buys

    return _dropped_buys(state, set())


def _figures(ctx: Any, state: Any) -> Any:
    from stonks.app.strategy_figures import FigureReader

    reader: Any = SimpleNamespace(_runs=None, _read_halt=lambda: None, _state=state)
    return FigureReader._read_runs(reader)


def _job_summaries(ctx: Any, state: Any) -> Any:
    from stonks.scheduling.runs import RunStore

    return RunStore(ctx.settings.state.path).job_summaries()


def _last_failed_backup(ctx: Any, state: Any) -> Any:
    from stonks.ops.backup_health import _last_failure

    return _last_failure(state)


def _who_ended(ctx: Any, state: Any) -> Any:
    from stonks.accounts.default_book import _system_ended

    return _system_ended(state, "sub_1")


#: Reads of the trading runs, each carrying its whole summary.
RUN_READS: Mapping[str, Callable[[Any, Any], Any]] = {
    "the trading runs page": _runs_page,
    "the trading runs of one status": lambda ctx, state: _runs_page(ctx, state, "ok"),
    "the schedule on Today": _outside_runs,
    "the held orders on Today": _held_orders,
    "why a strategy's figures are old": _figures,
}
#: Every read the benchmark times, by what a person sees.
HOT_READS: Mapping[str, Callable[[Any, Any], Any]] = {
    **RUN_READS,
    "the jobs on the schedule page": _job_summaries,
    "the last failed backup": _last_failed_backup,
    "who ended a subscription": _who_ended,
}


def time_reads(ctx: Any, samples: int) -> dict[str, float]:
    """Median seconds of each read."""
    out = {}
    for name, read in HOT_READS.items():
        times = []
        for _ in range(samples + 1):  # the first pays for imports
            with ctx.state() as state:
                begun = time.perf_counter()
                read(ctx, state)
                times.append(time.perf_counter() - begun)
        out[name] = round(statistics.median(times[1:]), 5)
    return out


@contextmanager
def _writes(state: Any) -> Iterator[list[float]]:
    """The seconds each transaction of ``state`` holds the file."""
    held: list[float] = []
    real = state.transaction

    @contextmanager
    def timed() -> Iterator[Any]:
        begun = time.perf_counter()
        with real() as inner:
            yield inner
        held.append(time.perf_counter() - begun)

    state.transaction = timed
    try:
        yield held
    finally:
        del state.transaction


def time_clean_up(ctx: Any, now: datetime) -> dict[str, Any]:
    from stonks.notify.retention import prune_notifications
    from stonks.notify.settings import OutboxSettings

    with ctx.state() as state, _writes(state) as held:
        begun = time.perf_counter()
        gone = prune_notifications(state, OutboxSettings(), now=now)
        seconds = time.perf_counter() - begun
    return {
        "removed": gone["outbox"],
        "seconds": round(seconds, 3),
        "writes": len(held),
        "longest_write_seconds": round(max(held, default=0.0), 4),
    }


def bench_aged(*, samples: int = 5, keep: Path | None = None, **sizes: int) -> dict[str, Any]:
    """The hot reads on a new state and on one a year old, and the clean-up."""
    from stonks.app.context import AppContext
    from tools.benchmark import settings_for, workdir

    now = datetime.now(UTC)
    with workdir(keep) as root:
        ctx = AppContext(settings_for(root, []))
        try:
            with ctx.state() as state:
                state.migrate()
            new = time_reads(ctx, samples)
            begun = time.perf_counter()
            with ctx.state() as state:
                seed_aged_state(state, now, **sizes)
            seeded = time.perf_counter() - begun
            aged = time_reads(ctx, samples)
            clean_up = time_clean_up(ctx, now)
        finally:
            ctx.close()
        size = (root / "state.sqlite").stat().st_size
    over = [
        f"{name} took {seconds} s on an aged state, over {READ_BUDGET} s"
        for name, seconds in aged.items()
        if seconds > READ_BUDGET
    ]
    if clean_up["longest_write_seconds"] > WRITE_BUDGET:
        over.append(
            f"one write of the clean-up took {clean_up['longest_write_seconds']} s,"
            f" over {WRITE_BUDGET} s"
        )
    return {
        "state_mb": round(size / 1024 / 1024, 1),
        "seed_seconds": round(seeded, 1),
        "new_seconds": new,
        "aged_seconds": aged,
        "clean_up": clean_up,
        "over_budget": over,
    }
