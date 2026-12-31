"""Put an intraday strategy on your own paper portfolio from the API
(REQ-LEAD-INTRA-1): no admin, no file, on real-time prices you may use."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from stonks.accounts import PortfolioRepository, Scope
from stonks.accounts.rules import AccountProfile
from stonks.accounts.rules.profiles import set_profile
from stonks.engine.status import EngineStatusStore
from stonks.store.state import SqliteState

PLAN = {"strategy_id": "intraday_orb", "tickers": ["aapl.us"], "loss_limit": 0.01}


@pytest.fixture
def book(settings, people) -> str:
    """A paper portfolio of Ada, who holds the install's data key."""
    return _portfolio(settings, people["ada"])


def _portfolio(settings, person, name: str = "Day") -> str:
    with SqliteState(settings.state.path) as state:
        scope = Scope(user_id=person["id"], role=person["role"])
        return PortfolioRepository(state).create(scope, name=name).id


@pytest.fixture(autouse=True)
def _apple(app):
    with app.state.services.context.lake() as lake:
        lake.con.execute(
            "INSERT INTO instruments (id, asset_class) VALUES ('AAPL.US', 'equity'),"
            " ('SAP.XETRA', 'equity'), ('BOND.US', 'bond') ON CONFLICT DO NOTHING"
        )


@pytest.fixture
def key_holder(people, monkeypatch) -> dict:
    """The seeded workspace has an older admin: Ada holds the key here."""
    monkeypatch.setattr("stonks.streaming.access.key_holder", lambda _state: people["ada"]["id"])
    return people["ada"]


def _url(book: str) -> str:
    return f"/api/portfolios/{book}/intraday"


def test_the_key_holder_sets_it_up_and_the_engine_has_the_book(client, app, book, key_holder):
    headers = key_holder["headers"]
    empty = client.get(_url(book), headers=headers).json()
    assert empty["blocked"] is None and empty["plan"] is None and not empty["on"]
    assert {"intraday_orb", "intraday_momentum"} <= {s["id"] for s in empty["strategies"]}
    assert (empty["usual_loss_limit"], empty["largest_loss_limit"]) == (0.02, 0.03)

    saved = client.put(_url(book), json=PLAN, headers=headers)
    assert saved.status_code == 200, saved.text
    view = saved.json()
    assert view["on"] and view["plan"]["tickers"] == ["AAPL.US"]
    assert view["plan"]["flatten_at_close"] is True
    assert datetime.fromisoformat(view["next_open"]) > datetime.now(UTC)
    [engine_book] = app.state.services.context.settings.engine.books
    assert engine_book.portfolio_id == book and engine_book.loss_limit == 0.01
    # it shows on the portfolio's page like any engine book
    [shown] = client.get(f"/api/stream/engine-books?portfolio_id={book}", headers=headers).json()[
        "items"
    ]
    assert shown["strategies"] == ["intraday_orb"] and shown["broker"] == "simulated"

    gone = client.delete(_url(book), headers=headers)
    assert gone.status_code == 204 and gone.content == b""
    off = client.get(_url(book), headers=headers).json()
    assert not off["on"] and off["next_open"] is None
    assert off["plan"]["strategy_id"] == "intraday_orb"
    assert app.state.services.context.settings.engine.books == []


@pytest.mark.parametrize(
    ("change", "words"),
    [
        ({"loss_limit": 0.2}, "at most 3.0%"),
        ({"tickers": ["NOPE.US"]}, "not in the data"),
        ({"tickers": ["SAP.XETRA"]}, "another market"),
        ({"tickers": ["BOND.US"]}, "does not trade BOND.US"),
        ({"strategy_id": "momentum"}, "intraday strategies"),
    ],
)
def test_a_plan_outside_the_limits_is_refused_in_plain_words(
    client, book, key_holder, change, words
):
    got = client.put(_url(book), json={**PLAN, **change}, headers=key_holder["headers"])
    assert got.status_code == 422 and words in got.text


def test_someone_without_live_prices_reads_why(client, settings, people, key_holder):
    alice = people["alice"]
    mine = _portfolio(settings, alice)
    view = client.get(_url(mine), headers=alice["headers"]).json()
    assert "data key" in view["blocked"]
    refused = client.put(_url(mine), json=PLAN, headers=alice["headers"])
    assert refused.status_code == 409 and "data key" in refused.text


def test_another_person_s_portfolio_reads_as_missing(client, book, people, key_holder):
    bob = people["bob"]["headers"]
    assert client.get(_url(book), headers=bob).status_code == 404
    assert client.put(_url(book), json=PLAN, headers=bob).status_code == 404
    assert client.delete(_url(book), headers=bob).status_code == 404


@pytest.mark.parametrize(
    ("switch", "words"), [("engine", "Intraday trading is turned off"), ("streaming", "turned off")]
)
def test_an_admin_s_switch_turns_it_off_for_everyone(
    client, app, settings, book, key_holder, switch, words
):
    getattr(settings, switch).enabled = False
    app.state.services.context.invalidate_settings()
    got = client.put(_url(book), json=PLAN, headers=key_holder["headers"])
    assert got.status_code == 409 and words in got.text


def test_an_install_without_live_prices_says_so(client, app, book, key_holder):
    app.state.services.stream_host.state = "no_key"
    view = client.get(_url(book), headers=key_holder["headers"]).json()
    assert "no key for real-time prices" in view["blocked"]


def test_a_small_margin_account_reads_which_day_trading_rule_stops_it(
    client, settings, book, key_holder
):
    """The engine refuses such a portfolio at its start, so it is not turned
    on first and silent later (REQ-LEAD-INTRA-6)."""
    headers = key_holder["headers"]
    with SqliteState(settings.state.path) as state:
        state.execute("UPDATE portfolios SET initial_cash = 10000 WHERE id = ?", [book])
        set_profile(state, AccountProfile(book, "us", "margin"), actor="u")
    assert (
        "old pattern day trader rule" in client.get(_url(book), headers=headers).json()["blocked"]
    )
    refused = client.put(_url(book), json=PLAN, headers=headers)
    assert refused.status_code == 409 and "old pattern day trader rule" in refused.text
    with SqliteState(settings.state.path) as state:
        set_profile(state, AccountProfile(book, "us", "cash"), actor="u")
    assert client.put(_url(book), json=PLAN, headers=headers).status_code == 200


def test_a_portfolio_that_trades_now_is_not_changed(client, settings, book, key_holder):
    headers = key_holder["headers"]
    assert client.put(_url(book), json=PLAN, headers=headers).status_code == 200
    store = EngineStatusStore(settings.state.path)
    store.start("default", calendar="XNYS", now=datetime.now(UTC))
    with SqliteState(settings.state.path) as state:
        state.execute(
            "UPDATE engine_status SET snapshot_json = ?",
            [f'{{"books": [{{"id": "x", "portfolio_id": "{book}"}}]}}'],
        )
    assert client.get(_url(book), headers=headers).json()["trading_now"]
    for call in (
        client.put(_url(book), json=PLAN, headers=headers),
        client.delete(_url(book), headers=headers),
    ):
        assert call.status_code == 409 and "trading now" in call.text


def test_only_a_paper_portfolio_can_trade_during_the_day(client, settings, book, key_holder):
    with SqliteState(settings.state.path) as state:
        state.execute("UPDATE portfolios SET kind = 'broker' WHERE id = ?", [book])
    view = client.get(_url(book), headers=key_holder["headers"]).json()
    assert "paper portfolio" in view["blocked"]
