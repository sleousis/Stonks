"""The going-live check asks the broker whether it can hold a protective
stop (REQ-EXEC-DOWN-10). eToro cannot, so stops that are "on" there never
pass for real money: only the owner's written acceptance does."""

from __future__ import annotations

import json

import pytest

from stonks.accounts.models import DEFAULT_PORTFOLIO_ID
from stonks.production.live.stop_support import portfolio_stop_support
from stonks.store.state import SqliteState
from tests.integration.app.multiuser.test_live_api import (
    _link,
    _move,
    _portfolio,
    _rules_on,
)
from tests.integration.app.stepup import allow_step_up

ETORO = "Stonks cannot place a protective stop at eToro"


@pytest.fixture
def alice(people):
    return people["alice"]["headers"]


@pytest.fixture
def book(app, settings, people):
    """Alice's portfolio at a broker, in broker paper, with a fresh code."""

    def make(provider: str | None, *stages: str) -> str:
        pid = _portfolio(settings, people["alice"], f"At {provider}")
        if provider is not None:
            _link(settings, pid, provider)
        _move(settings, pid, "broker_paper", *stages)
        allow_step_up(app)
        return pid

    return make


def _gate(client, pid, headers):
    report = client.get(f"/api/portfolios/{pid}/live/gate-report", headers=headers).json()
    return next(c for c in report["checks"] if c["name"] == "protective_stops")


def _stops(client, pid, headers):
    got = client.get(f"/api/portfolios/{pid}/live/stops", headers=headers)
    assert got.status_code == 200, got.text
    return got.json()


def _choose(client, pid, headers, choice, **body):
    url = f"/api/portfolios/{pid}/live/stops"
    return client.put(url, json={"choice": choice, **body}, headers=headers)


@pytest.mark.parametrize("stages", [(), ("live_small",)], ids=["live_small", "live_scale"])
def test_stops_on_at_etoro_never_pass_the_gate(client, settings, alice, book, stages):
    """The fault: "protective stops are on" passed at a broker that refuses
    every stop order, before both real-money stages."""
    _rules_on(settings)  # stops on for every portfolio here
    pid = book("etoro", *stages)
    check = _gate(client, pid, alice)
    assert check["passed"] is False and check["value"] == "broker_cannot"
    assert ETORO in check["detail"] and "market orders" in check["detail"]
    assert "accept in writing" in check["detail"].lower()


def test_at_etoro_the_owner_can_only_accept_the_risk(client, alice, book):
    pid = book("etoro")
    view = _stops(client, pid, alice)
    assert (view["broker"], view["broker_holds_stops"]) == ("eToro", False)
    assert view["stop_note"].startswith(ETORO)

    refused = _choose(client, pid, alice, "stops_on")
    assert refused.status_code == 409 and ETORO in refused.json()["detail"]
    assert _stops(client, pid, alice)["stops_on"] is False  # nothing was turned on

    ok = _choose(client, pid, alice, "accept_risk", confirm=view["accept_phrase"])
    assert ok.status_code == 200, ok.text
    assert ok.json()["accepted_at"]
    check = _gate(client, pid, alice)
    assert check["passed"] is True and check["value"] == "risk_accepted"
    assert ETORO in check["detail"] and "accepted in writing" in check["detail"]


def test_limits_that_ask_for_stops_everywhere_leave_a_way_through_at_etoro(
    client, settings, alice, book
):
    """Stops required for every portfolio and a broker that holds none: the
    written word is still the way, and the page keeps showing it."""
    _rules_on(settings)
    pid = book("etoro")
    view = _stops(client, pid, alice)
    assert view["stops_on"] is True and view["stops_required"] is True
    ok = _choose(client, pid, alice, "accept_risk", confirm=view["accept_phrase"])
    assert ok.status_code == 200, ok.text
    assert ok.json()["stops_on"] is True and ok.json()["accepted_at"]
    assert _gate(client, pid, alice)["value"] == "risk_accepted"


def test_ibkr_holds_stops_so_on_passes(client, alice, book):
    pid = book("ibkr")
    view = _stops(client, pid, alice)
    assert (view["broker"], view["broker_holds_stops"], view["stop_note"]) == (
        "Interactive Brokers", True, None)  # fmt: skip
    assert _choose(client, pid, alice, "stops_on").status_code == 200
    check = _gate(client, pid, alice)
    assert (check["passed"], check["value"]) == (True, "on")


def test_stops_on_with_no_broker_linked_do_not_pass(client, settings, alice, book):
    _rules_on(settings)
    pid = book(None)
    view = _stops(client, pid, alice)
    assert (view["broker"], view["broker_holds_stops"], view["stop_note"]) == (None, None, None)
    check = _gate(client, pid, alice)
    assert (check["passed"], check["value"]) == (False, "no_broker")


def test_the_safeguards_say_stops_do_not_act_at_etoro(client, settings, alice, book):
    _rules_on(settings)

    def stops(pid):
        view = client.get(f"/api/portfolios/{pid}/live/rules", headers=alice).json()
        return next(r for r in view["safeguards"] if r["name"] == "protective_stops")

    at_etoro = stops(book("etoro"))
    assert at_etoro["on"] is False and at_etoro["blocked"].startswith(ETORO)


def test_the_portfolio_list_says_where_no_stop_can_wait(client, settings, alice, book):
    """The order ticket reads it before anyone types a stop price."""
    ids = {name: book(name) for name in ("etoro", "ibkr", None)}
    rows = {p["id"]: p for p in client.get("/api/portfolios", headers=alice).json()["items"]}
    assert rows[ids["etoro"]]["stop_note"].startswith(ETORO)
    assert rows[ids["ibkr"]]["stop_note"] is None and rows[ids[None]]["stop_note"] is None


def test_a_position_at_etoro_names_the_broker_as_the_reason(client, settings, alice, book):
    _rules_on(settings)
    pid = book("etoro", "live_small")
    at = "2026-03-17T14:30:00+00:00"
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status, state,"
            " portfolio_id, created_at, updated_at) VALUES ('e1', 'UP.US', 'buy', 10, 'market',"
            " 'filled', 'filled', ?, ?, ?)",
            [pid, at, at],
        )
        state.execute(
            "INSERT INTO fills (order_client_id, ticker, quantity, price, fee, filled_at,"
            " portfolio_id) VALUES ('e1', 'UP.US', 10, 100, 0, ?, ?)",
            [at, pid],
        )
        state.execute(
            "INSERT INTO portfolio_snapshots (taken_at, cash, positions_json, total_value, as_of,"
            " portfolio_id) VALUES ('2026-03-17T21:00:00+00:00', 1000, ?, 5000, '2026-03-17', ?)",
            [json.dumps({"UP.US": 10}), pid],
        )
    [row] = _stops(client, pid, alice)["unprotected"]
    assert row["reason"] == "broker_cannot" and row["detail"].startswith(ETORO)


# ---- whose word it is, without opening the broker ----------------------------------


@pytest.mark.parametrize(
    ("provider", "broker", "holds"),
    [
        ("etoro", "eToro", False),
        ("ibkr", "Interactive Brokers", True),
        ("snaptrade", "SnapTrade", False),  # Stonks only reads it
        ("csv", "this account", False),  # an imported statement, no provider
    ],
)
def test_each_provider_answers_for_its_portfolio(settings, people, provider, broker, holds):
    pid = _portfolio(settings, people["alice"], "Live")
    _link(settings, pid, provider)
    with SqliteState(settings.state.path) as state:
        said = portfolio_stop_support(state, settings, pid)
    assert said is not None and (said.broker, said.holds) == (broker, holds)
    assert (said.sentence is None) is holds


@pytest.mark.parametrize(
    ("kind", "holds"), [("ibkr", True), ("alpaca", False), ("simulated", None)]
)
def test_the_default_portfolio_follows_the_system_broker(client, settings, kind, holds):
    settings.brokers.kind = kind
    with SqliteState(settings.state.path) as state:
        said = portfolio_stop_support(state, settings, DEFAULT_PORTFOLIO_ID)
    assert (None if said is None else said.holds) is holds
