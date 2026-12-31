"""A crypto exchange connection over the API, against a fake Kraken: who is
behind it, what the key was found to allow, and what is held because of it
(REQ-LEAD-COIN-7 to -9)."""

from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient

from stonks.accounts import DEFAULT_OWNER_ID
from stonks.api import create_app
from stonks.app.connections import ConnectionsAppService
from stonks.app.context import AppContext
from stonks.app.services import Services
from stonks.backtest.costs import CostModelSettings
from stonks.connections.ratelimit import reset_limiters
from stonks.connections.settings import ConnectionsConfig
from stonks.security import KeyRing, SecretBox, generate_key
from tests.fakes.kraken_server import API_KEY, PRIVATE_KEY, TRADING_KEY, FakeKraken, register_csv
from tests.fixtures.paper import accept_documents
from tests.integration.app.stepup import allow_step_up
from tests.integration.app.test_api import AUTH, LOOPBACK

CONFIG = ConnectionsConfig(enabled_providers=("kraken", "fake"), crypto={"trading": True})


@pytest.fixture(autouse=True)
def _limits():
    reset_limiters()
    yield
    reset_limiters()


@pytest.fixture
def kraken() -> FakeKraken:
    return FakeKraken()


@pytest.fixture
def client(settings, seeded, fake_source, kraken):
    settings.api.allowed_hosts = ["testserver"]
    ctx = AppContext(settings, source_factory=lambda: fake_source)
    services = Services.create(ctx)
    box = SecretBox(KeyRing.parse(f"k1:{generate_key()}"))
    services.connections = ConnectionsAppService(
        ctx, config=CONFIG, box=box, transports={"kraken": kraken}
    )
    with ctx.state() as state:
        accept_documents(state, DEFAULT_OWNER_ID)
    app = allow_step_up(create_app(settings, services=services))
    with TestClient(app, client=LOOPBACK) as c:
        yield c


def _connect(client):
    return client.post(
        "/api/connections/keys",
        json={
            "provider": "kraken",
            "fields": {"api_key": API_KEY, "private_key": PRIVATE_KEY},
        },
        headers=AUTH,
    )


def test_the_provider_names_the_company_behind_it(client):
    providers = client.get("/api/connections/providers", headers=AUTH).json()
    by_name = {p["name"]: p for p in providers}
    entity = by_name["kraken"]["exchange"]
    assert entity["legal_entity"] == "Payward Europe Solutions Limited"
    assert (entity["home_state"], entity["authority"]) == ("IE", "Central Bank of Ireland (CBI)")
    assert entity["checked_on"] >= "2026-12-01"
    assert entity["keys_url"].startswith("https://www.kraken.com/")
    assert entity["confirm_withdrawal"] is False
    assert by_name["fake"]["exchange"] is None


def test_the_currency_is_chosen_at_connect_and_coins_can_be_handed_over(client, kraken):
    """REQ-LEAD-COIN-1, -13 and -17 over the API."""
    providers = client.get("/api/connections/providers", headers=AUTH).json()
    offered = next(p for p in providers if p["name"] == "kraken")["exchange"]
    assert offered["coin_currencies"][0] == "EUR"
    assert offered["history_permission"] == "Query ledger entries"

    body = _connect(client).json()
    assert body["exchange"]["history_permission"] == "Query ledger entries"  # TRADING_KEY lacks it
    accounts = client.get(f"/api/connections/{body['id']}/accounts", headers=AUTH).json()
    rows = accounts["items"] if isinstance(accounts, dict) else accounts
    url = f"/api/portfolios/{rows[0]['portfolio_id']}/coins"
    synced = client.post(f"/api/connections/{body['id']}/sync", headers=AUTH)
    assert synced.json()["status"] == "ok", synced.text

    view = client.get(url, headers=AUTH).json()
    assert (view["exchange"], view["quote_currency"], view["fee_exchange"]) == (
        "Kraken", "EUR", "kraken",
    )  # fmt: skip
    (coin,) = view["holdings"]
    assert (coin["ticker"], coin["outside"], coin["managed"]) == ("BTC-EUR.CC", 0.5, 0.0)
    assert client.put(url, json={"quote_currency": "USD"}, headers=AUTH).status_code == 409

    ask = {"ticker": "BTC-EUR.CC", "quantity": 0.5, "action": "adopt"}
    over = client.post(f"{url}/handover", json=ask | {"quantity": 1}, headers=AUTH)
    assert over.status_code == 409
    (coin,) = client.post(f"{url}/handover", json=ask, headers=AUTH).json()["holdings"]
    assert (coin["outside"], coin["adopted"]) == (0.0, 0.5)


def test_a_paper_portfolio_chooses_and_a_test_of_a_coin_pays_that_exchange(client):
    """REQ-LEAD-COIN-1: queued with the exchange of the caller's portfolio."""
    from stonks.app.lab import BacktestRequest

    names = [f["name"] for f in client.get("/api/lab/crypto-exchanges", headers=AUTH).json()]
    assert {"kraken", "bitvavo_eur", "ibkr_crypto"} <= set(names)
    url = "/api/portfolios/pf_default/coins"
    assert client.get(url, headers=AUTH).json()["fee_exchange"] is None
    saved = client.put(
        url, json={"quote_currency": "EUR", "fee_exchange": "bitvavo_eur"}, headers=AUTH
    )
    assert saved.json()["fee_exchange"] == "bitvavo_eur"
    assert client.put(url, json={"fee_exchange": "nobody"}, headers=AUTH).status_code == 409

    lab = client.app.state.services.lab
    base = {
        "strategy": {"class_path": "stonks.strategies.examples.momentum:Momentum"},
        "start": "2024-01-01", "end": "2025-01-01",
    }  # fmt: skip
    coin = BacktestRequest(universe=["BTC-EUR.CC"], **base)
    assert lab.portfolio_fees(coin, DEFAULT_OWNER_ID).crypto_exchange == "bitvavo_eur"
    share = BacktestRequest(universe=["AAPL.US"], **base)
    assert lab.portfolio_fees(share, DEFAULT_OWNER_ID).crypto_exchange is None
    flat = BacktestRequest(universe=["BTC-EUR.CC"], fee_per_trade=1.0, **base)
    assert lab.portfolio_fees(flat, DEFAULT_OWNER_ID).crypto_exchange is None
    own = BacktestRequest(universe=["BTC-EUR.CC"], cost_model=CostModelSettings(), **base)
    assert lab.portfolio_fees(own, DEFAULT_OWNER_ID).crypto_exchange is None
    named = BacktestRequest(universe=["BTC-EUR.CC"], crypto_exchange="kraken", **base)
    assert lab.portfolio_fees(named, DEFAULT_OWNER_ID).crypto_exchange == "kraken"


def test_a_key_that_can_withdraw_is_refused_with_what_to_remove(client, kraken):
    kraken.permissions = (*TRADING_KEY, "withdraw-funds")
    resp = _connect(client)
    assert resp.status_code == 422
    detail = resp.json()["detail"]
    assert "Funds permissions: Withdraw" in detail
    assert re.search(r"https://www\.kraken\.com/\S", detail)
    assert API_KEY not in resp.text and PRIVATE_KEY not in resp.text
    assert client.get("/api/connections", headers=AUTH).json()["items"] == []


def test_the_key_is_checked_again_on_request(client, kraken):
    body = _connect(client).json()
    found = body["exchange"]
    assert (found["key_outcome"], found["stopped"], found["remove"]) == ("ok", "none", [])
    assert found["register_outcome"] is None  # read before the first order
    url = f"/api/connections/{body['id']}/key-check"
    checked = client.post(url, headers=AUTH).json()["exchange"]
    assert (checked["key_outcome"], checked["register_outcome"]) == ("ok", "listed")
    assert checked["stopped"] == "none"

    kraken.permissions = (*TRADING_KEY, "withdraw-funds")
    held = client.post(url, headers=AUTH).json()["exchange"]
    assert (held["key_outcome"], held["stopped"]) == ("withdraw", "all")
    assert held["remove"] == ["Funds permissions: Withdraw"]
    assert "can move money out" in held["reasons"][0]

    # no answer is shown as such and never clears the stop
    kraken.script["GetApiKeyInfo"].append("EGeneral:Internal error")
    silent = client.post(url, headers=AUTH).json()["exchange"]
    assert (silent["key_outcome"], silent["stopped"]) == ("unanswered", "all")
    [listed] = client.get("/api/connections", headers=AUTH).json()["items"]
    assert listed["exchange"]["stopped"] == "all"

    kraken.permissions = TRADING_KEY
    assert client.post(url, headers=AUTH).json()["exchange"]["stopped"] == "none"


def test_an_exchange_that_left_the_register_is_shown_as_held(client, kraken):
    body = _connect(client).json()
    kraken.register = register_csv(kraken=False)
    url = f"/api/connections/{body['id']}/key-check"
    found = client.post(url, headers=AUTH).json()["exchange"]
    assert (found["register_outcome"], found["stopped"]) == ("left", "buys")
    assert "Sells still go out" in found["reasons"][0]


def test_only_an_exchange_key_is_checked_or_confirmed(client):
    fake = client.post(
        "/api/connections/keys",
        json={"provider": "fake", "fields": {"token": "demo-token"}},
        headers=AUTH,
    ).json()
    assert fake["exchange"] is None
    base = f"/api/connections/{fake['id']}"
    assert client.post(f"{base}/key-check", headers=AUTH).status_code == 422
    body = {"statement": "WITHDRAWAL IS OFF"}
    assert client.post(f"{base}/withdrawal-off", json=body, headers=AUTH).status_code == 422
    kraken = _connect(client).json()
    resp = client.post(f"/api/connections/{kraken['id']}/withdrawal-off", json=body, headers=AUTH)
    assert resp.status_code == 422  # Kraken itself says what the key may do
    assert client.post("/api/connections/conn_nothere/key-check", headers=AUTH).status_code == 404
