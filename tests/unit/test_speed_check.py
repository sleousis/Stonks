"""The weekly speed check on a read-only lake snapshot (REQ-OPS-PERF-13,
performance plan, owner decision of 2026-12-21)."""

from __future__ import annotations

import json
from contextlib import contextmanager
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import numpy as np
import pandas as pd
import pytest

from stonks.lab.offload.settings import LabOffloadSettings
from stonks.lab.offload.snapshot import LakeSnapshots
from stonks.ops import speed_check
from stonks.ops.speed_check import NoSnapshotError, history, run_speed_check
from stonks.scheduling.config import SchedulerConfig
from stonks.store.lake import DuckDBLake

NOW = datetime(2026, 12, 20, 7, 0, tzinfo=UTC)
NAMES = [f"S{i:02d}.US" for i in range(6)]


def _seed(path: Path, *, parquet: bool) -> None:
    days = pd.bdate_range(end=date(2026, 12, 18), periods=600)
    rng = np.random.default_rng(3)
    frames = []
    for name in NAMES:
        close = 20.0 * np.exp(np.cumsum(rng.normal(0, 0.01, len(days))))
        frames.append(
            pd.DataFrame(
                {
                    "ticker": name,
                    "date": [d.date() for d in days],
                    "open": close,
                    "high": close,
                    "low": close,
                    "close": close,
                    "adj_close": close,
                    "volume": 100,
                }
            )
        )
    with DuckDBLake(path) as lake:
        lake.migrate()
        lake.upsert_prices(pd.concat(frames, ignore_index=True))
        lake.con.executemany(
            "INSERT INTO instruments (id, asset_class) VALUES (?, 'equity')", [[n] for n in NAMES]
        )
        if parquet:
            lake.migrate_bars_to_parquet()


def _settings(tmp_path: Path) -> Any:
    return SimpleNamespace(
        lake=SimpleNamespace(path=tmp_path / "data" / "lake.duckdb"),
        lab=SimpleNamespace(offload=LabOffloadSettings()),
    )


def _opener(path: Path):
    opened: list[Path] = []

    @contextmanager
    def open_lake():
        opened.append(path)
        with DuckDBLake(path) as lake:
            yield lake

    return open_lake, opened


@pytest.mark.parametrize("parquet", [True, False])
def test_the_check_times_reads_on_a_fresh_snapshot_and_records_them(tmp_path, monkeypatch, parquet):
    settings = _settings(tmp_path)
    live = settings.lake.path
    _seed(live, parquet=parquet)
    read: list[tuple[Path, bool]] = []
    real = speed_check.DuckDBLake

    def spy(path: Path, **kwargs: Any) -> DuckDBLake:
        read.append((Path(path), kwargs.get("read_only", False)))
        return real(path, **kwargs)

    monkeypatch.setattr(speed_check, "DuckDBLake", spy)
    open_lake, opened = _opener(live)

    result = run_speed_check(settings, open_lake=open_lake, tickers=4, now=NOW)

    assert opened == [live]  # only the app's own lake, to make the snapshot
    # the check itself reads the copy, read only, never the live file
    assert read and all(p != live and ro for p, ro in read)
    assert result.backend == ("parquet" if parquet else "duckdb")
    assert result.tickers == 4 and set(result.sample) <= set(NAMES)
    assert result.rows_read > 4 * 600  # four whole histories and a year of each
    assert result.history_p50_seconds is not None and result.window_seconds is not None
    lines = (live.parent / "speed_checks.jsonl").read_text(encoding="utf-8").splitlines()
    assert json.loads(lines[-1])["snapshot"] == result.snapshot
    assert history(live)[-1]["tickers"] == 4


def test_the_same_tickers_are_sampled_every_week(tmp_path):
    settings = _settings(tmp_path)
    _seed(settings.lake.path, parquet=True)
    open_lake, _ = _opener(settings.lake.path)
    first = run_speed_check(settings, open_lake=open_lake, tickers=3, now=NOW)
    second = run_speed_check(settings, open_lake=open_lake, tickers=3, now=NOW + timedelta(days=7))
    assert first.sample == second.sample
    assert len(history(settings.lake.path)) == 2


def test_without_the_app_only_a_recent_snapshot_is_read(tmp_path):
    settings = _settings(tmp_path)
    _seed(settings.lake.path, parquet=True)
    with pytest.raises(NoSnapshotError):
        run_speed_check(settings, now=NOW)  # nothing to read, and the lake is not opened

    old = NOW - timedelta(days=9)
    snapshots = LakeSnapshots(
        settings.lab.offload.snapshot_root(settings.lake.path), clock=lambda: old
    )
    with DuckDBLake(settings.lake.path) as lake:
        snapshots.publish(lake)
    with pytest.raises(NoSnapshotError):
        run_speed_check(settings, now=NOW)

    result = run_speed_check(settings, now=old + timedelta(days=2))
    assert result.tickers == len(NAMES[:50])


def test_the_snapshot_is_held_while_it_is_read(tmp_path, monkeypatch):
    settings = _settings(tmp_path)
    _seed(settings.lake.path, parquet=False)
    open_lake, _ = _opener(settings.lake.path)
    seen: list[bool] = []
    real = speed_check.measure

    def measure(path: Path, **kwargs: Any) -> dict[str, Any]:
        seen.append((path.parent / "holds" / speed_check.HOLDER).exists())
        return real(path, **kwargs)

    monkeypatch.setattr(speed_check, "measure", measure)
    run_speed_check(settings, open_lake=open_lake, tickers=2, now=NOW)
    assert seen == [True]


def test_the_job_ships_off_and_runs_weekly():
    job = next(j for j in SchedulerConfig().jobs if j.name == "speed_check")
    assert job.action == "speed_check" and not job.enabled
    assert job.trigger.type == "daily"
    assert job.trigger.weekdays == [6] and job.trigger.at == time(7, 0)


def test_the_job_skips_when_there_is_nothing_to_read(tmp_path):
    from stonks.scheduling.local import speed_check_action

    ctx = SimpleNamespace(settings=_settings(tmp_path), now=NOW, params={})
    outcome = speed_check_action(cast(Any, ctx))
    assert outcome.status == "skipped" and outcome.detail["reason"] == "no_snapshot"


def test_the_job_records_its_figures_in_the_run(tmp_path):
    from stonks.scheduling.local import speed_check_outcome

    settings = _settings(tmp_path)
    _seed(settings.lake.path, parquet=True)
    open_lake, _ = _opener(settings.lake.path)
    ctx = SimpleNamespace(settings=settings, now=NOW, params={"tickers": 2})
    outcome = speed_check_outcome(cast(Any, ctx), open_lake)
    assert outcome.status == "succeeded"
    assert outcome.detail["tickers"] == 2 and "sample" not in outcome.detail
    assert outcome.detail["history_p95_seconds"] is not None
