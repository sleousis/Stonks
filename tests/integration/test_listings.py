"""What was listed on a past day, names delisted since included
(REQ-DATA-UNI-8): the lake read, the route and the CLI."""

from __future__ import annotations

from datetime import date, datetime

import pandas as pd
import pytest
from typer.testing import CliRunner

from stonks.store.lake import DuckDBLake
from stonks.store.listings import listed_on

DAY = date(2015, 6, 1)


def _bars(ticker: str, start: str, end: str) -> pd.DataFrame:
    days = pd.bdate_range(start, end)
    return pd.DataFrame(
        {
            "ticker": ticker,
            "date": [d.date() for d in days],
            **dict.fromkeys(("open", "high", "low", "close", "adj_close"), 10.0),
            "volume": 100.0,
        }
    )


def _fill(lake: DuckDBLake) -> None:
    lake.upsert_prices(
        pd.concat(
            [
                _bars("BARS.US", "2014-01-02", "2014-01-31"),
                _bars("LATEBARS.US", "2016-01-04", "2016-01-29"),
                _bars("DEADBARS.US", "2015-05-01", "2015-06-01"),
                _bars("GONEBARS.US", "2014-05-01", "2015-05-29"),
            ],
            ignore_index=True,
        )
    )
    rows = [
        # id, exchange, ipo, delisted, is_delisted, updated_at
        ("OLD.US", "NYSE", date(1990, 1, 2), None, False, None),
        ("DEAD.US", "NYSE", date(1990, 1, 2), date(2018, 3, 1), True, None),
        ("GONE.US", "NYSE", date(1990, 1, 2), date(2015, 6, 1), True, None),
        ("NEW.US", "NYSE", date(2019, 5, 1), None, False, None),
        ("TODAY.US", "NASDAQ", DAY, None, False, None),
        ("BARS.US", "NASDAQ", None, None, False, None),
        ("LATEBARS.US", "NASDAQ", None, None, False, None),
        ("DEADBARS.US", "NASDAQ", None, None, True, None),
        ("GONEBARS.US", "NASDAQ", None, None, True, None),
        ("UNDATED.US", "NASDAQ", None, None, False, None),
        ("UNDATEDDEAD.US", "NASDAQ", None, None, True, datetime(2020, 1, 1)),
        ("ABROAD.LSE", "LSE", date(1990, 1, 2), None, False, None),
    ]
    lake.con.executemany(
        "INSERT INTO instruments (id, asset_class, exchange, ipo_date, delisted_date,"
        " is_delisted, updated_at) VALUES (?, 'equity', ?, ?, ?, ?, ?)",
        [list(r) for r in rows],
    )


@pytest.fixture(params=["duckdb", "parquet"])
def lake(request, tmp_path):
    with DuckDBLake(tmp_path / "lake.duckdb", bar_backend=request.param) as lake:
        lake.migrate()
        _fill(lake)
        yield lake


NYSE = ["DEAD.US", "OLD.US"]
NASDAQ = ["BARS.US", "DEADBARS.US", "TODAY.US", "UNDATED.US", "UNDATEDDEAD.US"]


def test_the_list_is_what_was_listed_that_day(lake):
    frame, total = listed_on(lake, DAY)
    assert list(frame["id"]) == sorted(["ABROAD.LSE", *NYSE, *NASDAQ])
    assert total == len(frame)


def test_the_exchange_is_a_venue_or_the_ticker_code_in_any_case(lake):
    assert list(listed_on(lake, DAY, exchange="nyse")[0]["id"]) == NYSE
    assert list(listed_on(lake, DAY, exchange="us")[0]["id"]) == sorted([*NYSE, *NASDAQ])
    assert listed_on(lake, DAY, exchange="XETRA")[1] == 0


def test_each_row_says_from_when_to_when(lake):
    rows = listed_on(lake, DAY)[0].set_index("id")
    assert rows.loc["DEAD.US", ["listed_from", "listed_until"]].tolist() == [
        date(1990, 1, 2),
        date(2018, 3, 1),
    ]
    assert rows.loc["BARS.US", "listed_from"] == date(2014, 1, 2)  # its first daily bar
    assert rows.loc["DEADBARS.US", "listed_until"] == date(2015, 6, 2)  # after its last bar
    assert rows.loc["UNDATED.US", ["listed_from", "listed_until"]].tolist() == [None, None]


def test_an_undated_dead_name_ends_when_its_profile_said_so(lake):
    assert "UNDATEDDEAD.US" not in list(listed_on(lake, date(2020, 1, 1))[0]["id"])


def test_a_page_keeps_the_total(lake):
    frame, total = listed_on(lake, DAY, limit=2, offset=1)
    assert list(frame["id"]) == sorted(["ABROAD.LSE", *NYSE, *NASDAQ])[1:3]
    assert total == 8


def test_a_parquet_lake_without_an_index_reads_no_bars(tmp_path, monkeypatch):
    with DuckDBLake(tmp_path / "lake.duckdb", bar_backend="parquet") as lake:
        lake.migrate()
        _fill(lake)
        monkeypatch.setattr(lake, "bar_series_ready", lambda: False)
        rows = listed_on(lake, DAY)[0].set_index("id")
    assert rows.loc["BARS.US", "listed_from"] is None


def test_the_cli_prints_the_day(tmp_path, monkeypatch):
    from stonks.cli import app

    with DuckDBLake(tmp_path / "lake.duckdb") as lake:
        lake.migrate()
        _fill(lake)
    monkeypatch.chdir(tmp_path)
    (tmp_path / "config").mkdir()
    lake_path = (tmp_path / "lake.duckdb").as_posix()
    (tmp_path / "config" / "default.toml").write_text(f'[lake]\npath = "{lake_path}"\n')
    out = CliRunner().invoke(app, ["universe", "listed", "NYSE", "--as-of", "2015-06-01"])
    assert out.exit_code == 0, out.output
    assert "DEAD.US\t1990-01-02 until 2018-03-01" in out.output
    assert "2 listed on 2015-06-01" in out.output
