"""EODHD on recorded answers, one per endpoint."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, date, datetime
from typing import Any, cast

from stonks.ingest.sources.base import DataSource
from stonks.ingest.sources.eodhd import EodhdDataSource
from tests.contract.sources.kit import Mode, Web, load
from tests.unit.test_eodhd_calendar import EARNINGS
from tests.unit.test_eodhd_list_exchanges import _SAMPLE_PAYLOAD as EXCHANGES
from tests.unit.test_eodhd_reference import EXCHANGE, GSPC
from tests.unit.test_options_eodhd import attrs, page

WINDOWS = load("eodhd", "split_windows.json")
ARGS = {
    # the recorded hourly bars are Tesla's, around its split of 2022-08-25
    "fetch_intraday_bars": {
        "ticker": "TSLA.US",
        "since": date(2022, 8, 24),
        "until": date(2022, 8, 25),
    },
    "fetch_company_data": {"ticker": "AAPL.US"},
    "fetch_option_quotes": {"since": date(2025, 10, 1), "until": date(2025, 10, 1)},
    "fetch_exchange_details": {"exchange": "LSE"},
    "fetch_trades": {
        "start": datetime(2024, 1, 2, 14, 30, tzinfo=UTC),
        "end": datetime(2024, 1, 2, 15, 0, tzinfo=UTC),
    },
}

_FX = [
    {"date": "2020-08-27", "open": 1.183, "high": 1.19, "low": 1.176, "close": 1.1822},
    {"date": "2020-08-28", "open": 1.182, "high": 1.192, "low": 1.181, "close": 1.1903},
]
_SYMBOLS = [
    {
        "Code": "AAPL",
        "Name": "Apple Inc",
        "Exchange": "NASDAQ",
        "Currency": "USD",
        "Country": "USA",
        "Type": "Common Stock",
        "Isin": "US0378331005",
    }
]
_DIVIDENDS = {
    "data": [{"date": "2024-01-12", "symbol": "KO.US", "value": 0.46, "currency": "USD"}],
    "links": {"next": None},
}
_ECONOMIC = [
    {
        "type": "Capital Expenditure",
        "comparison": "yoy",
        "period": "Q4",
        "country": "jp",
        "date": "2024-01-03 23:50:00",
        "actual": -0.2,
        "previous": 8.1,
        "estimate": 4.9,
        "change": -8.3,
        "change_percentage": -102.469,
    }
]
_IPOS = {
    "ipos": [
        {
            "code": "2498.HK",
            "name": "RoboSense",
            "exchange": "HKSE",
            "currency": "HKD",
            "start_date": "2024-01-02",
            "offer_price": 43,
            "deal_type": "Priced",
        }
    ]
}
_SPLITS = {
    "splits": [
        {
            "code": "TBLT.US",
            "split_date": "2024-01-02",
            "optionable": "N",
            "old_shares": 65,
            "new_shares": 1,
        }
    ]
}
#: One array per field, times in milliseconds: 14:30:00.012 and 14:30:01.250.
_TICKS = {
    "ts": [1704205800012, 1704205801250],
    "price": [187.15, 187.2],
    "shares": [100, 25],
    "seq": [1, 2],
}
_TREASURY = {
    "data": [{"date": "2024-01-02", "tenor": "3M", "rate": 5.46}],
    "links": {"next": None},
}
_IDENTIFIERS = {
    "meta": {"limit": 1000, "offset": 0, "total": 1},
    "data": [{"symbol": "AAPL.US", "isin": "US0378331005", "cik": "320193"}],
    "links": {"next": None},
}


def _bulk() -> list[dict[str, Any]]:
    day = next(r for r in WINDOWS["AAPL.US"]["eod"] if r["date"] == "2020-08-28")
    return [{"code": "AAPL", "exchange_short_name": "US", **day}]


def _recorded(url: str, params: Mapping[str, str]) -> Any:
    path = url.split("/api", 1)[1]
    if path == "/exchange-symbol-list/US":
        return [] if params.get("delisted") else _SYMBOLS
    files = {
        "/fundamentals/AAPL.US": "aapl_fundamentals.json",
        "/fundamentals/SPY.US": "spy_etf_fundamentals.json",
        "/div/AAPL.US": "aapl_dividends.json",
        "/splits/AAPL.US": "aapl_splits.json",
        "/historical-market-cap/AAPL.US": "aapl_market_cap.json",
        "/news": "aapl_news.json",
        "/insider-transactions": "aapl_insider.json",
        "/sentiments": "aapl_sentiments.json",
        "/macro-indicator/USA": "usa_real_gdp.json",
    }
    if path in files:
        return load("eodhd", files[path])
    return {
        "/eod/AAPL.US": WINDOWS["AAPL.US"]["eod"],
        "/eod/EURUSD.FOREX": _FX,
        "/eod-bulk-last-day/US": _bulk(),
        "/intraday/TSLA.US": WINDOWS["TSLA.US"]["intraday_1h"],
        "/splits/TSLA.US": WINDOWS["TSLA.US"]["splits"],
        "/exchanges-list": EXCHANGES,
        "/calendar/earnings": EARNINGS,
        "/calendar/dividends": _DIVIDENDS,
        "/calendar/ipos": _IPOS,
        "/calendar/splits": _SPLITS,
        "/economic-events": _ECONOMIC,
        "/fundamentals/GSPC.INDX": GSPC,
        "/exchange-details/LSE": EXCHANGE,
        "/ust/yield-rates": _TREASURY,
        "/ticks/": _TICKS,
        "/id-mapping": _IDENTIFIERS,
        "/mp/unicornbay/options/eod": page([attrs()], total=1),
        "/user": {"apiRequests": 12, "dailyRateLimit": 100000, "apiRequestsDate": "2026-12-28"},
    }.get(path)


def _empty(url: str, params: Mapping[str, str]) -> Any:
    """No rows, in the container each endpoint uses."""
    path = url.split("/api", 1)[1]
    if path == "/user":
        return _recorded(url, params)
    if path.startswith(("/calendar/", "/ust/", "/id-mapping", "/mp/")):
        return {"data": [], "earnings": [], "ipos": [], "splits": [], "meta": {"total": 0}}
    if path.startswith(("/fundamentals/", "/exchange-details/")):
        return {}
    return []


def make(mode: Mode) -> DataSource:
    return EodhdDataSource(
        api_key="offline-test-key",
        session=cast(Any, Web(mode, _recorded, _empty)),
        max_retries=1,
        retry_backoff_seconds=0.0,
    )
