"""Deposits and withdrawals through the API (roadmap 20.5): they move a
simulated book's cash, and a deposit never shows as return."""

from __future__ import annotations

import csv
import io
from datetime import date

import pandas as pd
import pytest

from stonks.accounts import PortfolioRepository, Role, Scope
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState


def _book(settings, user_id: str, kind: str = "simulated", name: str | None = None) -> str:
    with SqliteState(settings.state.path) as state:
        return (
            PortfolioRepository(state)
            .create(
                Scope(user_id=user_id, role=Role.TRADER),
                name=name or f"Book {kind}",
                kind=kind,  # type: ignore[arg-type]
                initial_cash=10_000.0,
            )
            .id
        )


def _flow(client, pid, headers, **body):
    return client.post(f"/api/portfolios/{pid}/cash-flows", json=body, headers=headers)


def test_a_deposit_mid_period_is_not_return(client, people, settings):
    alice = people["alice"]
    pid = _book(settings, alice["id"])
    h = alice["headers"]
    first = _flow(client, pid, h, kind="deposit", amount=5_000, flow_date="2026-03-02")
    assert first.status_code == 201, first.text
    second = _flow(client, pid, h, kind="deposit", amount=5_000, flow_date="2026-03-16")
    assert second.status_code == 201
    listed = client.get(f"/api/portfolios/{pid}/cash-flows", headers=h).json()
    assert [f["amount"] for f in listed["items"]] == [5_000, 5_000]
    assert all(f["source"] == "manual" for f in listed["items"])

    pnl = client.get("/api/pnl", params={"portfolio_id": pid}, headers=h).json()
    values = [r["total_value"] for r in pnl["rows"]]
    assert values == [15_000, 20_000]
    assert pnl["rows"][-1]["cumulative_return"] == pytest.approx(1 / 3)  # plain change
    assert pnl["twr"] == pytest.approx(0.0) and pnl["net_flows"] == 5_000
    assert pnl["mwr"] == pytest.approx(0.0, abs=1e-9)

    insights = client.get("/api/insights", params={"portfolio_id": pid}, headers=h).json()
    inception = next(r for r in insights["pnl"] if r["period"] == "inception")
    assert inception["change"] == 5_000 and inception["twr"] == pytest.approx(0.0)
    assert inception["gain"] == 0 and inception["net_flows"] == 5_000
    assert insights["net_flows"] == 5_000
    assert insights["cash"] == 20_000
    # the monthly heatmap is time weighted too: March made nothing (13.7)
    [march] = insights["monthly_returns"]
    assert march["month"] == "2026-03" and march["value"] == pytest.approx(0.0)
    # every figure says its method and its dates (REQ-BOOKS-PNL-10)
    assert (march["method"], march["start_day"], march["end_day"]) == (
        "TWR",
        "2026-03-02",
        "2026-03-16",
    )
    for body in (pnl, insights):
        assert [f["label"] for f in body["returns"]] == [
            "TWR 2026-03-02 to 2026-03-16",
            "MWR 2026-03-02 to 2026-03-16",
        ]
        assert not any(f["annualized"] for f in body["returns"])
    assert inception["twr_label"] == "TWR 2026-03-02 to 2026-03-16"


def test_a_deposit_is_no_gain_on_the_day_it_lands(client, people, settings):
    """U-04: 15,000 on Monday, 500 more on Tuesday, no trade: made 0 on every
    page, where it used to say +500 in green."""
    alice = people["alice"]
    pid = _book(settings, alice["id"])
    h = alice["headers"]
    for amount, day in ((5_000, "2026-03-02"), (500, "2026-03-03")):
        r = _flow(client, pid, h, kind="deposit", amount=amount, flow_date=day)
        assert r.status_code == 201, r.text
    day = client.get("/api/pnl", params={"portfolio_id": pid}, headers=h).json()["day_change"]
    assert (day["value"], day["change"], day["change_pct"], day["net_flows"]) == (15_500, 0, 0, 500)
    insights = client.get("/api/insights", params={"portfolio_id": pid}, headers=h).json()
    assert insights["day_change"] == day
    one_d = next(r for r in insights["pnl"] if r["period"] == "1d")
    assert (one_d["gain"], one_d["change"], one_d["net_flows"]) == (0, 500, 500)
    books = client.get("/api/portfolios", headers=h).json()
    listed = next(b for b in books["items"] if b["id"] == pid)
    assert listed["day_change_pct"] == 0


def test_withdrawals_and_refusals(client, people, settings):
    alice, bob, vic = people["alice"], people["bob"], people["vic"]
    pid = _book(settings, alice["id"])
    h = alice["headers"]
    too_much = _flow(client, pid, h, kind="withdrawal", amount=50_000, flow_date="2026-03-02")
    assert too_much.status_code == 409
    ok = _flow(client, pid, h, kind="withdrawal", amount=1_000, flow_date="2026-03-02")
    assert ok.status_code == 201
    before = _flow(client, pid, h, kind="deposit", amount=1, flow_date="2026-03-01")
    assert before.status_code == 409  # earlier than the latest snapshot
    future = _flow(client, pid, h, kind="deposit", amount=1, flow_date="2999-01-01")
    assert future.status_code == 409
    assert _flow(client, pid, h, kind="deposit", amount=-5).status_code == 422
    for who in (bob, people["ada"]):
        assert _flow(client, pid, who["headers"], kind="deposit", amount=1).status_code == 404
        r = client.get(f"/api/portfolios/{pid}/cash-flows", headers=who["headers"])
        assert r.status_code == 404
    assert _flow(client, pid, vic["headers"], kind="deposit", amount=1).status_code == 403
    broker = _book(settings, alice["id"], kind="broker")
    assert _flow(client, broker, h, kind="deposit", amount=1).status_code == 409


def test_a_book_written_while_the_flow_is_checked_is_a_conflict(
    client, people, settings, monkeypatch
):
    # review 2026-09-27: another write lands between the read and the write
    import stonks.app.cash_flows as cash_flows

    alice = people["alice"]
    pid = _book(settings, alice["id"])
    real = cash_flows.load_prices

    def racing(*args, **kw):
        with SqliteState(settings.state.path) as state:
            state.execute(
                "INSERT INTO portfolio_snapshots (tick_id, as_of, taken_at, cash,"
                " positions_json, total_value, portfolio_id) VALUES"
                " (NULL, '2026-03-02', '2026-03-02T20:00:00', 9000, '{}', 9000, ?)",
                [pid],
            )
        return real(*args, **kw)

    monkeypatch.setattr(cash_flows, "load_prices", racing)
    r = _flow(client, pid, alice["headers"], kind="deposit", amount=5_000, flow_date="2026-03-02")
    assert r.status_code == 409


def _reverse(client, pid, headers, flow_id, **body):
    return client.post(
        f"/api/portfolios/{pid}/cash-flows/{flow_id}/reverse", json=body, headers=headers
    )


def test_a_mistaken_flow_is_reversed_by_a_linked_entry(client, people, settings):
    # REQ-BOOKS-CF-7
    alice = people["alice"]
    h = alice["headers"]
    pid = _book(settings, alice["id"])
    wrong = _flow(client, pid, h, kind="deposit", amount=5_000, note="typo").json()
    made = _reverse(client, pid, h, wrong["id"], note="meant 500")
    assert made.status_code == 201, made.text
    entry = made.json()
    assert entry["kind"] == "withdrawal" and entry["amount"] == 5_000
    assert entry["reverses_id"] == wrong["id"] and entry["note"] == "meant 500"

    # the first row stays exactly as it was recorded, and says it is corrected
    first, second = client.get(f"/api/portfolios/{pid}/cash-flows", headers=h).json()["items"]
    assert first == {**wrong, "reversed_by": entry["id"]}
    assert second["reverses_id"] == wrong["id"]
    insights = client.get("/api/insights", params={"portfolio_id": pid}, headers=h).json()
    assert insights["cash"] == 10_000

    with SqliteState(settings.state.path) as state:
        [row] = state.sql("SELECT * FROM audit_log WHERE action = 'cash_flow.reversal'")
    assert row["actor"] == f"user:{alice['id']}" and row["portfolio_id"] == pid
    assert f'"id": {wrong["id"]}' in row["details_json"]


def test_what_cannot_be_reversed(client, people, settings):
    alice, bob, vic = people["alice"], people["bob"], people["vic"]
    h = alice["headers"]
    pid = _book(settings, alice["id"])
    flow = _flow(client, pid, h, kind="deposit", amount=5_000).json()
    assert _reverse(client, pid, h, flow["id"] + 99).status_code == 404
    assert _reverse(client, pid, bob["headers"], flow["id"]).status_code == 404
    assert _reverse(client, pid, vic["headers"], flow["id"]).status_code == 403
    # another of your own books does not hold it
    other = _book(settings, alice["id"], name="Other book")
    assert _reverse(client, other, h, flow["id"]).status_code == 404

    entry = _reverse(client, pid, h, flow["id"]).json()
    assert _reverse(client, pid, h, flow["id"]).status_code == 409  # once only
    assert _reverse(client, pid, h, entry["id"]).status_code == 409  # not a correction


def test_a_deposit_already_spent_cannot_be_taken_back(client, people, settings):
    h = people["alice"]["headers"]
    pid = _book(settings, people["alice"]["id"])
    flow = _flow(client, pid, h, kind="deposit", amount=5_000).json()
    assert _flow(client, pid, h, kind="withdrawal", amount=12_000).status_code == 201
    assert _reverse(client, pid, h, flow["id"]).status_code == 409


# ---- another currency and the CSV files (REQ-BOOKS-CF-8, REQ-PORT-PNL-20) -----------


def _eur_rate(settings) -> None:
    with DuckDBLake(settings.lake.path) as lake:
        lake.migrate()
        lake.upsert_fx_rates(
            pd.DataFrame(
                [
                    {
                        "base_currency": "EUR",
                        "quote_currency": "USD",
                        "observation_date": date(2026, 3, 1),
                        "rate": 1.25,
                        "source": "fake",
                    }
                ]
            )
        )


def test_a_deposit_in_another_currency_keeps_the_rate_used(client, people, settings):
    alice = people["alice"]
    pid = _book(settings, alice["id"])
    h = alice["headers"]
    _eur_rate(settings)
    r = _flow(client, pid, h, kind="deposit", amount=1_000, currency="EUR", flow_date="2026-03-02")
    assert r.status_code == 201, r.text
    want = {
        "amount": 1_250.0,
        "currency": "USD",
        "original_amount": 1_000.0,
        "original_currency": "EUR",
        "fx_rate": 1.25,
    }
    assert {k: r.json()[k] for k in want} == want
    with SqliteState(settings.state.path) as state:
        (row,) = state.sql("SELECT * FROM portfolio_cash_flows WHERE portfolio_id = ?", [pid])
        assert (row["fx_rate"], row["original_amount"], row["amount"]) == (1.25, 1_000, 1_250)
    (listed,) = client.get(f"/api/portfolios/{pid}/cash-flows", headers=h).json()["items"]
    assert {k: listed[k] for k in want} == want
    # the cash moved in the base currency, and it is still not a return
    insights = client.get("/api/insights", params={"portfolio_id": pid}, headers=h).json()
    assert insights["cash"] == 11_250 and insights["net_flows"] == 0
    out = _flow(
        client, pid, h, kind="withdrawal", amount=10_000, currency="EUR", flow_date="2026-03-03"
    )
    assert out.status_code == 409  # 12,500 USD is more than the cash

    same = _flow(client, pid, h, kind="deposit", amount=5, currency="USD", flow_date="2026-03-03")
    assert same.json()["fx_rate"] is None and same.json()["original_amount"] is None


def test_a_currency_with_no_stored_rate_is_refused_and_writes_nothing(client, people, settings):
    alice = people["alice"]
    pid = _book(settings, alice["id"])
    h = alice["headers"]
    r = _flow(client, pid, h, kind="deposit", amount=1, currency="CHF", flow_date="2026-03-02")
    assert r.status_code == 409 and "CHF to USD" in r.json()["detail"]
    assert client.get(f"/api/portfolios/{pid}/cash-flows", headers=h).json()["total"] == 0
    assert _flow(client, pid, h, kind="deposit", amount=1, currency="eur").status_code == 422


def test_pnl_positions_and_cash_flows_download_as_csv(client, people, settings):
    alice, bob = people["alice"], people["bob"]
    pid = _book(settings, alice["id"])
    h = alice["headers"]
    _eur_rate(settings)
    body = {"kind": "deposit", "flow_date": "2026-03-02", "note": "=cmd()"}
    assert _flow(client, pid, h, amount=100, currency="EUR", **body).status_code == 201

    def rows(kind: str) -> list[dict[str, str]]:
        got = client.get(f"/api/exports/{kind}", params={"portfolio_id": pid}, headers=h)
        assert got.status_code == 200, got.text
        assert f"stonks-{kind}-{pid}-" in got.headers["content-disposition"]
        other = client.get(
            f"/api/exports/{kind}", params={"portfolio_id": pid}, headers=bob["headers"]
        )
        assert other.status_code == 404
        return list(csv.DictReader(io.StringIO(got.text)))

    (flow,) = rows("cash-flows")
    assert (flow["flow_date"], flow["amount"], flow["currency"]) == ("2026-03-02", "125.0", "USD")
    assert (flow["original_amount"], flow["original_currency"]) == ("100.0", "EUR")
    assert flow["note"] == "'=cmd()"  # no spreadsheet formula
    (day,) = rows("pnl")
    assert (day["day"], day["currency"]) == ("2026-03-02", "USD")
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO portfolio_snapshots (tick_id, as_of, taken_at, cash, positions_json,"
            " total_value, portfolio_id) VALUES (NULL, '2026-03-04', '2026-03-04T20:00:00+00:00',"
            " 9000, '{\"UP.US\": 3}', 9000, ?)",
            [pid],
        )
    held, cash = rows("positions")
    assert (held["as_of"], held["kind"], held["ticker"]) == ("2026-03-04", "position", "UP.US")
    assert held["quantity"] == "3.0" and held["currency"] == "USD"
    assert date.fromisoformat(held["price_date"])
    assert (cash["kind"], cash["market_value"], cash["currency"]) == ("cash", "9000.0", "USD")
