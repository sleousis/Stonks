"""The period report (REQ-BOOKS-PNL-13), the benchmark beside a return
(PNL-11) and the dates of every input (X-12) over HTTP."""

from __future__ import annotations

import csv
import io

import pytest

from stonks.store.state import SqliteState
from tests.integration.app.multiuser.test_insights_api import _portfolio, _snapshot

Q = "/api/insights/period-report"


@pytest.fixture
def book(settings, people) -> str:
    """10 UP.US bought in February and 10 more in March, 10 sold in March."""
    path = settings.state.path
    pid = _portfolio(path, people["alice"]["id"], "Report book")
    _snapshot(path, pid, "2026-02-27", 9_000.0, '{"UP.US": 10}', 10_000.0)
    _snapshot(path, pid, "2026-03-16", 9_000.0, '{"UP.US": 10}', 9_500.0)
    _snapshot(path, pid, "2026-03-31", 10_000.0, '{"UP.US": 5}', 10_500.0)
    with SqliteState(path) as state:
        for i, (side, qty, price, day) in enumerate(
            [("buy", 10, 100.0, "2026-02-27"), ("sell", 5, 110.0, "2026-03-31")], start=1
        ):
            state.execute(
                "INSERT INTO orders (client_id, ticker, side, quantity, order_type, created_at,"
                " updated_at, portfolio_id, status)"
                " VALUES (?, 'UP.US', ?, ?, 'market', ?, ?, ?, 'filled')",
                [f"o{i}", side, qty, *[f"{day}T20:00:00+00:00"] * 2, pid],
            )
            state.execute(
                "INSERT INTO fills (order_client_id, ticker, quantity, price, fee,"
                " fee_currency, filled_at, portfolio_id)"
                " VALUES (?, 'UP.US', ?, ?, 1.0, 'USD', ?, ?)",
                [f"o{i}", qty, price, f"{day}T20:00:00+00:00", pid],
            )
    return pid


def _report(client, headers, pid, period="2026-03", **params):
    return client.get(Q, params={"portfolio_id": pid, "period": period, **params}, headers=headers)


def test_a_month_holds_every_figure_with_its_dates(client, people, book):
    h = people["alice"]["headers"]
    r = _report(client, h, book, benchmark="UP.US")
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["start"], body["end"], body["complete"]) == ("2026-03-01", "2026-03-31", True)
    assert (body["first_day"], body["last_day"]) == ("2026-02-27", "2026-03-31")
    assert [f["label"] for f in body["returns"]] == [
        "TWR 2026-02-27 to 2026-03-31",
        "MWR 2026-02-27 to 2026-03-31",
    ]
    assert body["returns"][0]["value"] == pytest.approx(0.05)
    assert body["benchmark"]["ticker"] == "UP.US" and body["benchmark"]["value"] > 0
    assert body["net_flows"] == 0 and body["dividends"] == 0
    # five sold 10 higher, less the sell fee and half the buy fee
    assert body["realised"] == pytest.approx(50.0 - 1.0 - 0.5)
    assert body["unrealised"] is not None and body["prices_as_of"]
    assert body["fees"] == pytest.approx(1.0)  # March's fee only
    assert body["largest_drawdown"] == pytest.approx(-0.05)
    assert (body["drawdown_peak_day"], body["drawdown_low_day"]) == ("2026-02-27", "2026-03-16")


def test_the_csv_says_what_each_figure_is(client, people, book):
    r = client.get(
        "/api/exports/period-report",
        params={"portfolio_id": book, "period": "2026-Q1", "benchmark": "UP.US"},
        headers=people["alice"]["headers"],
    )
    assert r.status_code == 200 and "period-report" in r.headers["content-disposition"]
    rows = {x["figure"]: x for x in csv.DictReader(io.StringIO(r.text))}
    assert rows["TWR"]["from"] == "2026-02-27" and rows["TWR"]["to"] == "2026-03-31"
    assert rows["MWR"]["basis"] == "not annualized"
    assert {"net_flows", "realised_pnl", "unrealised_pnl", "fees", "dividends"} <= set(rows)
    assert float(rows["fees"]["value"]) == pytest.approx(2.0)
    assert rows["benchmark UP.US"]["from"]


def test_gaps_are_named_never_guessed(client, people, book):
    h = people["alice"]["headers"]
    body = _report(client, h, book, "2025", benchmark="NOPE.US").json()
    assert body["returns"] == [] and body["benchmark"] is None and body["net_flows"] == 0
    assert any("Not enough history" in n for n in body["notes"])
    body = _report(client, h, book, benchmark="NOPE.US").json()
    assert body["benchmark"] is None and any("NOPE.US" in n for n in body["notes"])


def test_an_open_position_with_no_close_is_named(client, people, settings, book):
    """REQ-BOOKS-ST-2: the report says which positions a figure leaves out."""
    with SqliteState(settings.state.path) as state:
        state.execute("UPDATE orders SET ticker = 'GONE.US' WHERE portfolio_id = ?", [book])
        state.execute("UPDATE fills SET ticker = 'GONE.US' WHERE portfolio_id = ?", [book])
    body = _report(client, people["alice"]["headers"], book).json()
    assert body["unpriced"] == ["GONE.US"]
    assert any(n.startswith("GONE.US: no close") for n in body["notes"])
    assert body["fx_stale_day"] is None  # one currency


def test_refusals(client, people, book):
    h = people["alice"]["headers"]
    for bad in ("2026-13", "march", "2026-Q5"):
        assert _report(client, h, book, bad).status_code == 422
    assert _report(client, h, book, "2199").status_code == 422  # not started yet
    for who in ("bob", "ada"):
        assert _report(client, people[who]["headers"], book).status_code == 404


def test_each_period_return_stands_beside_the_benchmark(client, people, book):
    body = client.get(
        "/api/insights",
        params={"portfolio_id": book, "benchmark": "UP.US"},
        headers=people["alice"]["headers"],
    ).json()
    assert body["benchmark"] == "UP.US"
    inception = next(p for p in body["pnl"] if p["period"] == "inception")
    assert inception["twr_label"] == "TWR 2026-02-27 to 2026-03-31"
    assert inception["benchmark_return"] > 0
    assert inception["benchmark_start_day"] <= "2026-02-27"
    assert inception["benchmark_end_day"] <= "2026-03-31"


def test_the_daily_export_labels_its_return(client, people, book):
    text = client.get(
        "/api/exports/pnl",
        params={"portfolio_id": book},
        headers=people["alice"]["headers"],
    ).text
    rows = list(csv.DictReader(io.StringIO(text)))
    assert rows[0]["twr_not_annualized"] == ""
    assert float(rows[-1]["twr_not_annualized"]) == pytest.approx(0.05)
    assert (rows[-1]["twr_from"], rows[-1]["twr_to"]) == ("2026-02-27", "2026-03-31")


def test_the_portfolio_list_labels_its_return(client, people, book):
    items = client.get("/api/portfolios", headers=people["alice"]["headers"]).json()["items"]
    mine = next(p for p in items if p["id"] == book)
    assert mine["total_return_label"] == "TWR 2026-02-27 to 2026-03-31"
