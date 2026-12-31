"""One rule for paged vendor lists: read to the end, never for ever, and an
error when rows are left. No network."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import pytest

from stonks.ingest.sources import eodhd_calendar, eodhd_options, eodhd_reference
from stonks.ingest.sources.base import DataSourceError
from stonks.ingest.sources.eodhd_calendar import PAGE_LIMIT

DAY = date(2025, 3, 1)


class _Endless:
    """The same full page again and again, whatever the offset."""

    def __init__(self, payload: Any) -> None:
        self.payload = payload
        self.requests = 0

    def __call__(self, path: str, params: Any = None) -> Any:
        self.requests += 1
        assert self.requests < 50, "the list is read for ever"
        return self.payload


def test_a_list_that_repeats_its_page_is_an_error_not_an_endless_read():
    rates = _Endless(
        {"data": [{"date": "2024-01-02", "tenor": "1M", "rate": 5.5}], "links": {"next": "x"}}
    )
    with pytest.raises(DataSourceError, match="repeats"):
        eodhd_reference.fetch_treasury(rates, "par_nominal", 2024)
    dividends = _Endless(
        {"data": [{"date": "2025-03-01", "symbol": f"S{i}.US"} for i in range(PAGE_LIMIT)]}
    )
    with pytest.raises(DataSourceError, match="repeats"):
        eodhd_calendar.fetch_dividends(dividends, DAY, DAY, None)


def _events(per_day: int):
    """An economic calendar that gives out the first two pages of a request."""

    def get(path: str, params: dict[str, str]) -> list[dict[str, str]]:
        lo, hi = date.fromisoformat(params["from"]), date.fromisoformat(params["to"])
        rows = [
            {"type": f"E{i}", "country": "US", "date": f"{lo + timedelta(days=d)} 12:30:00"}
            for d in range((hi - lo).days + 1)
            for i in range(per_day)
        ]
        offset = int(params["offset"])
        assert offset <= eodhd_calendar.ECONOMIC_MAX_OFFSET
        return rows[offset : offset + int(params["limit"])]

    return get


def test_a_week_with_more_events_than_the_pages_hold_is_asked_for_in_parts():
    rows = eodhd_calendar.fetch_economic(_events(700), DAY, DAY + timedelta(days=6), None)
    assert len({(r.event_type, r.event_time) for r in rows}) == 7 * 700


def test_a_day_with_more_events_than_the_pages_hold_is_an_error():
    with pytest.raises(DataSourceError, match="not read"):
        eodhd_calendar.fetch_economic(_events(2500), DAY, DAY, None)


def test_identifiers_without_a_total_say_so():
    page = eodhd_reference.fetch_identifiers(
        lambda path, params: {"data": [{"symbol": "AAPL.US", "isin": "US0378331005"}]},
        "US",
        offset=0,
    )
    assert page.size == 1 and page.total is None


def test_option_pages_without_paging_fields_go_on_until_a_short_page():
    def quote(strike: int) -> dict[str, Any]:
        return {
            "attributes": {
                "contract": f"AAPL250117C{strike * 1000:08d}",
                "type": "call",
                "exp_date": "2025-01-17",
                "strike": strike,
                "tradetime": "2025-01-02",
            }
        }

    def get(url: str, params: dict[str, str]) -> dict[str, Any]:
        offset = int(params["page[offset]"])
        return {"data": [quote(1 + i) for i in range(offset, min(offset + 1000, 1500))]}

    rows = list(eodhd_options.fetch_option_quotes(get, "https://x", "AAPL.US"))
    assert len(rows) == 1500
