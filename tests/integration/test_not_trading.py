"""Names that no longer trade (REQ-LEAD-BRK-14): how Stonks tells a delisted,
a taken over and a suspended name from a late price."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pandas as pd
import pytest

from stonks.production.not_trading import find_not_trading
from stonks.store.lake import DuckDBLake

#: A Monday, after the US close.
DAY = date(2026, 9, 28)
NOW = datetime(2026, 9, 28, 21, 0, tzinfo=UTC)
PEERS = [f"P{i}.US" for i in range(6)]


def bars(ticker: str, end: str, start: str = "2026-07-01") -> pd.DataFrame:
    days = [d.date() for d in pd.bdate_range(start, end) if d.date() != date(2026, 9, 7)]
    return pd.DataFrame(
        {
            "ticker": ticker,
            "date": days,
            **dict.fromkeys(("open", "high", "low", "close", "adj_close"), 10.0),
            "volume": 100.0,
        }
    )


def profile(lake: DuckDBLake, ticker: str, **cols) -> None:
    row = {"id": ticker, "asset_class": "equity", "currency": "USD", **cols}
    names = ", ".join(row)
    marks = ", ".join("?" for _ in row)
    lake.con.execute("DELETE FROM instruments WHERE id = ?", [ticker])
    lake.con.execute(f"INSERT INTO instruments ({names}) VALUES ({marks})", list(row.values()))


@pytest.fixture(params=["duckdb", "parquet"])
def lake(request, tmp_path):
    with DuckDBLake(tmp_path / "lake.duckdb", bar_backend=request.param) as lake:
        lake.migrate()
        lake.upsert_prices(pd.concat([bars(t, "2026-09-28") for t in PEERS]))
        for t in PEERS:
            profile(lake, t)
        yield lake


def find(lake, *tickers, day=DAY, now=NOW, daily=None):
    daily = [*PEERS, *tickers] if daily is None else daily
    return find_not_trading(lake, tickers, day, daily=daily, now=now)


def test_a_name_whose_market_traded_without_it_counts_as_suspended_the_same_day(lake):
    lake.upsert_prices(bars("GONE.US", "2026-09-25"))
    profile(lake, "GONE.US")
    found = find(lake, "GONE.US", "P0.US")
    assert set(found) == {"GONE.US"}
    assert found["GONE.US"].reason == "suspended"
    assert found["GONE.US"].last_price_date == date(2026, 9, 25)


def test_before_the_close_a_missing_bar_says_nothing(lake):
    lake.upsert_prices(bars("GONE.US", "2026-09-25"))
    profile(lake, "GONE.US")
    assert find(lake, "GONE.US", now=datetime(2026, 9, 28, 15, 0, tzinfo=UTC)) == {}


def test_a_market_whose_prices_are_late_says_nothing(lake):
    late = [f"L{i}.LSE" for i in range(6)]
    lake.upsert_prices(pd.concat([bars(t, "2026-09-25") for t in late]))
    lake.upsert_prices(bars("L9.LSE", "2026-09-28"))
    for t in (*late, "L9.LSE"):
        profile(lake, t)
    assert find(lake, "L0.LSE", daily=[*late, "L9.LSE"]) == {}


def test_a_name_that_often_has_no_trade_is_not_called_suspended(lake):
    thin = bars("THIN.US", "2026-09-25")
    lake.upsert_prices(thin.iloc[::3])
    profile(lake, "THIN.US")
    assert find(lake, "THIN.US") == {}


def test_a_name_fetched_with_its_whole_market_waits_for_that_load(lake):
    """A holding outside the trading universe gets its bar at night, with its
    whole exchange, so the evening run says nothing about today yet."""
    others = [f"X{i}.US" for i in range(25)]
    lake.upsert_prices(pd.concat([bars(t, "2026-09-25") for t in others]))
    lake.upsert_prices(bars("HELD.US", "2026-09-25"))
    lake.upsert_prices(bars("GONE.US", "2026-09-24"))
    for t in (*others, "HELD.US", "GONE.US"):
        profile(lake, t)
    found = find(lake, "HELD.US", "GONE.US", daily=PEERS)
    assert set(found) == {"GONE.US"}  # Friday's load had the market but not this name


def test_a_fund_priced_a_day_later_is_judged_one_session_back(lake):
    lake.upsert_prices(bars("LATE.US", "2026-09-25"))
    lake.upsert_prices(bars("SHUT.US", "2026-09-24"))
    for t in ("LATE.US", "SHUT.US"):
        profile(lake, t, security_type="fund")
    assert set(find(lake, "LATE.US", "SHUT.US")) == {"SHUT.US"}


def test_a_price_our_checks_set_aside_means_it_traded(lake):
    """A takeover offer moves a price a lot, and the bar waits for a look."""
    lake.upsert_prices(bars("JUMP.US", "2026-09-25"))
    profile(lake, "JUMP.US")
    lake.con.execute(
        "INSERT INTO quarantined_bars (ticker, timestamp, interval, open, high, low, close,"
        " adj_close, volume, reasons, source, quarantined_at) VALUES ('JUMP.US', ?, '1d', 19, 19,"
        " 19, 19, 19, 10, 'price_spike', 'fake', ?)",
        [datetime(2026, 9, 28), datetime(2026, 9, 28, 21)],
    )
    assert find(lake, "JUMP.US") == {}


def test_a_delisted_name_and_a_taken_over_one_say_so(lake):
    for t in ("DEAD.US", "DEAL.US", "SOON.US", "OLD.US"):
        lake.upsert_prices(bars(t, "2026-09-25" if t != "SOON.US" else "2026-09-28"))
    profile(lake, "DEAD.US", is_delisted=True)
    profile(lake, "DEAL.US", is_delisted=True, delisted_date=DAY, delisting_reason="merger")
    profile(lake, "SOON.US", is_delisted=True, delisted_date=date(2026, 10, 9))
    profile(lake, "OLD.US", is_delisted=True, delisted_date=date(2026, 9, 26))
    found = find(lake, "DEAD.US", "DEAL.US", "SOON.US", "OLD.US")
    assert {t: n.reason for t, n in found.items()} == {
        "DEAD.US": "delisted",
        "DEAL.US": "taken_over",
        "OLD.US": "delisted",
    }


def test_a_flag_the_prices_contradict_is_not_believed(lake):
    """A vendor flag on a name that still gets a bar (a reused code)."""
    lake.upsert_prices(bars("ALIVE.US", "2026-09-28"))
    profile(lake, "ALIVE.US", is_delisted=True)
    lake.upsert_prices(bars("AGAIN.US", "2026-09-28"))
    profile(lake, "AGAIN.US", is_delisted=True, delisted_date=date(2026, 8, 3))
    assert find(lake, "ALIVE.US", "AGAIN.US") == {}


def test_crypto_options_and_unknown_names_are_left_alone(lake):
    profile(lake, "BTC-USD.CC", asset_class="crypto", is_delisted=True)
    assert find(lake, "BTC-USD.CC", "AAPL.US:2026-12-18:C:150", "NOBODY.US") == {}


def test_a_past_day_reads_what_was_true_then(lake):
    lake.upsert_prices(bars("DEAD.US", "2026-09-25"))
    profile(lake, "DEAD.US", is_delisted=True, delisted_date=date(2026, 9, 26))
    assert find(lake, "DEAD.US", day=date(2026, 9, 24)) == {}
    assert set(find(lake, "DEAD.US")) == {"DEAD.US"}


def test_nothing_to_ask_reads_nothing(lake):
    assert find_not_trading(lake, [], DAY) == {}
