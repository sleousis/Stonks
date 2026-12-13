"""Deposits and withdrawals through the API (roadmap 20.5): they move a
simulated book's cash, and a deposit never shows as return."""

from __future__ import annotations

import pytest

from stonks.accounts import PortfolioRepository, Role, Scope
from stonks.store.state import SqliteState


def _book(settings, user_id: str, kind: str = "simulated") -> str:
    with SqliteState(settings.state.path) as state:
        return (
            PortfolioRepository(state)
            .create(
                Scope(user_id=user_id, role=Role.TRADER),
                name=f"Book {kind}",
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
    other = _book(settings, alice["id"])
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
