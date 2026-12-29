"""data_fingerprint over a real DuckDB lake (BL-06)."""

from __future__ import annotations

from datetime import date

import pandas as pd

from stonks.lab.dataset import LabDataset
from stonks.lab.manifest import build_manifest, data_fingerprint

UNIVERSE = ["UP.US", "DOWN.US", "FLAT.US"]


def _ds(lake, universe=UNIVERSE, start=date(2025, 10, 1), end=date(2026, 4, 1)):
    return LabDataset(lake=lake, universe=list(universe), start=start, end=end)


def test_fingerprint_describes_each_ticker(lake_trending):
    fp = data_fingerprint(_ds(lake_trending))
    assert set(fp["tickers"]) == set(UNIVERSE)
    up = fp["tickers"]["UP.US"]
    n = len(pd.bdate_range("2025-10-01", "2026-04-01"))
    assert up["count"] == n
    assert up["first"].startswith("2025-10-01")
    assert up["last"].startswith("2026-04-01")
    assert len(up["bars_hash"]) == 32
    assert fp["interval"] == "1d"
    assert fp["window"] == ["2025-10-01", "2026-04-01"]
    assert len(fp["hash"]) == 64


def test_fingerprint_is_stable(lake_trending):
    assert data_fingerprint(_ds(lake_trending)) == data_fingerprint(_ds(lake_trending))


def test_fingerprint_changes_when_one_close_changes(lake_trending):
    before = data_fingerprint(_ds(lake_trending))
    lake_trending.con.execute(
        "UPDATE bars SET close = close + 0.01 WHERE ticker = 'FLAT.US' "
        "AND timestamp = TIMESTAMP '2026-01-15'"
    )
    after = data_fingerprint(_ds(lake_trending))
    assert after["hash"] != before["hash"]
    assert after["tickers"]["FLAT.US"]["bars_hash"] != before["tickers"]["FLAT.US"]["bars_hash"]
    assert after["tickers"]["UP.US"] == before["tickers"]["UP.US"]


def test_fingerprint_ignores_bars_outside_the_window(lake_trending):
    ds = _ds(lake_trending, start=date(2025, 11, 1), end=date(2026, 1, 1))
    before = data_fingerprint(ds)
    lake_trending.con.execute(
        "UPDATE bars SET close = close + 1 WHERE timestamp > TIMESTAMP '2026-02-01'"
    )
    assert data_fingerprint(ds) == before


def test_ticker_without_bars_has_zero_count(lake_trending):
    fp = data_fingerprint(_ds(lake_trending, universe=["UP.US", "NONE.US"]))
    assert fp["tickers"]["NONE.US"] == {
        "count": 0,
        "first": None,
        "last": None,
        "bars_hash": None,
    }


def test_build_manifest_carries_the_fingerprint(lake_trending):
    ds = _ds(lake_trending)
    assert build_manifest(None, ds, {})["data_fingerprint"] == data_fingerprint(ds)


# ---- RS-18: every input that changes a result changes the hash ----------------------


def test_fingerprint_changes_when_one_open_changes(lake_trending):
    before = data_fingerprint(_ds(lake_trending))
    lake_trending.con.execute(
        "UPDATE bars SET open = open + 0.01 WHERE ticker = 'UP.US' "
        "AND timestamp = TIMESTAMP '2026-01-15'"
    )
    assert data_fingerprint(_ds(lake_trending))["hash"] != before["hash"]


def test_fingerprint_changes_when_high_low_or_volume_change(lake_trending):
    before = data_fingerprint(_ds(lake_trending))["hash"]
    for col, delta in (("high", 0.01), ("low", -0.01), ("volume", 1)):
        lake_trending.con.execute(
            f"UPDATE bars SET {col} = {col} + {delta} WHERE ticker = 'DOWN.US' "
            "AND timestamp = TIMESTAMP '2026-01-15'"
        )
        after = data_fingerprint(_ds(lake_trending))["hash"]
        assert after != before, col
        before = after


def test_fingerprint_changes_when_a_split_or_dividend_is_added(lake_trending):
    before = data_fingerprint(_ds(lake_trending))["hash"]
    lake_trending.con.execute(
        "INSERT INTO stock_splits (ticker, date, ratio) VALUES ('UP.US', DATE '2025-12-01', 4.0)"
    )
    with_split = data_fingerprint(_ds(lake_trending))["hash"]
    assert with_split != before
    lake_trending.con.execute(
        "INSERT INTO dividends (ticker, ex_date, amount) VALUES ('UP.US', DATE '2025-12-05', 0.5)"
    )
    assert data_fingerprint(_ds(lake_trending))["hash"] != with_split


def test_fingerprint_covers_warm_up_bars_before_the_start(lake_trending):
    ds = _ds(lake_trending, start=date(2025, 12, 1), end=date(2026, 3, 1))
    before = data_fingerprint(ds)["hash"]
    lake_trending.con.execute(
        "UPDATE bars SET close = close + 1 WHERE ticker = 'UP.US' "
        "AND timestamp = TIMESTAMP '2025-11-03'"
    )
    assert data_fingerprint(ds)["hash"] != before


# ---- reference tickers, the benchmark and every interval read (BE-28) -----------------


def _bump(lake, ticker: str, interval: str = "1d") -> None:
    lake.con.execute(
        f"UPDATE bars SET close = close + 0.01 WHERE ticker = '{ticker}' "
        f"AND interval = '{interval}' AND timestamp = TIMESTAMP '2026-01-15'"
    )


def test_a_reference_ticker_bar_changes_the_hash(lake_trending):
    ds = LabDataset(
        lake=lake_trending, universe=["UP.US"], start=date(2025, 10, 1), end=date(2026, 4, 1),
        reference_tickers=("DOWN.US",), benchmark="none",
    )  # fmt: skip
    before = data_fingerprint(ds)
    assert "DOWN.US" in before["references"]
    _bump(lake_trending, "DOWN.US")
    assert data_fingerprint(ds)["hash"] != before["hash"]


def test_a_benchmark_bar_changes_the_hash(lake_trending):
    ds = LabDataset(
        lake=lake_trending, universe=["UP.US"], start=date(2025, 10, 1), end=date(2026, 4, 1),
        benchmark="FLAT.US",
    )  # fmt: skip
    before = data_fingerprint(ds)
    _bump(lake_trending, "FLAT.US")
    assert data_fingerprint(ds)["hash"] != before["hash"]


def test_an_intraday_run_also_hashes_the_daily_bars_it_reads(lake_trending):
    from datetime import datetime, timedelta

    from stonks.core.interval import Interval

    hourly = pd.DataFrame(
        [
            {"ticker": "UP.US", "timestamp": datetime(2026, 1, 15, 14) + timedelta(hours=h),
             "open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0, "adj_close": 1.0, "volume": 1}
            for h in range(3)
        ]
    )  # fmt: skip
    lake_trending.upsert_bars(hourly, interval=Interval.HOUR_1)
    ds = LabDataset(
        lake=lake_trending, universe=["UP.US"], start=date(2026, 1, 1), end=date(2026, 2, 1),
        interval=Interval.HOUR_1, benchmark="none",
    )  # fmt: skip
    before = data_fingerprint(ds)
    _bump(lake_trending, "UP.US", "1d")
    assert data_fingerprint(ds)["hash"] != before["hash"]


# ---- sources and quarantine (REQ-DATA-INT-2) ----------------------------------------


def _ingest_run(lake, source: str, kind: str, ok: int) -> None:
    run_id = lake.open_ingest_run(source, kind)
    lake.con.execute("UPDATE ingest_runs SET tickers_ok = ? WHERE id = ?", [ok, run_id])


def test_the_manifest_names_the_sources_of_the_bars(lake_trending):
    lake_trending.con.execute(
        "INSERT INTO bar_fetch_ranges VALUES ('UP.US', '1d', DATE '2025-10-01',"
        " DATE '2026-04-01', 'eodhd', 120, now()),"
        " ('DOWN.US', '1h', DATE '2025-10-01', DATE '2026-04-01', 'eodhd', 120, now())"
    )
    lake_trending.con.execute(
        "INSERT INTO bar_revisions (ticker, timestamp, interval, known_at, source)"
        " VALUES ('UP.US', TIMESTAMP '2026-01-15', '1d', now(), 'yahoo')"
    )
    _ingest_run(lake_trending, "yahoo", "prices", 3)
    _ingest_run(lake_trending, "eodhd", "prices", 2)
    _ingest_run(lake_trending, "eodhd", "fundamentals", 1)
    _ingest_run(lake_trending, "defillama", "prices", 0)  # stored nothing

    sources = build_manifest(None, _ds(lake_trending), {})["data_sources"]

    assert sources == {
        "bars": {"UP.US": ["eodhd", "yahoo"]},
        "unrecorded": ["DOWN.US", "FLAT.US", "SPY.US"],  # another interval's fetch does not count
        "ingested": {"fundamentals": ["eodhd"], "prices": ["eodhd", "yahoo"]},
    }


def test_the_manifest_reads_the_per_series_write_record_when_the_lake_has_one(lake_trending):
    lake_trending.con.execute(
        "CREATE TABLE IF NOT EXISTS bar_series_writes"
        " (ticker VARCHAR, interval VARCHAR, source VARCHAR, run_id INTEGER,"
        " first_bar TIMESTAMP, last_bar TIMESTAMP, written_at TIMESTAMP)"
    )
    lake_trending.con.execute("DELETE FROM bar_series_writes")
    lake_trending.con.execute(
        "INSERT INTO bar_series_writes"
        " VALUES ('FLAT.US', '1d', 'yahoo', 1, now(), now(), now(), 'as_traded')"
    )
    sources = build_manifest(None, _ds(lake_trending), {})["data_sources"]
    assert sources["bars"] == {"FLAT.US": ["yahoo"]}


def test_the_manifest_counts_quarantined_bars_in_the_window(lake_trending):
    for ticker, stamp, released in [
        ("UP.US", "2026-01-15", "NULL"),
        ("UP.US", "2026-01-16", "NULL"),
        ("DOWN.US", "2026-01-15", "now()"),  # an admin released it into the store
        ("DOWN.US", "2020-01-15", "NULL"),  # before the window
    ]:
        lake_trending.con.execute(
            "INSERT INTO quarantined_bars"
            " (ticker, timestamp, interval, reasons, quarantined_at, released_at)"
            f" VALUES ('{ticker}', TIMESTAMP '{stamp}', '1d', 'spike', now(), {released})"
        )
    manifest = build_manifest(None, _ds(lake_trending), {})
    assert manifest["quarantined_bars"] == {"total": 2, "tickers": {"UP.US": 2}}


def test_an_unreadable_lake_leaves_the_sources_out(lake_trending):
    lake_trending.con.execute("DROP TABLE ingest_runs")
    manifest = build_manifest(None, _ds(lake_trending), {})
    assert manifest["data_sources"] is None
    assert manifest["quarantined_bars"] == {"total": 0, "tickers": {}}
