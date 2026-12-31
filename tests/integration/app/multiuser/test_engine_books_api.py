"""Engine books for the people who own them (owner decision ADV4,
REQ-ADV-IMON-8): a trader sees and stops only their own engine book, an
admin sees and stops every one, and a viewer stops none."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from stonks.accounts import PortfolioRepository, Scope
from stonks.engine.settings import EngineBookSettings
from stonks.production.halts import active_halts
from stonks.production.live.stages import change_stage
from stonks.store.state import SqliteState


def _portfolio(settings, person: dict, name: str) -> str:
    with SqliteState(settings.state.path) as state:
        scope = Scope(user_id=person["id"], role=person["role"])
        return PortfolioRepository(state).create(scope, name=name).id


@pytest.fixture
def books(settings, people) -> dict[str, str]:
    """Alice's and Bob's engine books, set before the app starts."""
    alice = _portfolio(settings, people["alice"], "Alice intraday")
    bob = _portfolio(settings, people["bob"], "Bob intraday")
    settings.engine.books = [
        EngineBookSettings(id="alice_bars", portfolio_id=alice, strategies=["momentum"]),
        EngineBookSettings(
            id="bob_bars", portfolio_id=bob, strategies=["momentum"], tickers=["AAPL.US"]
        ),
    ]
    return {"alice": alice, "bob": bob}


def _ids(client, who) -> list[str]:
    got = client.get("/api/stream/engine-books", headers=who["headers"])
    assert got.status_code == 200, got.text
    return [b["id"] for b in got.json()["items"]]


def test_each_person_sees_their_own_book_and_an_admin_all(books, client, people):
    assert _ids(client, people["alice"]) == ["alice_bars"]
    assert _ids(client, people["bob"]) == ["bob_bars"]
    assert _ids(client, people["vic"]) == []
    assert _ids(client, people["ada"]) == ["alice_bars", "bob_bars"]
    one = client.get(
        f"/api/stream/engine-books?portfolio_id={books['bob']}", headers=people["ada"]["headers"]
    ).json()
    [view] = one["items"]
    assert view["tickers"] == ["AAPL.US"]
    assert (view["running"], view["delayed_data"], view["stopped"]) == (False, False, False)
    assert one["engine_enabled"] is True


def _real_money(settings, pid: str) -> None:
    """Move a euro book to the first real-money stage."""
    with SqliteState(settings.state.path) as state:
        for to in ("gateway_readonly", "broker_paper", "live_small"):
            change_stage(
                state, pid, to, actor="user:test", reason="test",  # type: ignore[arg-type]
                gate_report={"target": to, "passed": True},
            )  # fmt: skip
        state.execute("UPDATE portfolios SET base_currency = 'EUR' WHERE id = ?", [pid])
        now = datetime.now(UTC)
        state.execute(
            "INSERT INTO intraday_snapshots (portfolio_id, day, at, start_value, value, pnl,"
            " created_at) VALUES (?, ?, ?, 1000, 1010, 10, ?)",
            [pid, now.date().isoformat(), now.isoformat(), now.isoformat()],
        )


def test_a_real_money_book_says_so_to_its_owner_and_to_an_admin(books, client, people, settings):
    """REQ-API-WRITE-5: an admin's own portfolio list never holds this book,
    so the view itself says real money and names the currency."""
    _real_money(settings, books["bob"])
    url = "/api/stream/engine-books"
    [own] = client.get(url, headers=people["bob"]["headers"]).json()["items"]
    assert (own["live"], own["mode"], own["currency"]) == (True, "auto", "EUR")
    assert own["portfolio_name"] == "Bob intraday"

    seen = client.get(url, headers=people["ada"]["headers"]).json()["items"]
    views = {b["id"]: b for b in seen}
    assert (views["bob_bars"]["live"], views["bob_bars"]["currency"]) == (True, "EUR")
    assert views["alice_bars"]["live"] is False
    # Another person's portfolio is stamped, never named (REQ-UX-ROLE-8).
    assert views["bob_bars"]["portfolio_name"] is None
    assert "Bob intraday" not in client.get(url, headers=people["ada"]["headers"]).text

    stopped = client.post(
        f"{url}/bob_bars/stop", json={"reason": "runaway"}, headers=people["ada"]["headers"]
    ).json()
    assert (stopped["stopped"], stopped["live"], stopped["currency"]) == (True, True, "EUR")


def test_a_trader_stops_their_own_book(books, client, people, settings):
    alice = people["alice"]["headers"]
    stop = client.post(
        "/api/stream/engine-books/alice_bars/stop", json={"reason": "odd fills"}, headers=alice
    )
    assert stop.status_code == 200, stop.text
    view = stop.json()
    assert view["stopped"] is True
    [halt] = view["halts"]
    assert (halt["kind"], halt["halt"], halt["scope"]) == ("kill", "all", "portfolio")
    # stopping again keeps the one halt
    again = client.post(
        "/api/stream/engine-books/alice_bars/stop", json={"reason": "still odd"}, headers=alice
    )
    assert again.status_code == 200 and len(again.json()["halts"]) == 1
    with SqliteState(settings.state.path) as state:
        audit = state.sql("SELECT actor, action FROM audit_log WHERE action = 'engine_book.stop'")
        halts = active_halts(state, datetime.now(UTC).date(), portfolio_id=books["alice"])
    assert [r["action"] for r in audit] == ["engine_book.stop"]
    assert people["alice"]["id"] in audit[0]["actor"]
    assert [h.portfolio_id for h in halts if h.kind == "kill"] == [books["alice"]]


def test_another_persons_book_reads_as_missing(books, client, people):
    bob = people["bob"]["headers"]
    stop = client.post(
        "/api/stream/engine-books/alice_bars/stop", json={"reason": "not mine"}, headers=bob
    )
    assert stop.status_code == 404
    unknown = client.post(
        "/api/stream/engine-books/nope/stop", json={"reason": "typo"}, headers=bob
    )
    assert unknown.status_code == 404


def test_a_viewer_cannot_stop_and_an_admin_can(books, client, people):
    viewer = client.post(
        "/api/stream/engine-books/bob_bars/stop",
        json={"reason": "viewer"},
        headers=people["vic"]["headers"],
    )
    assert viewer.status_code == 403
    admin = client.post(
        "/api/stream/engine-books/bob_bars/stop",
        json={"reason": "risk desk"},
        headers=people["ada"]["headers"],
    )
    assert admin.status_code == 200 and admin.json()["stopped"] is True
