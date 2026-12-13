"""The books history of a portfolio (REQ-BOOKS-AUD-1): flows, corrections,
tax settings, lot picks, imports and undos with actor, time and values."""

from __future__ import annotations

from stonks.accounts.audit import AuditLog
from stonks.store.state import SqliteState
from tests.integration.app.multiuser.test_cash_flows_api import _book, _flow, _reverse


def _history(client, pid, headers, **params):
    return client.get(f"/api/portfolios/{pid}/books-history", params=params, headers=headers)


def _values(entry):
    return {c["field"]: (c["old"], c["new"]) for c in entry["changes"]}


def test_every_books_change_is_listed_with_who_when_and_the_values(client, people, settings):
    alice = people["alice"]
    h = alice["headers"]
    pid = _book(settings, alice["id"])
    other = _book(settings, alice["id"], name="Other book")
    flow = _flow(client, pid, h, kind="deposit", amount=5_000).json()
    assert _reverse(client, pid, h, flow["id"]).status_code == 201
    r = client.put(
        "/api/tax/settings",
        params={"portfolio_id": pid},
        json={"lot_method": "specific"},
        headers=h,
    )
    assert r.status_code == 200, r.text
    assert _flow(client, other, h, kind="deposit", amount=7).status_code == 201
    actor = f"user:{alice['id']}"
    with SqliteState(settings.state.path) as state, state.transaction():
        log = AuditLog(state)
        log.record(
            actor, "statement.import", "statement_import", "imp_1",
            portfolio_id=pid, details={"rows_added": 3, "filename": "a.csv"},
        )  # fmt: skip
        log.record(
            actor, "statement.undo", "statement_import", "imp_1",
            portfolio_id=pid, details={"rows_removed": 3},
        )  # fmt: skip
        log.record(
            actor, "statement.map_symbol", "statement_symbol", "AAPL",
            details={"ticker": "AAPL.US", "rows": 2, "portfolios": [pid]},
        )  # fmt: skip
        log.record(
            actor, "tax_lot_picks.set", "fill", "9", portfolio_id=pid,
            details={"old": [], "new": [{"buy_fill_id": 3, "quantity": 5.0}]},
        )  # fmt: skip
        log.record(actor, "subscription.mode", "subscription", "s", portfolio_id=pid)

    page = _history(client, pid, h).json()
    assert [e["action"] for e in page["items"]] == [
        "tax_lot_picks.set",
        "statement.map_symbol",
        "statement.undo",
        "statement.import",
        "tax_settings.update",
        "cash_flow.reversal",
        "cash_flow.deposit",
    ]
    assert page["total"] == 7
    assert all(e["at"] and e["actor_name"].lower() == "alice" for e in page["items"])
    picks, symbol, _, imported, tax, reversal, deposit = page["items"]
    assert _values(picks) == {"picks": (None, "buy_fill_id 3, quantity 5.0")}
    assert "portfolios" not in _values(symbol)
    assert _values(imported)["rows_added"] == (None, "3")
    assert _values(tax) == {"lot_method": ("fifo", "specific")}
    assert f"id {flow['id']}" in _values(reversal)["reverses"][1]
    assert _values(deposit)["amount"] == (None, "5000.0")

    second = _history(client, pid, h, limit=2, offset=5).json()
    assert [e["action"] for e in second["items"]] == ["cash_flow.reversal", "cash_flow.deposit"]


def test_only_the_owner_reads_it(client, people, settings):
    pid = _book(settings, people["alice"]["id"])
    for who in ("bob", "ada"):
        assert _history(client, pid, people[who]["headers"]).status_code == 404
    assert client.get(f"/api/portfolios/{pid}/books-history").status_code == 401
