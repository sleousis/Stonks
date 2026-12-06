"""The bar revision log (REQ-DATA-PIT-7, Owner DATA4) and the admin-only
quarantine release (REQ-DATA-QUAL-12, Owner DATA3), on both bar stores."""

from __future__ import annotations

from datetime import datetime

import pandas as pd
import pytest

from stonks.core.interval import Interval
from stonks.store.lake import DuckDBLake

DAY = Interval.DAY_1
T1, T2 = datetime(2026, 1, 5), datetime(2026, 1, 6)


@pytest.fixture(params=["duckdb", "parquet"])
def lake(request, tmp_path):
    lk = DuckDBLake(tmp_path / "lake.duckdb", bar_backend=request.param)
    lk.migrate()
    yield lk
    lk.close()


def _bars(rows):
    return pd.DataFrame(
        [
            {
                "ticker": t,
                "timestamp": ts,
                "open": c,
                "high": c,
                "low": c,
                "close": c,
                "adj_close": adj if adj is not None else c,
                "volume": vol,
            }
            for t, ts, c, adj, vol in rows
        ]
    )


def test_a_changed_bar_keeps_its_old_values_with_run_and_source(lake):
    lake.upsert_bars(_bars([("A.US", T1, 10.0, None, 100), ("A.US", T2, 11.0, None, 100)]), DAY)
    assert lake.bar_revisions("A.US").empty  # first write: nothing revised

    with lake.revision_tag(7, "eodhd"):
        lake.upsert_bars(_bars([("A.US", T1, 10.5, None, 100), ("A.US", T2, 11.0, None, 100)]), DAY)
    log = lake.bar_revisions("A.US", DAY)
    assert len(log) == 1
    row = log.iloc[0]
    assert pd.Timestamp(row["timestamp"]) == pd.Timestamp(T1)
    assert (row["close"], row["new_close"]) == (10.0, 10.5)
    assert (int(row["run_id"]), row["source"]) == (7, "eodhd")
    assert row["known_at"] is not None
    # the bar store holds the new value (last write wins)
    assert lake.get_bars("A.US", DAY, T1, T1)["close"].iloc[0] == 10.5


def test_changes_within_the_tolerance_and_adj_close_moves_are_not_revisions(lake):
    lake.upsert_bars(_bars([("A.US", T1, 10.0, None, 100)]), DAY)
    lake.upsert_bars(_bars([("A.US", T1, 10.0 * (1 + 1e-9), 9.0, 100)]), DAY)
    assert lake.bar_revisions("A.US").empty


def test_a_volume_change_is_a_revision(lake):
    lake.upsert_bars(_bars([("A.US", T1, 10.0, None, 100)]), DAY)
    lake.upsert_bars(_bars([("A.US", T1, 10.0, None, 250)]), DAY, run_id=3, source="yahoo")
    (row,) = lake.bar_revisions("A.US").to_dict("records")
    assert (row["volume"], row["new_volume"], row["source"]) == (100, 250, "yahoo")


def test_known_by_hides_later_revisions(lake):
    lake.upsert_bars(_bars([("A.US", T1, 10.0, None, 100)]), DAY)
    lake.upsert_bars(_bars([("A.US", T1, 12.0, None, 100)]), DAY)
    assert lake.bar_revisions("A.US", known_by=datetime(2000, 1, 1)).empty


# ---- quarantine release ---------------------------------------------------------------


def _quarantine(lake, close: float = 99.0) -> int:
    lake.con.execute(
        "INSERT INTO quarantined_bars (ticker, timestamp, interval, open, high, low, close,"
        " adj_close, volume, reasons, source, quarantined_at)"
        " VALUES ('A.US', ?, '1d', ?, ?, ?, ?, ?, 10, 'spike', 'eodhd', ?)",
        [T1, close, close, close, close, close, T2],
    )
    return int(lake.con.execute("SELECT max(id) FROM quarantined_bars").fetchone()[0])


def test_releasing_a_quarantined_bar_writes_it_to_the_bar_store(lake):
    bar_id = _quarantine(lake)
    assert lake.quarantine_counts(["A.US"], DAY, T1, T2) == {"A.US": 1}
    row = lake.release_quarantined_bar(bar_id, by="user:usr_admin", reason="real crash")
    assert row["released_by"] == "user:usr_admin"
    assert lake.get_bars("A.US", DAY, T1, T1)["close"].iloc[0] == 99.0
    # released bars no longer block a lab run, and the row stays as a record
    assert lake.quarantine_counts(["A.US"], DAY, T1, T2) == {}
    assert lake.quarantined_bars().empty
    kept = lake.quarantined_bars(include_released=True)
    assert kept.iloc[0]["release_reason"] == "real crash"
    with pytest.raises(ValueError, match="already released"):
        lake.release_quarantined_bar(bar_id, by="user:usr_admin", reason="again")
    with pytest.raises(KeyError):
        lake.release_quarantined_bar(9999, by="user:usr_admin", reason="none")
