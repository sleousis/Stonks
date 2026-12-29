"""A company's accounts from its SEC filings over HTTP (REQ-LEAD-HIST-12): a
viewer reads them, every figure names its filing, and a past day answers
with what was filed by then."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pandas as pd

from stonks.store.lake import DuckDBLake

URL = "/api/market/instruments/UP.US/filed-accounts"


def _fact(end: date, filed: date, value: float) -> dict:
    return {
        "ticker": "UP.US",
        "issuer_cik": "0000000001",
        "line_item": "revenue",
        "concept": "us-gaap:Revenues",
        "unit": "USD",
        "period_start": date(end.year, 1, 1),
        "period_end": end,
        "form": "10-K" if end.month == 12 else "10-Q",
        "accession_number": f"0000000001-{filed:%y}-{end.month:06d}",
        "filing_date": filed,
        "known_at": datetime(filed.year, filed.month, filed.day, 16),
        "known_at_basis": "acceptance",
        "value": value,
        "source": "edgar",
    }


def test_an_empty_answer_says_why(client, people):
    vic = people["vic"]["headers"]
    got = client.get(URL, headers=vic)
    assert got.status_code == 200, got.text
    body = got.json()
    assert body["missing"] == "not_stored" and body["note"]
    assert body["trailing_year"] is None and body["quarters"] == []
    ahead = (datetime.now(UTC).date() + timedelta(days=2)).isoformat()
    assert client.get(URL, params={"as_of": ahead}, headers=vic).status_code == 422
    assert client.get(URL.replace("UP", "NOPE"), headers=vic).status_code == 404
    assert client.get(URL).status_code == 401


def test_the_last_twelve_months_as_filed_by_a_day(client, people, settings):
    rows = [
        _fact(date(2023, 9, 30), date(2023, 11, 1), 70.0),
        _fact(date(2023, 12, 31), date(2024, 2, 20), 100.0),
    ]
    with DuckDBLake(settings.lake.path) as lake:
        lake.upsert_filed_facts(pd.DataFrame(rows))
    vic = people["vic"]["headers"]
    now = client.get(URL, headers=vic).json()
    assert now["currency"] == "USD" and now["missing"] is None
    year = now["trailing_year"]
    assert (year["period_end"], year["filing_date"]) == ("2023-12-31", "2024-02-20")
    assert year["figures"]["revenue"] == {
        "value": 100.0,
        "currency": "USD",
        "filings": ["0000000001-24-000012"],
        "worked_out": False,
    }
    quarter = now["quarters"][0]["figures"]["revenue"]
    assert (quarter["value"], quarter["worked_out"]) == (30.0, True)
    assert quarter["filings"] == ["0000000001-24-000012", "0000000001-23-000009"]
    assert {f["accession_number"] for f in now["filings"]} == set(quarter["filings"])
    assert all(f["url"].startswith("https://www.sec.gov/") for f in now["filings"])

    then = client.get(URL, params={"as_of": "2024-02-19"}, headers=vic).json()
    assert then["trailing_year"] is None and then["quarters"] == [] and then["years"] == []
    before = client.get(URL, params={"as_of": "2023-01-05"}, headers=vic).json()
    assert before["missing"] == "not_known_then"
