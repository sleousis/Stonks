"""GET /api/market/listings: an exchange's names on a past day
(REQ-DATA-UNI-8)."""

from __future__ import annotations

from datetime import date

import pytest

from stonks.store.lake import DuckDBLake


@pytest.fixture
def delisted(settings, seeded) -> None:
    with DuckDBLake(settings.lake.path) as lake:
        lake.con.execute(
            "INSERT INTO instruments (id, exchange, ipo_date, delisted_date, is_delisted)"
            " VALUES ('DEAD.US', 'NYSE', ?, ?, true), ('LATER.US', 'NYSE', ?, NULL, false)",
            [date(2000, 1, 3), date(2020, 2, 3), date(2024, 1, 2)],
        )


def test_a_past_day_lists_the_names_that_died_since(client, delisted):
    out = client.get(
        "/api/market/listings", params={"exchange": "NYSE", "as_of": "2019-01-02"}
    ).json()
    assert out["total"] == 1
    assert out["items"][0]["id"] == "DEAD.US"
    assert out["items"][0]["listed_from"] == "2000-01-03"
    assert out["items"][0]["listed_until"] == "2020-02-03"


def test_the_day_is_required_and_the_list_is_paged(client, delisted):
    assert client.get("/api/market/listings").status_code == 422
    page = client.get("/api/market/listings", params={"as_of": "2026-01-05", "limit": 1}).json()
    assert len(page["items"]) == 1
    assert page["total"] > 1
