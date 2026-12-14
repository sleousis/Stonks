"""A book that holds options, over the API: the portfolio's summed Greeks
(REQ-ADV-OPTRISK-5), and premiums in the cost basis, the tax files and the
journal export after an assignment (REQ-ADV-OPTLIVE-19). Hermetic: fills are
written by hand, chains are synthetic."""

from __future__ import annotations

import csv
import io
import json
from datetime import date

import pytest
from fastapi.testclient import TestClient

from stonks.accounts import PortfolioRepository, Role, Scope
from stonks.api import create_app
from stonks.app.pnl_agreement import PnlAgreementService
from stonks.options.live.events import OptionEvent, book_events
from stonks.options.store import OptionStore
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState
from tests.integration.app.test_api import AUTH, LOOPBACK
from tests.integration.app.test_api_options import LAST, seed_option_lake

PID = "pf_options"
Q = {"portfolio_id": PID}


@pytest.fixture
def client(settings, seeded, fake_source):
    settings.api.allowed_hosts = ["testserver"]
    seed_option_lake(settings.lake.path)
    with SqliteState(settings.state.path) as state:
        owner = state.sql("SELECT owner_id FROM portfolios WHERE id = 'pf_default'")[0][0]
        made = PortfolioRepository(state).create(
            Scope(user_id=owner, role=Role.ADMIN), name="Options"
        )
        state.execute("UPDATE portfolios SET id = ? WHERE id = ?", [PID, made.id])
    app = create_app(settings, source_factory=lambda: fake_source)
    with TestClient(app, client=LOOPBACK) as c:
        yield c


def hold(settings, positions: dict[str, float]) -> None:
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO portfolio_snapshots (taken_at, cash, positions_json, total_value,"
            " portfolio_id) VALUES ('2026-03-31T21:00:00+00:00', 1000, ?, 1000, ?)",
            [json.dumps(positions), PID],
        )


def contract(settings, right: str):
    """A stored contract near the money with 20 days or more left."""
    with DuckDBLake(settings.lake.path) as lake:
        chain = OptionStore(lake).chain("UP.US", LAST)
    quotes = [
        q
        for q in chain
        if q.contract.right == right and (q.contract.expiry - LAST).days >= 20 and q.mark
    ]
    assert chain.spot
    return min(quotes, key=lambda q: abs(q.contract.strike - chain.spot)).contract, chain.spot


def greeks(client) -> dict:
    resp = client.get("/api/risk/greeks", params=Q, headers=AUTH)
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_greeks_need_a_login_and_an_empty_book_is_all_zero(client):
    assert client.get("/api/risk/greeks").status_code == 401
    body = greeks(client)
    assert body["as_of"] is None and body["by_underlying"] == [] and body["unknown"] == []
    assert (body["dollar_delta"], body["option_positions"]) == (0.0, 0)
    assert body["base_currency"] == "USD" and body["live"] is False


def test_a_covered_call_sums_to_less_delta_than_the_shares(client, settings):
    call, _ = contract(settings, "call")
    hold(settings, {"UP.US": 100})
    shares = greeks(client)
    assert shares["dollar_delta"] > 0 and shares["theta"] == 0.0 and shares["oldest_quote"] is None
    hold(settings, {"UP.US": 100, call.contract_id: -1})
    book = greeks(client)
    assert 0 < book["dollar_delta"] < shares["dollar_delta"]
    assert book["dollar_gamma"] < 0 and book["vega"] < 0 and book["theta"] > 0  # short option
    assert (book["option_positions"], book["oldest_quote"]) == (1, "2026-03-31")
    assert book["unknown"] == []
    [row] = book["by_underlying"]
    assert (row["underlying"], row["shares"], row["option_positions"]) == ("UP.US", 100, 1)
    for key in ("dollar_delta", "dollar_gamma", "vega", "theta"):
        assert row[key] == pytest.approx(book[key])


def test_what_cannot_be_priced_is_listed_and_left_out(client, settings):
    hold(settings, {"UP.US:2027-01-15:C:999": 1, "NONE.US": 5})
    body = greeks(client)
    assert body["unknown"] == ["NONE.US", "UP.US:2027-01-15:C:999"]
    assert (body["dollar_delta"], body["option_positions"]) == (0.0, 1)


# ---- premiums in the basis --------------------------------------------------------------

PUT = "UP.US:2025-06-20:P:100"


def assigned_book(settings) -> None:
    """One short put sold at 2.00 with a fee of 1, assigned at 100, and half
    of the shares sold later at 110."""

    def trade(state, cid, ticker, side, qty, price, fee, at):
        state.execute(
            "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status,"
            " created_at, updated_at, portfolio_id) VALUES (?, ?, ?, ?, 'limit', 'filled',"
            " ?, ?, ?)",
            [cid, ticker, side, qty, at, at, PID],
        )
        state.execute(
            "INSERT INTO fills (order_client_id, ticker, quantity, price, fee, filled_at,"
            " portfolio_id) VALUES (?, ?, ?, ?, ?, ?, ?)",
            [cid, ticker, qty, price, fee, at, PID],
        )

    with SqliteState(settings.state.path) as state:
        trade(state, "p1", PUT, "sell", 1, 2.0, 1.0, "2025-05-02T15:00:00+00:00")
        booked = book_events(
            state, PID, [OptionEvent("E1", "assignment", PUT, -1, date(2025, 6, 20))]
        )
        assert [b.shares for b in booked] == [100.0]
        trade(state, "s1", "UP.US", "sell", 50, 110.0, 0.0, "2025-07-01T15:00:00+00:00")
    hold(settings, {"UP.US": 50})


def rows(client, path: str, **params) -> list[dict[str, str]]:
    resp = client.get(path, params={**Q, **params}, headers=AUTH)
    assert resp.status_code == 200, resp.text
    # a tax file opens with "#" note rows
    table = (line for line in io.StringIO(resp.text) if not line.startswith(("#", '"#')))
    return list(csv.DictReader(table))


def test_the_premium_lowers_the_basis_in_the_tax_files(client, settings):
    assigned_book(settings)
    [sale] = rows(client, "/api/tax/exports/gains", year=2025)
    assert (sale["ticker"], sale["acquired"], sale["cost_basis"]) == (
        "UP.US",
        "2025-06-20",
        "4900.50",
    )
    assert sale["gain"] == "599.50"
    [lot] = rows(client, "/api/tax/exports/lots", as_of="2025-12-31")
    assert (lot["ticker"], lot["cost_basis"]) == ("UP.US", "4900.50")
    for path, extra in (("gains", {"year": 2025}), ("lots", {"as_of": "2025-12-31"})):
        text = client.get(f"/api/tax/exports/{path}", params={**Q, **extra}, headers=AUTH).text
        assert "premium of an assigned or exercised option is in the price of its shares" in text


def test_the_portfolio_page_shows_the_same_average_cost(client, settings):
    assigned_book(settings)
    [position] = client.get("/api/portfolio", params=Q, headers=AUTH).json()["positions"]
    assert position["avg_cost"] == pytest.approx(98.01)


def test_the_journal_export_lists_the_assignment_and_its_premium(client, settings):
    assigned_book(settings)
    legs = rows(client, "/api/exports/round-trips")
    [option] = [r for r in legs if r["ticker"] == PUT]
    assert (option["exit_trigger"], option["status"]) == ("assignment", "closed")
    assert float(option["premium_to_shares"]) == pytest.approx(199.0)
    assert (float(option["pnl"]), float(option["multiplier"])) == (0.0, 100.0)
    [sold] = [r for r in legs if r["ticker"] == "UP.US" and r["status"] == "closed"]
    assert float(sold["entry_price"]) == pytest.approx(98.01)
    assert float(sold["pnl"]) == pytest.approx(599.5)
    stats = client.get("/api/journal/breakdown", params={**Q, "by": "all"}, headers=AUTH).json()[
        "groups"
    ]
    assert [(g["trades"], g["wins"], g["losses"]) for g in stats] == [(1, 1, 0)]


def test_an_open_option_is_marked_at_its_latest_quote(client, settings):
    call, _ = contract(settings, "call")
    with SqliteState(settings.state.path) as state:
        at = "2026-03-02T15:00:00+00:00"
        state.execute(
            "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status,"
            " created_at, updated_at, portfolio_id) VALUES ('c1', ?, 'buy', 1, 'limit',"
            " 'filled', ?, ?, ?)",
            [call.contract_id, at, at, PID],
        )
        state.execute(
            "INSERT INTO fills (order_client_id, ticker, quantity, price, fee, filled_at,"
            " portfolio_id) VALUES ('c1', ?, 1, 1.0, 0, ?, ?)",
            [call.contract_id, at, PID],
        )
    [leg] = client.get("/api/journal/trades", params=Q, headers=AUTH).json()["items"]
    assert leg["is_open"] is True and leg["mark_date"] == "2026-03-31"
    assert leg["pnl"] == pytest.approx((leg["exit_price"] - 1.0) * 100)


def test_the_nightly_check_agrees_on_a_book_with_options(client, settings):
    """The journal and tax both count option trades and both move the premium
    of an assigned one into the shares (REQ-BOOKS-PNL-16)."""
    assigned_book(settings)
    with SqliteState(settings.state.path) as state:
        for cid, side, price, at in (
            ("c1", "buy", 3.0, "2025-08-01T15:00:00+00:00"),
            ("c2", "sell", 5.0, "2025-08-11T15:00:00+00:00"),
        ):
            state.execute(
                "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status,"
                " created_at, updated_at, portfolio_id) VALUES (?, 'UP.US:2025-12-19:C:120', ?,"
                " 1, 'limit', 'filled', ?, ?, ?)",
                [cid, side, at, at, PID],
            )
            state.execute(
                "INSERT INTO fills (order_client_id, ticker, quantity, price, fee, filled_at,"
                " portfolio_id) VALUES (?, 'UP.US:2025-12-19:C:120', 1, ?, 1, ?, ?)",
                [cid, price, at, PID],
            )
    service = PnlAgreementService(client.app.state.services.context)
    got = service.check(PID, date(2025, 1, 1), date(2025, 12, 31)).result
    # 599.50 on the shares and 198 on the call that was closed
    assert got.journal == got.tax == {"USD": pytest.approx(797.5)}
    assert got.agrees
