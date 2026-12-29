"""SEC EDGAR on its recorded pages."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from typing import Any

from stonks.ingest.sources.base import DataSource
from stonks.ingest.sources.edgar import EdgarDataSource
from tests.contract.sources.kit import Mode, Web
from tests.unit.test_edgar_source import AGENT, FIX, ROUTES

_WINDOW = {"since": date(2026, 1, 1), "until": date(2026, 12, 31)}
ARGS = {
    "fetch_filings": _WINDOW,
    "fetch_insider_filings": _WINDOW,
    "fetch_institutional_holdings": _WINDOW,
}


def _recorded(url: str, params: Mapping[str, str]) -> Any:
    name = ROUTES.get(url)
    return None if name is None else (FIX / name).read_bytes()


def _empty(url: str, params: Mapping[str, str]) -> Any:
    """The company exists and has filed nothing."""
    if url.endswith("company_tickers.json"):
        return _recorded(url, params)
    if "/companyfacts/" in url:
        return {"cik": 320193, "entityName": "Apple Inc.", "facts": {}}
    columns = (
        "accessionNumber filingDate reportDate acceptanceDateTime form items primaryDocument "
        "primaryDocDescription"
    )
    recent = {name: [] for name in columns.split()}
    return {"cik": "320193", "name": "Apple Inc.", "filings": {"recent": recent, "files": []}}


def make(mode: Mode) -> DataSource:
    return EdgarDataSource(
        user_agent=AGENT,
        session=Web(mode, _recorded, _empty),
        max_retries=0,
        retry_backoff_seconds=0.0,
        sleep=lambda seconds: None,
    )
