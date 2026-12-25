"""Kept lake snapshots of promoted strategies (REQ-LAB-REPRO-9, owner LAB5).

Every snapshot here lives under ``tmp_path``, never under ``data/``.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import duckdb
import pytest

from stonks.lab.strategy_snapshots import StrategySnapshots
from tests.fixtures.parallel_lab import random_walk_lake

UNIVERSE = ["A.US", "B.US"]


class _Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        self.now += timedelta(minutes=1)
        return self.now


@pytest.fixture(params=["duckdb", "parquet"])
def lake(request, tmp_path):
    lake = random_walk_lake(tmp_path / "data" / "lake.duckdb", UNIVERSE, periods=40)
    if request.param == "parquet":
        lake.migrate_bars_to_parquet()
    yield lake
    lake.close()


def _bars(lake) -> int:
    return int(lake.sql("SELECT COUNT(*) AS n FROM bars")["n"].iloc[0])


def test_a_kept_snapshot_is_a_read_only_copy_that_does_not_move(lake, tmp_path) -> None:
    store = StrategySnapshots(tmp_path / "kept", max_bytes=10**12, clock=_Clock())
    assert store.latest("mom_1") is None
    kept = store.take("mom_1", lake)
    assert kept is not None and kept.strategy_id == "mom_1"
    assert store.latest("mom_1") == kept
    before = _bars(lake)
    lake.con.execute("DELETE FROM instruments")
    copy = kept.open()
    try:
        assert copy.read_only
        assert _bars(copy) == before > 0
        assert int(copy.sql("SELECT COUNT(*) AS n FROM instruments")["n"].iloc[0]) > 0
        with pytest.raises(duckdb.Error):
            copy.con.execute("DELETE FROM instruments")
    finally:
        copy.close()


def test_a_new_snapshot_of_a_strategy_replaces_its_older_one(lake, tmp_path) -> None:
    store = StrategySnapshots(tmp_path / "kept", max_bytes=10**12, clock=_Clock())
    first = store.take("mom_1", lake)
    second = store.take("mom_1", lake)
    assert first is not None and second is not None
    assert store.latest("mom_1") == second
    assert [k.name for k in store.all()] == [second.name]
    assert not first.directory.exists()


def test_odd_strategy_ids_get_a_safe_folder(lake, tmp_path) -> None:
    store = StrategySnapshots(tmp_path / "kept", max_bytes=10**12, clock=_Clock())
    kept = store.take("../a b:c", lake)
    assert kept is not None
    assert kept.directory.resolve().is_relative_to((tmp_path / "kept").resolve())
    assert store.latest("../a b:c") == kept


def test_retired_snapshots_are_pruned_oldest_first_and_active_ones_kept(lake, tmp_path) -> None:
    store = StrategySnapshots(tmp_path / "kept", max_bytes=10**12, clock=_Clock())
    old = store.take("old_retired", lake)
    new = store.take("new_retired", lake)
    active = store.take("live", lake)
    assert old and new and active
    statuses = {"old_retired": "retired", "new_retired": "retired", "live": "active"}

    # just over the cap: only the oldest retired one goes
    store.max_bytes = store.usage_bytes() - 1
    removed = store.prune(statuses)
    assert [k.strategy_id for k in removed] == ["old_retired"]
    assert {k.strategy_id for k in store.all()} == {"new_retired", "live"}

    # room for none: every retired one goes, the active one stays
    store.max_bytes = 1
    removed = store.prune(statuses)
    assert [k.strategy_id for k in removed] == ["new_retired"]
    assert [k.strategy_id for k in store.all()] == ["live"]


def test_a_snapshot_of_a_strategy_no_longer_registered_is_pruned_like_a_retired_one(
    lake, tmp_path
) -> None:
    store = StrategySnapshots(tmp_path / "kept", max_bytes=10**12, clock=_Clock())
    assert store.take("gone", lake) and store.take("trial", lake)
    store.max_bytes = 1
    removed = store.prune({"trial": "shadow"})
    assert [k.strategy_id for k in removed] == ["gone"]
    assert [k.strategy_id for k in store.all()] == ["trial"]


def test_hard_linked_files_count_once(lake, tmp_path) -> None:
    store = StrategySnapshots(tmp_path / "kept", max_bytes=10**12, clock=_Clock())
    kept = store.take("mom_1", lake)
    assert kept is not None
    total = sum(p.stat().st_size for p in kept.directory.rglob("*") if p.is_file())
    assert 0 < store.usage_bytes() <= total


def test_an_unfinished_snapshot_is_never_read(lake, tmp_path) -> None:
    store = StrategySnapshots(tmp_path / "kept", max_bytes=10**12, clock=_Clock())
    kept = store.take("mom_1", lake)
    assert kept is not None
    (kept.directory / "kept.json").unlink()
    assert store.latest("mom_1") is None
    assert store.all() == []
