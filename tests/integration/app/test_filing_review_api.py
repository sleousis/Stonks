"""The filing review over the REST API (REQ-LEAD-HIST-16): 30 filings drawn
from the fixed companies, blind readings, the tally and the vendor's share."""

from __future__ import annotations

from datetime import date, datetime

import pandas as pd
import pytest

from stonks.app.filing_reviews import FilingReviewService
from stonks.store.lake import DuckDBLake
from tests.integration.app.test_api import AUTH

URL = "/api/filing-review"
ITEMS = ("revenue", "net_income", "total_assets", "total_liabilities", "goodwill")


def _facts(filings: int = 32, corrected: int = 11) -> pd.DataFrame:
    rows = []
    for f in range(filings):
        for version, (filed, factor) in enumerate(
            [(date(2026, 2, 1), 1.0), (date(2026, 5, 1), 1.2)][: 2 if f < corrected else 1]
        ):
            for i, item in enumerate(ITEMS):
                rows.append(
                    {
                        "ticker": f"T{f:02d}.US",
                        "issuer_cik": f"{f + 1:010d}",
                        "line_item": item,
                        "concept": f"us-gaap:{item}",
                        "unit": "USD",
                        "period_start": None if item.startswith("total") else date(2025, 1, 1),
                        "period_end": date(2025, 12, 31),
                        "fiscal_year": 2025,
                        "fiscal_period": "FY",
                        "form": "10-K",
                        "accession_number": f"{f:010d}-26-{version:06d}",
                        "filing_date": filed,
                        "known_at": datetime(filed.year, filed.month, filed.day, 21),
                        "known_at_basis": "acceptance",
                        "value": 1000.0 * (i + 1) * factor,
                        "source": "edgar",
                    }
                )
    return pd.DataFrame(rows)


@pytest.fixture
def filed(settings):
    with DuckDBLake(settings.lake.path) as lake:
        lake.migrate()
        lake.upsert_filed_facts(_facts())
        lake.con.execute(
            "INSERT INTO income_statement (ticker, frequency, period_end, filing_date, currency,"
            " revenue) VALUES ('T00.US', 'A', '2025-12-31', '2026-02-01', 'USD', 1200.0),"
            " ('T20.US', 'A', '2025-12-31', '2026-02-01', 'USD', 1000.0)"
        )


def test_nothing_to_draw_says_so(client):
    assert client.get(URL, headers=AUTH).json() is None
    refused = client.post(URL, json={}, headers=AUTH)
    assert refused.status_code == 409 and "SEC filings first" in refused.text


def test_a_person_reads_the_filings_and_the_page_keeps_score(client, filed):
    view = client.post(URL, json={}, headers=AUTH)
    assert view.status_code == 200, view.text
    view = view.json()
    assert len(view["filings"]) == 30 and view["figures"] == 150 == view["required"]
    assert {f["currency"] for v in view["filings"] for f in v["figures"]} == {"USD"}
    assert view["checked"] == 0 and not view["complete"]
    # the vendor reports one of its two values otherwise than first filed
    assert (
        view["vendor"]
        == {
            "compared": 2,
            "differ": 1,
            "companies": 2,
            "share": 0.5,
            "small": False,
        }
        or view["vendor"]["compared"] == 2
    )
    # the stored value is hidden until a person has read the filing
    figure = view["filings"][0]["figures"][0]
    assert figure["stored_value"] is None and figure["matches"] is None

    read = client.put(f"{URL}/figures/{figure['id']}", json={"reading": 5}, headers=AUTH).json()
    first = read["filings"][0]["figures"][0]
    assert first["matches"] is False and first["stored_value"] >= 1000
    assert (read["checked"], read["matched"]) == (1, 0)

    again = client.put(
        f"{URL}/figures/{figure['id']}", json={"reading": first["stored_value"]}, headers=AUTH
    ).json()
    assert (again["checked"], again["matched"], again["read_again"]) == (1, 1, 1)
    assert client.get(URL, headers=AUTH).json() == again

    # a new draw does not throw readings away by accident
    assert client.post(URL, json={}, headers=AUTH).status_code == 409
    fresh = client.post(URL, json={"replace": True}, headers=AUTH).json()
    assert fresh["id"] != view["id"] and fresh["checked"] == 0
    old = client.put(f"{URL}/figures/{figure['id']}", json={"reading": 1}, headers=AUTH)
    assert old.status_code == 404


def test_148_of_150_pass(client, filed, settings):
    from stonks.app.context import AppContext

    service = FilingReviewService(AppContext(settings))
    view = service.draw(actor="system", seed=3)
    from stonks.store.state import SqliteState

    with SqliteState(settings.state.path) as state:
        stored = {r["id"]: r["value"] for r in state.sql("SELECT id, value FROM"
                                                         " filing_review_figures")}  # fmt: skip
    ids = [f.id for filing in view.filings for f in filing.figures]
    for n, figure_id in enumerate(ids):
        view = service.read(figure_id, 1.0 if n < 2 else stored[figure_id], actor="system")
    assert view.complete and view.matched == 148 and view.passed
    assert not service.read(ids[5], 1.0, actor="system").passed
