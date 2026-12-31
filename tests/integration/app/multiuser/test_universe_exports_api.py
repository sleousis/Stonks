"""REQ-UNIV-SET-21: a universe's members on a date and its membership spans
as CSV files, with cells a spreadsheet cannot run."""

from __future__ import annotations

import csv
import io

import pytest

from stonks.store.lake import DuckDBLake


def _rows(res) -> list[list[str]]:
    assert res.status_code == 200, res.text
    return list(csv.reader(io.StringIO(res.content.decode("utf-8-sig"))))


@pytest.fixture
def universe(app, client, people, settings) -> str:
    """Alice's private universe with two spans. Nothing queued runs."""
    app.state.services.runner.set_start_gate(lambda kind, owner: False)
    alice = people["alice"]["headers"]
    body = {"id": "mine", "kind": "list", "spec": {"tickers": ["UP.US", "FLAT.US"]}}
    made = client.post("/api/universes", json=body, headers=alice)
    assert made.status_code == 201, made.text
    with DuckDBLake(settings.lake.path) as lake:
        lake.con.execute("UPDATE instruments SET name = '=HYPERLINK(1)' WHERE id = 'UP.US'")
        lake.con.execute(
            "INSERT INTO universe_membership (universe_id, ticker, start_date, end_date) VALUES"
            " ('mine', 'UP.US', DATE '2026-01-05', NULL),"
            " ('mine', 'FLAT.US', DATE '2026-01-05', DATE '2026-02-02')"
        )
    return "mine"


def test_members_on_a_date(client, people, universe):
    alice = people["alice"]["headers"]
    url = "/api/exports/universe-members"
    res = client.get(url, params={"universe_id": universe, "as_of": "2026-01-20"}, headers=alice)
    header, *rows = _rows(res)
    assert header == ["as_of", "ticker", "name", "exchange"]
    assert [r[:2] for r in rows] == [["2026-01-20", "FLAT.US"], ["2026-01-20", "UP.US"]]
    assert rows[1][2] == "'=HYPERLINK(1)"
    assert "mine-on-2026-01-20" in res.headers["content-disposition"]
    later = client.get(url, params={"universe_id": universe, "as_of": "2026-03-02"}, headers=alice)
    assert [r[1] for r in _rows(later)[1:]] == ["UP.US"]


def test_membership_spans(client, people, universe):
    res = client.get(
        "/api/exports/universe-history",
        params={"universe_id": universe},
        headers=people["alice"]["headers"],
    )
    header, *rows = _rows(res)
    assert header == ["ticker", "name", "exchange", "joined", "left"]
    spans = {r[0]: r[3:] for r in rows}
    assert spans["FLAT.US"] == ["2026-01-05", "2026-02-02"]
    assert spans["UP.US"] == ["2026-01-05", ""]


@pytest.mark.parametrize("kind", ["universe-members", "universe-history"])
def test_another_persons_private_universe_reads_as_missing(client, people, universe, kind):
    url = f"/api/exports/{kind}"
    bob = people["bob"]["headers"]
    assert client.get(url, params={"universe_id": universe}, headers=bob).status_code == 404
    assert client.get(url, params={"universe_id": "ghost"}, headers=bob).status_code == 404
    assert client.get(url, params={"universe_id": universe}).status_code == 401
