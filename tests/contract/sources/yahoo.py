"""Yahoo Finance on what yfinance returned (``tests/fixtures/yahoo``)."""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

import pandas as pd
from yfinance.exceptions import YFException

from stonks.ingest.sources.base import DataSource
from stonks.ingest.sources.yahoo import YahooDataSource
from tests.contract.sources.kit import Mode, load

RECORDED = load("yahoo", "recorded.json")
#: Hourly bars reach back two years, so they were recorded on recent days.
ARGS = {
    "fetch_intraday_bars": {"since": date(2026, 12, 21), "until": date(2026, 12, 22)},
    "fetch_macro_indicator": {"indicator": "vix_spot"},
}


def _index(rows: list[dict[str, Any]]) -> pd.DatetimeIndex:
    # Yahoo's days are exchange-local: one offset per answer after this
    stamps = pd.to_datetime([r["at"] for r in rows], utc=True)
    zones = {"-05:00": "America/New_York", "-04:00": "America/New_York"}
    offset = rows[0]["at"][-6:]
    fixed = {"-06:00": "America/Chicago", "+00:00": "Europe/London", "+02:00": "Asia/Jerusalem"}
    return pd.DatetimeIndex(stamps).tz_convert({**zones, **fixed}[offset])


def _frame(rows: list[dict[str, Any]]) -> pd.DataFrame:
    if not rows:
        return pd.DataFrame()
    return pd.DataFrame(
        [{k: v for k, v in r.items() if k != "at"} for r in rows], index=_index(rows)
    )


def _series(rows: list[dict[str, Any]]) -> pd.Series:
    if not rows:
        return pd.Series(dtype=float, index=pd.DatetimeIndex([], tz="America/New_York"))
    return pd.Series([r["value"] for r in rows], index=_index(rows), dtype=float)


class _Ticker:
    """A ``yfinance.Ticker`` that answers from the recording."""

    def __init__(self, symbol: str, mode: Mode) -> None:
        self._mode = mode
        self._data = RECORDED.get(symbol, {}) if mode == "recorded" else {}

    def _reach(self) -> None:
        if self._mode == "down":
            from curl_cffi.requests.exceptions import ConnectionError as Refused

            raise Refused("connection refused")
        if self._mode in ("garbage", "refusal"):
            raise YFException("the answer is not JSON")

    def history(self, **kwargs: Any) -> pd.DataFrame:
        self._reach()
        frame = _frame(self._data.get("hourly" if kwargs["interval"] == "1h" else "daily", []))
        if frame.empty:
            return frame
        days = pd.DatetimeIndex(frame.index).tz_localize(None)
        keep = pd.Series(True, index=frame.index)
        if kwargs.get("start"):
            keep &= days >= pd.Timestamp(kwargs["start"])
        if kwargs.get("end"):
            keep &= days < pd.Timestamp(kwargs["end"])
        return frame[keep]

    def get_splits(self, period: str = "max") -> pd.Series:
        self._reach()
        return _series(self._data.get("splits", []))

    def get_dividends(self, period: str = "max") -> pd.Series:
        self._reach()
        return _series(self._data.get("dividends", []))

    @property
    def info(self) -> dict[str, Any]:
        self._reach()
        return dict(self._data.get("info", {}))

    @property
    def calendar(self) -> dict[str, Any]:
        self._reach()
        found = dict(self._data.get("calendar", {}))
        if "Earnings Date" in found:
            found["Earnings Date"] = [date.fromisoformat(d) for d in found["Earnings Date"]]
        return found


def make(mode: Mode) -> DataSource:
    return YahooDataSource(
        max_retries=0,
        retry_backoff_seconds=0.0,
        min_request_interval_seconds=0.0,
        ticker_factory=lambda symbol: _Ticker(symbol, mode),
        now=lambda: datetime(2026, 12, 28, 21, 0, tzinfo=UTC),
        sleep=lambda seconds: None,
    )
