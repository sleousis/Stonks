"""The company routes over HTTP (REQ-UNIV-MKT-14): a viewer reads them, a
past day answers with what was known then, and a bad day is refused."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pandas as pd
import pytest

from stonks.store.lake import DuckDBLake

PARTS = ("statements", "insiders", "analysts", "holders")


@pytest.mark.parametrize("part", PARTS)
def test_a_viewer_reads_each_part_and_nothing_stored_says_so(client, people, part):
    vic = people["vic"]["headers"]
    got = client.get(f"/api/market/instruments/UP.US/{part}", headers=vic)
    assert got.status_code == 200, got.text
    body = got.json()
    assert body["missing"] == "not_stored" and body["note"]
    assert body["as_of"] == datetime.now(UTC).date().isoformat()
    assert client.get(f"/api/market/instruments/NOPE.US/{part}", headers=vic).status_code == 404
    ahead = (datetime.now(UTC).date() + timedelta(days=2)).isoformat()
    refused = client.get(
        f"/api/market/instruments/UP.US/{part}", params={"as_of": ahead}, headers=vic
    )
    assert refused.status_code == 422
    assert client.get(f"/api/market/instruments/UP.US/{part}").status_code == 401


def test_a_past_day_leaves_a_later_restatement_out(client, people, settings):
    row = {
        "ticker": "UP.US",
        "period_end": date(2024, 12, 31),
        "frequency": "A",
        "filing_date": date(2025, 2, 10),
        "currency": "USD",
    }
    with DuckDBLake(settings.lake.path) as lake:
        for revenue, seen in ((100.0, datetime(2025, 2, 11)), (80.0, datetime(2025, 9, 1))):
            lake.upsert_income_statement(pd.DataFrame([{**row, "revenue": revenue}]), known_at=seen)
    vic = people["vic"]["headers"]
    url = "/api/market/instruments/UP.US/statements"
    now = client.get(url, headers=vic).json()
    assert now["periods"][0]["values"] == {"revenue": 80.0}
    then = client.get(url, params={"as_of": "2025-06-30"}, headers=vic).json()
    assert then["periods"][0]["values"] == {"revenue": 100.0}
    assert then["periods"][0]["sources"][0]["source"] == "vendor"
