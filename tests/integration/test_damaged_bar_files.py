"""One damaged bar file costs one ticker for one update, not the trading of
every book: the others keep their prices, the health report names it, a
backup check sees it, and the next update that brings the whole year again
puts it back (store/bars.py). Hermetic: a zeroed file stands for one a power
cut left behind."""

from __future__ import annotations

import json
import os
from collections.abc import Iterable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import duckdb
import pandas as pd
import pytest

import stonks.store.bars as bars_mod
from stonks.config import HealthConfig
from stonks.core.interval import Interval
from stonks.ingest.ensure import DataEnsurer
from stonks.ingest.ensure_settings import EnsureSettings
from stonks.ingest.pipeline import IngestPipeline
from stonks.ingest.schemas import FinancialStatementsBundle, RawPriceBar
from stonks.ingest.sources.base import DataSource
from stonks.ops.backup import DataPaths, create_backup, verify_backup
from stonks.ops.restore import restore_backup
from stonks.production.health import DAMAGED_BARS, check_health
from stonks.production.prices import load_history, load_prices
from stonks.production.tick import TickSettings, run_tick
from stonks.registry.store import StrategyRegistry
from stonks.store.bars import BarPartitionDamaged, BarPartitionUnreadable
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState
from tests.integration.test_production_tick_exits import AlwaysBuyTarget, _hold, _register

DAY = Interval.DAY_1
LAST = date(2026, 3, 20)
FIRST = date(2024, 11, 1)
NAMES = ["GOOD.US", "BAD.US"]


def _days(first: date = FIRST, last: date = LAST) -> list[date]:
    return [d.date() for d in pd.bdate_range(first, last)]


class _Vendor(DataSource):
    """Weekday bars at 100 a share, ``basis`` the share left after dividends."""

    source_id = "fake"

    def __init__(self, basis: float = 1.0, first: date = FIRST) -> None:
        self.basis = basis
        self.first = first
        self.asked: list[tuple[str, date | None]] = []

    def list_tickers(self, exchange: str) -> list[str]:
        return NAMES

    def fetch_prices(
        self, ticker: str, since: date | None = None, until: date | None = None
    ) -> Iterable[RawPriceBar]:
        self.asked.append((ticker, since))
        return [
            RawPriceBar(
                ticker=ticker,
                date=d,
                open=100.0,
                high=101.0,
                low=99.0,
                close=100.0,
                adj_close=100.0 * self.basis,
                volume=1_000,
            )
            for d in _days()
            if d >= max(since or self.first, self.first) and d <= (until or LAST)
        ]

    def fetch_fundamentals(self, ticker: str) -> FinancialStatementsBundle:
        return FinancialStatementsBundle()


def _pipeline(lake: DuckDBLake, vendor: DataSource) -> IngestPipeline:
    return IngestPipeline(
        source=vendor, lake=lake, clock=lambda: datetime(2026, 3, 21, 12, tzinfo=UTC)
    )


def _part(root: Path, year: int, ticker: str = "BAD.US") -> Path:
    return root / "interval=1d" / f"ticker={ticker}" / f"year={year}" / "part-0.parquet"


def _zero(path: Path) -> None:
    path.write_bytes(bytes(path.stat().st_size))


@pytest.fixture
def lake(tmp_path):
    lk = DuckDBLake(tmp_path / "lake.duckdb", bar_backend="parquet")
    lk.migrate()
    _pipeline(lk, _Vendor()).run_prices(NAMES)
    yield lk
    lk.close()


def _stored(lake: DuckDBLake, ticker: str = "BAD.US") -> pd.DataFrame:
    return lake.get_bars(ticker, DAY, datetime(1900, 1, 1), datetime(2200, 1, 1))


# ---- reads ---------------------------------------------------------------------


def test_the_other_tickers_keep_their_prices(lake):
    _zero(_part(lake.bars_root, LAST.year))
    book = load_prices(lake, NAMES, ["GOOD.US"], LAST, max_staleness_days=5)
    assert set(book.prices) == {"GOOD.US"}
    assert book.fresh == {"GOOD.US"}
    assert set(load_history(lake, NAMES, LAST)) == {"GOOD.US"}


def test_a_held_ticker_without_readable_prices_is_never_left_out_of_the_book(lake):
    _zero(_part(lake.bars_root, LAST.year))
    with pytest.raises(BarPartitionUnreadable, match=r"BAD\.US"):
        load_prices(lake, NAMES, ["BAD.US"], LAST, max_staleness_days=5)


def test_a_damaged_old_year_costs_a_holding_nothing_but_its_history(lake):
    """The last close is in another file. The health report still names it."""
    _zero(_part(lake.bars_root, 2024))
    book = load_prices(lake, NAMES, ["BAD.US"], LAST, max_staleness_days=5)
    assert book.prices["BAD.US"] == 100.0


def test_a_failure_no_damaged_file_explains_is_raised_as_it_is(lake, monkeypatch):
    def sick(*args, **kwargs):
        raise duckdb.InvalidInputException("the process is in trouble")

    monkeypatch.setattr(lake, "sql", sick)
    with pytest.raises(duckdb.InvalidInputException, match="in trouble"):
        load_prices(lake, NAMES, [], LAST, max_staleness_days=5)


def test_the_health_report_names_the_ticker(lake, tmp_path):
    _zero(_part(lake.bars_root, 2025))
    state = SqliteState(tmp_path / "state.sqlite")
    state.migrate()
    now = datetime(2026, 3, 21, 12, tzinfo=UTC)
    try:
        report = check_health(state, lake, NAMES, HealthConfig(), now)
    finally:
        state.close()
    checks = {c.name: c for c in report.checks}
    assert checks["freshness:GOOD.US"].ok
    assert not checks["freshness:BAD.US"].ok
    assert checks["freshness:BAD.US"].detail == DAMAGED_BARS


def test_a_tick_trades_the_other_tickers(lake, tmp_path):
    _zero(_part(lake.bars_root, 2025))
    state = SqliteState(tmp_path / "state.sqlite")
    state.migrate()
    registry = StrategyRegistry(state=state, artifacts_dir=tmp_path / "artifacts")
    try:
        sid = _register(registry, AlwaysBuyTarget({"ticker": "GOOD.US", "allocation": 1.0}))
        _hold(state, sid, {"GOOD.US": 1.0}, cash=1_000.0)
        settings = TickSettings(universe=NAMES, initial_cash=10_000.0)
        result = run_tick(state, lake, registry, settings, as_of=LAST)
        assert result.status == "ok"
        row = state.sql("SELECT positions_json FROM portfolio_snapshots ORDER BY id DESC LIMIT 1")
        assert json.loads(row[0]["positions_json"]) == {"GOOD.US": 2.0}
    finally:
        state.close()


# ---- putting the file back --------------------------------------------------------


def test_the_next_update_fetches_the_series_again(lake):
    """Also onto the vendor's newest adjustment, all of it on one basis."""
    before = _stored(lake)
    bad = _part(lake.bars_root, 2025)
    _zero(bad)
    vendor = _Vendor(basis=0.98)
    result = _pipeline(lake, vendor).run_prices(NAMES, since=LAST - timedelta(days=5))

    assert result.status == "ok"
    after = _stored(lake)
    assert after["timestamp"].tolist() == before["timestamp"].tolist()
    assert set(after["adj_close"]) == {98.0}
    # one more request, for that ticker only, from its first bar
    assert vendor.asked[-1] == ("BAD.US", FIRST) and len(vendor.asked) == 3
    # the damaged file is kept where no reader looks
    kept = list((lake.bars_root / "_damaged").rglob("*.bad"))
    assert len(kept) == 1 and kept[0].read_bytes().strip(b"\0") == b""
    assert load_prices(lake, NAMES, NAMES, LAST, max_staleness_days=5).prices["BAD.US"] == 100.0


def test_a_ticker_that_moved_is_repaired_from_its_new_source_only(lake):
    """REQ-DATA-LOSS-6: the source it left is not asked again."""
    before = _stored(lake)
    _zero(_part(lake.bars_root, 2025))
    old, new = _Vendor(), _Vendor()
    new.source_id = "fake_new"
    pipeline = IngestPipeline(
        source=old,
        lake=lake,
        clock=lambda: datetime(2026, 3, 21, 12, tzinfo=UTC),
        moved=lambda _source_id: {"BAD.US": new},
    )
    result = pipeline.run_prices(NAMES, since=LAST - timedelta(days=5))

    assert result.status == "ok"
    assert _stored(lake)["timestamp"].tolist() == before["timestamp"].tolist()
    assert {ticker for ticker, _ in old.asked} == {"GOOD.US"}
    assert new.asked[-1] == ("BAD.US", FIRST)


def test_a_vendor_that_no_longer_has_the_year_never_leaves_a_short_one(lake):
    bad = _part(lake.bars_root, 2025)
    _zero(bad)
    result = _pipeline(lake, _Vendor(first=date(2025, 6, 2))).run_prices(
        NAMES, since=LAST - timedelta(days=5)
    )
    assert result.failed == ("BAD.US",)
    assert bad.read_bytes().strip(b"\0") == b""  # still there, still refused
    with pytest.raises(BarPartitionDamaged):
        _stored(lake)


def test_a_file_only_this_process_cannot_read_is_never_replaced(lake, monkeypatch):
    """2026-12-06: good files failed in a process in trouble."""
    part = _part(lake.bars_root, 2025)
    content = part.read_bytes()

    def sick(self, *args, **kwargs):
        raise duckdb.InvalidInputException("cannot decode")

    monkeypatch.setattr(bars_mod.ParquetBarStore, "_write_file", sick)
    frame = _stored(lake)
    with pytest.raises(BarPartitionUnreadable) as caught:
        lake.upsert_bars(frame, DAY)
    assert not isinstance(caught.value, BarPartitionDamaged)
    assert part.read_bytes() == content
    assert not (lake.bars_root / "_damaged").exists()


def test_a_lab_that_asks_for_the_data_gets_the_damaged_series_back(lake):
    before = len(_stored(lake))
    _zero(_part(lake.bars_root, 2025))
    vendor = _Vendor()
    ensurer = DataEnsurer(
        lake,
        vendor,
        EnsureSettings(plans={"fake": "all_in_one"}),
        pipeline_factory=lambda source, lk: _pipeline(lk, source),
        clock=lambda: datetime(2026, 3, 21, 12, tzinfo=UTC),
    )
    report = ensurer.ensure(NAMES, date(2026, 1, 5), LAST)
    assert report.failed == []
    assert len(_stored(lake)) == before
    assert {t for t, _ in vendor.asked} == {"BAD.US"}


# ---- writing safely, backups --------------------------------------------------------


def test_a_bar_file_is_on_the_disk_before_it_replaces_the_old_one(lake, monkeypatch):
    order: list[str] = []
    fsync, replace = os.fsync, os.replace
    monkeypatch.setattr(os, "fsync", lambda fd: (order.append("flush"), fsync(fd))[1])
    monkeypatch.setattr(os, "replace", lambda a, b: (order.append("replace"), replace(a, b))[1])
    lake.upsert_bars(_stored(lake).tail(1), DAY)
    assert order == ["flush", "replace"]


def test_a_backup_check_finds_a_damaged_bar_file(lake, tmp_path):
    _zero(_part(lake.bars_root, 2025))
    paths = DataPaths(
        lake=lake.path, state=tmp_path / "state.sqlite", artifacts=tmp_path / "artifacts"
    )
    backup = create_backup(paths, tmp_path / "backups", lake=lake)
    report = verify_backup(backup)
    assert report.damaged_bars == ["lake/bars/interval=1d/ticker=BAD.US/year=2025/part-0.parquet"]
    assert len(report.findings) == 1
    # everything else in it is sound, so it is kept and can be restored
    assert report.ok
    fresh = tmp_path / "restored"
    restore_backup(
        backup,
        DataPaths(
            lake=fresh / "lake.duckdb",
            state=fresh / "state.sqlite",
            artifacts=fresh / "artifacts",
        ),
    )
