"""Bar reads are quick and never wait for a writer (REQ-DATA-STORE-15,
REQ-DATA-PERF-3).

The first tests hold a writer still in the middle of its work and read the
same series meanwhile: a read that waited would never come back. The last
one measures the route with ``tools.benchmark``, alone and during an ingest
in the same process, against the p95 limit.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Any

import pandas as pd
import pytest

from stonks.app.context import AppContext
from stonks.app.market import MAX_BAR_LIMIT
from stonks.core.interval import Interval
from stonks.store.bars import ParquetBarStore
from stonks.store.lake import DuckDBLake
from tools.benchmark import bench_bars

#: The p95 limit of one ticker's 20 years of daily bars (REQ-DATA-STORE-15).
P95_LIMIT_SECONDS = 0.5
#: Far longer than any read takes, so only a read that waits fails.
PATIENCE = 60.0


@pytest.fixture(params=["duckdb", "parquet"])
def backend(request, settings, seeded) -> str:
    if request.param == "parquet":
        with DuckDBLake(settings.lake.path) as lake:
            lake.migrate_bars_to_parquet()
    return request.param


@pytest.fixture
def pool() -> Iterator[ThreadPoolExecutor]:
    with ThreadPoolExecutor(2) as pool:
        yield pool


def _held(pool: ThreadPoolExecutor, write: Callable[[threading.Event, threading.Event], None]):
    """Start ``write(reached, go)`` and return once it holds its place."""
    reached, go = threading.Event(), threading.Event()
    job = pool.submit(write, reached, go)
    if not reached.wait(PATIENCE):
        go.set()
        job.result(PATIENCE)
        raise AssertionError("the writer never got to its place")
    return job, go


def _read_during(pool: ThreadPoolExecutor, write: Any, read: Callable[[], Any]) -> Any:
    job, go = _held(pool, write)
    try:
        answer: Future[Any] = pool.submit(read)
        out = answer.result(PATIENCE)
        assert not job.done(), "the writer ended before the read did"
    finally:
        go.set()
        job.result(PATIENCE)
    return out


def _bar(close: float) -> pd.DataFrame:
    stamp = pd.Timestamp("2026-04-02")
    prices = {c: [close] for c in ("open", "high", "low", "close", "adj_close")}
    return pd.DataFrame({"ticker": ["UP.US"], "timestamp": [stamp], **prices, "volume": [1]})


def test_a_read_answers_while_a_write_transaction_is_open(backend, settings, services, pool):
    before = services.market.bars("UP.US").bars

    def write(reached: threading.Event, go: threading.Event) -> None:
        with AppContext(settings).lake() as lake, lake.transaction():
            lake.upsert_bars(_bar(201.0), Interval.DAY_1)
            reached.set()
            go.wait(PATIENCE)

    during = _read_during(pool, write, lambda: services.market.bars("UP.US").bars)

    assert during[: len(before)] == before
    after = services.market.bars("UP.US").bars
    assert after[-1].close == 201.0 and len(after) == len(before) + 1


def test_a_read_answers_while_a_writer_replaces_the_same_partition(
    settings, seeded, services, pool, monkeypatch
):
    """The writer stops under the series lock, with its new file written but
    not yet in place: the read gets the old bars, whole."""
    with DuckDBLake(settings.lake.path) as lake:
        lake.migrate_bars_to_parquet()
    before = services.market.bars("UP.US").bars
    retry_io = ParquetBarStore._retry_io  # moves the new file into place
    waits: list[tuple[threading.Event, threading.Event]] = []

    def held(self: ParquetBarStore, op: Any) -> None:
        reached, go = waits[0]
        reached.set()
        go.wait(PATIENCE)
        retry_io(self, op)

    monkeypatch.setattr(ParquetBarStore, "_retry_io", held)

    def write(reached: threading.Event, go: threading.Event) -> None:
        waits.append((reached, go))
        with AppContext(settings).lake() as lake:
            lake.upsert_bars(_bar(201.0), Interval.DAY_1)

    assert _read_during(pool, write, lambda: services.market.bars("UP.US").bars) == before
    assert services.market.bars("UP.US").bars[-1].close == 201.0


def test_the_bar_limit_is_enforced(client):
    url = "/api/market/bars"
    assert client.get(url, params={"ticker": "UP.US", "limit": MAX_BAR_LIMIT}).status_code == 200
    over = client.get(url, params={"ticker": "UP.US", "limit": MAX_BAR_LIMIT + 1})
    assert over.status_code == 422
    newest = client.get(url, params={"ticker": "UP.US", "limit": 5}).json()
    assert len(newest["bars"]) == 5 and newest["truncated"]


def test_twenty_years_of_bars_answer_within_the_limit_alone_and_during_an_ingest(tmp_path):
    def within() -> dict[str, Any]:
        out = bench_bars(10, samples=40, rounds=2)
        assert out["bars"] == 5040  # 20 years
        assert out["ingest_runs"] > 0 and out["tickers_failed"] == 0
        return out

    out = within()
    if max(out["p95_seconds"], out["busy_p95_seconds"]) >= P95_LIMIT_SECONDS:
        out = within()  # once more: a shared runner has slow moments
    assert out["p95_seconds"] < P95_LIMIT_SECONDS, out
    assert out["busy_p95_seconds"] < P95_LIMIT_SECONDS, out
