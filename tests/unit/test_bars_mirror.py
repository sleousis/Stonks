"""Bringing a folder of hard links in line with a Parquet bar store
(REQ-OPS-CD-18, REQ-OPS-BAK-25)."""

from __future__ import annotations

import os
import threading
from pathlib import Path

import pandas as pd
import pytest

from stonks.store import bars_mirror
from stonks.store.bars import ParquetBarStore
from stonks.store.bars_mirror import mirror_partitions
from stonks.store.duck import connect_memory


def _bars(ticker: str, *starts: str, close: float = 10.0) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "ticker": ticker,
            "timestamp": [pd.Timestamp(s) for s in starts],
            "interval": "1d",
            "open": 1.0,
            "high": 1.0,
            "low": 1.0,
            "close": close,
            "adj_close": close,
            "volume": 5,
        }
    )


@pytest.fixture
def store(tmp_path):
    con = connect_memory()
    made = ParquetBarStore(tmp_path / "bars", con)
    for ticker in ("AAA.US", "BBB.US", "CCC.US"):
        made.upsert(_bars(ticker, "2023-05-01", "2024-05-01"))
    yield made
    con.close()


def _tree(root: Path) -> dict[str, bytes]:
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in sorted(root.rglob("*"))
        if p.is_file() and "_locks" not in p.parts
    }


def _count_links(monkeypatch) -> list[str]:
    made: list[str] = []
    real = bars_mirror._link_or_copy

    def spy(src: str, dst: str) -> None:
        made.append("/".join(Path(dst).parts[-3:-1]))
        real(src, dst)

    monkeypatch.setattr(bars_mirror, "_link_or_copy", spy)
    return made


@pytest.mark.parametrize("workers", [1, 4])
def test_an_empty_target_gets_every_partition_in_path_order(store, tmp_path, workers):
    seen: list[tuple[str, int]] = []
    steps: list[tuple[int, int]] = []
    result = mirror_partitions(
        store,
        tmp_path / "copy",
        on_files=seen.extend,
        on_progress=lambda done, total: steps.append((done, total)),
        workers=workers,
    )
    copy = _tree(tmp_path / "copy")
    assert copy == _tree(store.root)
    assert seen == [(rel, len(data)) for rel, data in sorted(copy.items())]
    assert (result.files, result.bytes) == (len(copy), sum(len(d) for d in copy.values()))
    assert steps[0] == (0, 4) and steps[-1] == (4, 4)  # three series and the sentinel


def test_only_the_series_written_since_are_linked_again(store, tmp_path, monkeypatch):
    target = tmp_path / "copy"
    mirror_partitions(store, target)
    store.upsert(_bars("BBB.US", "2024-05-01", close=99.0))  # one year of one series
    store.upsert(_bars("DDD.US", "2024-05-01"))  # a new one
    made = _count_links(monkeypatch)
    result = mirror_partitions(store, target, workers=4)
    assert sorted(made) == ["ticker=BBB.US/year=2024", "ticker=DDD.US/year=2024"]
    assert result.changed == 2
    assert _tree(target) == _tree(store.root)


def test_a_rewrite_of_the_same_size_is_seen(store, tmp_path):
    target = tmp_path / "copy"
    mirror_partitions(store, target)
    part = store.partition_dir("1d", "AAA.US", 2024) / "part-0.parquet"
    data = part.read_bytes()
    fresh = part.with_name("part-0.parquet.tmp")
    fresh.write_bytes(bytes(reversed(data)))
    os.utime(fresh, ns=(1, part.stat().st_mtime_ns + 10_000_000))
    os.replace(fresh, part)
    mirror_partitions(store, target)
    assert _tree(target) == _tree(store.root)


def test_what_the_store_no_longer_has_is_removed(store, tmp_path):
    target = tmp_path / "copy"
    mirror_partitions(store, target)
    stray = target / "interval=1d" / "ticker=CCC.US" / "notes.txt"
    stray.write_text("x")
    (target / "interval=1h" / "ticker=AAA.US" / "year=2024").mkdir(parents=True)
    (target / "interval=1d" / "ticker=ZZZ.US" / "year=2024").mkdir(parents=True)
    (target / "junk.txt").write_text("x")
    (store.partition_dir("1d", "AAA.US", 2023) / "part-0.parquet").unlink()
    for year in (2023, 2024):  # the empty folders stay behind in the store
        (store.partition_dir("1d", "BBB.US", year) / "part-0.parquet").unlink()
    mirror_partitions(store, target)
    assert _tree(target) == _tree(store.root)
    tickers = sorted(p.name for p in (target / "interval=1d").iterdir())
    assert tickers == ["ticker=AAA.US", "ticker=CCC.US"]
    assert not (target / "interval=1h").exists()
    years = [p.name for p in (target / "interval=1d" / "ticker=AAA.US").iterdir()]
    assert years == ["year=2024"]


def test_a_copy_that_is_no_link_is_never_taken_for_the_live_file(store, tmp_path, monkeypatch):
    """Where hard links are not possible the fallback copies. Such a copy
    is written again every time, so it cannot rot unseen."""

    def no_link(src, dst):
        raise OSError("another disk")

    monkeypatch.setattr("stonks.store.bars_mirror.os.link", no_link)
    target = tmp_path / "copy"
    mirror_partitions(store, target)
    made = _count_links(monkeypatch)
    mirror_partitions(store, target)
    assert len(made) == 7  # six partitions and the sentinel
    assert _tree(target) == _tree(store.root)


def test_a_stopped_run_is_continued(store, tmp_path, monkeypatch):
    class Stop(Exception):
        pass

    monkeypatch.setattr(bars_mirror, "_CHUNK", 1)
    target = tmp_path / "copy"
    # The worker reads ahead, so on a busy machine it could finish every series
    # before the stop is heard. It may do two, then waits for it.
    ahead = threading.Semaphore(2)
    real = bars_mirror._mirror_series

    def held(*args):
        ahead.acquire(timeout=2)
        return real(*args)

    monkeypatch.setattr(bars_mirror, "_mirror_series", held)

    def stop(done: int, total: int) -> None:
        if done >= 2:
            raise Stop

    with pytest.raises(Stop):
        mirror_partitions(store, target, on_progress=stop)
    monkeypatch.setattr(bars_mirror, "_mirror_series", real)
    made = _count_links(monkeypatch)
    mirror_partitions(store, target)
    assert 0 < len(made) < 7
    assert _tree(target) == _tree(store.root)


def test_a_store_without_bars_still_gives_a_readable_copy(tmp_path):
    con = connect_memory()
    seen: list[tuple[str, int]] = []
    empty = ParquetBarStore(tmp_path / "none", con, read_only=True)
    mirror_partitions(empty, tmp_path / "copy", on_files=seen.extend)
    assert [rel for rel, _ in seen] == ["interval=_/ticker=_/year=0/part-0.parquet"]
    assert len(_tree(tmp_path / "copy")) == 1
    mirror_partitions(empty, tmp_path / "copy")
    assert len(_tree(tmp_path / "copy")) == 1
    con.close()


def test_every_series_is_from_one_moment_while_a_writer_rewrites(store, tmp_path):
    """A writer replaces both years of a series in one upsert. A mirror taken
    meanwhile, on top of an older one, never mixes two writes."""
    target = tmp_path / "copy"
    mirror_partitions(store, target)
    stop = threading.Event()
    failures: list[BaseException] = []

    def write() -> None:
        con = connect_memory()
        writer = ParquetBarStore(store.root, con)
        n = 0
        try:
            while not stop.is_set():
                n += 1
                writer.upsert(_bars("AAA.US", "2023-05-01", "2024-05-01", close=100.0 + n))
        except BaseException as exc:
            failures.append(exc)
        finally:
            con.close()

    thread = threading.Thread(target=write)
    thread.start()
    reader = connect_memory()
    try:
        for _ in range(25):
            mirror_partitions(store, target, workers=2)
            glob = (target / "interval=1d" / "ticker=AAA.US").as_posix() + "/*/*.parquet"
            rows = reader.execute(f"SELECT DISTINCT close FROM read_parquet('{glob}')").fetchall()
            assert len(rows) == 1
    finally:
        stop.set()
        thread.join()
        reader.close()
    assert not failures
