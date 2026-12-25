"""The weekly speed check on a full-size copy of the lake (performance plan,
owner decision of 2026-12-21; REQ-OPS-PERF-13).

The benchmarks in ``tools/benchmark.py`` run on small, seeded lakes. This
check times the reads Stonks does most on the real data, so a slowdown
that only shows at full size is seen within a week. It never opens the
live lake: it reads a read-only snapshot made through the lab worker's
snapshot path (``stonks.lab.offload.snapshot``), the same copy a lab worker
reads. With the Parquet bar store that copy is the small tables plus hard
links to the bar files.

What it times, on a fixed sample of daily series (the same tickers every
week while the lake holds them):

- ``open_seconds``: opening the snapshot read only;
- ``history_p50_seconds``, ``history_p95_seconds``, ``history_max_seconds``:
  one ticker's whole daily history through the bar store, as a chart or a
  backtest reads it;
- ``window_seconds``: the last year of every sampled ticker in one read
  (``prices_window``), as the tick and the screener read a universe.

Each run appends one JSON line to ``speed_checks.jsonl`` next to the lake,
and the scheduler keeps the same figures in the run's detail. The
``speed_check`` job ships off; an admin turns it on under Schedule.
"""

from __future__ import annotations

import json
import statistics
import time
from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from stonks.core.clock import SYSTEM_CLOCK
from stonks.core.interval import Interval
from stonks.lab.offload.snapshot import LakeSnapshots, SnapshotInfo
from stonks.logging import get_logger
from stonks.store.lake import DuckDBLake

_log = get_logger("stonks.ops.speed_check")

RESULTS_FILE = "speed_checks.jsonl"
#: The snapshot holder name, so a lab prune never deletes it mid-check.
HOLDER = "speed-check"
DEFAULT_TICKERS = 50
#: The check reuses a snapshot this young (a day) instead of making one.
DEFAULT_MAX_AGE_MINUTES = 24 * 60.0
#: Without the app to make one, a snapshot older than this is not used.
STALE_AFTER = timedelta(days=8)

LakeOpener = Callable[[], AbstractContextManager[DuckDBLake]]


@dataclass
class SpeedCheckResult:
    measured_at: str
    snapshot: str
    snapshot_created_at: str
    backend: str
    tickers: int
    rows_read: int
    open_seconds: float
    history_p50_seconds: float | None
    history_p95_seconds: float | None
    history_max_seconds: float | None
    window_seconds: float | None
    sample: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


class NoSnapshotError(RuntimeError):
    """No snapshot young enough to check, and no app to make one."""


def results_path(lake_path: str | Path) -> Path:
    return Path(lake_path).parent / RESULTS_FILE


def snapshots_for(settings: Any) -> LakeSnapshots:
    """The lab worker's snapshot folder of this install."""
    offload = settings.lab.offload
    return LakeSnapshots(offload.snapshot_root(settings.lake.path), keep=offload.keep_snapshots)


def take_snapshot(
    snapshots: LakeSnapshots,
    *,
    open_lake: LakeOpener | None,
    max_age_minutes: float,
    now: datetime,
) -> SnapshotInfo:
    """A read-only copy of the lake to time. Inside the app (``open_lake``
    given) the current snapshot is made fresh through the app's own lake
    connection. Elsewhere only an existing snapshot is used: this check
    never opens the live lake itself."""
    if open_lake is not None:
        return snapshots.ensure_fresh(open_lake, max_age_minutes)
    info = snapshots.current()
    if info is None or now - info.created_at > STALE_AFTER:
        raise NoSnapshotError("no lake snapshot from the last week to check")
    return info


def sample_tickers(lake: DuckDBLake, count: int) -> list[str]:
    """``count`` daily series spread over the lake, the same ones every run
    while the lake holds them (ordered by a hash of the ticker)."""
    if count <= 0:
        return []
    sql_index = (
        "SELECT ticker FROM bar_series WHERE interval = '1d' ORDER BY hash(ticker), ticker LIMIT ?"
    )
    try:
        rows = lake.con.execute(sql_index, [count]).fetchall()
    except Exception:  # an older lake without the index
        rows = []
    if not rows and lake.bar_backend == "duckdb":
        rows = lake.con.execute(
            "SELECT DISTINCT ticker FROM bars WHERE interval = '1d' "
            "ORDER BY hash(ticker), ticker LIMIT ?",
            [count],
        ).fetchall()
    elif not rows:
        # Parquet without its index: the bars view would list every file
        rows = lake.con.execute(
            "SELECT id FROM instruments ORDER BY hash(id), id LIMIT ?", [count]
        ).fetchall()
    return [str(r[0]) for r in rows]


def _quantile(values: Sequence[float], q: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, max(0, round(q * (len(ordered) - 1))))]


def measure(
    path: Path, *, tickers: int = DEFAULT_TICKERS, today: date | None = None
) -> dict[str, Any]:
    """Time the reads on the read-only lake at ``path``."""
    end = today or SYSTEM_CLOCK.now().date()
    started = time.perf_counter()
    lake = DuckDBLake(path, read_only=True)
    open_seconds = time.perf_counter() - started
    try:
        sample = sample_tickers(lake, tickers)
        history: list[float] = []
        rows = 0
        for ticker in sample:
            started = time.perf_counter()
            frame = lake.get_bars(ticker, Interval.DAY_1, date(1900, 1, 1), end)
            history.append(time.perf_counter() - started)
            rows += len(frame)
        window = None
        if sample:
            start = end - timedelta(days=366)
            started = time.perf_counter()
            relation = lake.prices_window(sample, start, end)
            row = lake.con.execute(
                f"SELECT count(*) FROM {relation} WHERE date BETWEEN ? AND ?", [start, end]
            ).fetchone()
            window = time.perf_counter() - started
            rows += int(row[0]) if row else 0
        backend = lake.bar_backend
    finally:
        lake.close()
    return {
        "backend": backend,
        "tickers": len(sample),
        "rows_read": rows,
        "open_seconds": round(open_seconds, 4),
        "history_p50_seconds": round(statistics.median(history), 4) if history else None,
        "history_p95_seconds": round(_quantile(history, 0.95), 4) if history else None,
        "history_max_seconds": round(max(history), 4) if history else None,
        "window_seconds": round(window, 4) if window is not None else None,
        "sample": sample,
    }


def record(result: SpeedCheckResult, lake_path: str | Path) -> Path:
    """Append ``result`` to the results file next to the lake."""
    out = results_path(lake_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(result.as_dict(), sort_keys=True) + "\n")
    return out


def history(lake_path: str | Path, *, last: int = 12) -> list[dict[str, Any]]:
    """The newest ``last`` recorded checks, oldest first."""
    path = results_path(lake_path)
    if not path.exists():
        return []
    lines = [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    out = []
    for line in lines[-last:]:
        try:
            out.append(json.loads(line))
        except ValueError:  # a torn line from a crash
            continue
    return out


def run_speed_check(
    settings: Any,
    *,
    open_lake: LakeOpener | None = None,
    tickers: int = DEFAULT_TICKERS,
    max_age_minutes: float = DEFAULT_MAX_AGE_MINUTES,
    now: datetime | None = None,
) -> SpeedCheckResult:
    """Take or find the snapshot, hold it while the reads are timed, and
    record the result. Raises :class:`NoSnapshotError` when there is none."""
    when = now or SYSTEM_CLOCK.now()
    snapshots = snapshots_for(settings)
    info = take_snapshot(snapshots, open_lake=open_lake, max_age_minutes=max_age_minutes, now=when)
    with snapshots.hold(info, HOLDER):
        figures = measure(info.path, tickers=tickers, today=when.date())
    result = SpeedCheckResult(
        measured_at=when.isoformat(timespec="seconds"),
        snapshot=info.directory.name,
        snapshot_created_at=info.created_at.isoformat(timespec="seconds"),
        **figures,
    )
    record(result, settings.lake.path)
    _log.info(
        "speed_check.measured",
        snapshot=result.snapshot,
        tickers=result.tickers,
        history_p95_seconds=result.history_p95_seconds,
        window_seconds=result.window_seconds,
    )
    return result
