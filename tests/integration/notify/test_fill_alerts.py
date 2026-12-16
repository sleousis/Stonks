"""Fill alerts (REQ-EXEC-OPS-7, REQ-NOTIF-TRADE-6): a push per filled order
on a real-money portfolio, nothing for paper; and only real-money events
bypass quiet hours (REQ-NOTIF-TRADE-10)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from stonks.accounts import PortfolioRepository, Scope
from stonks.core.types import Fill
from stonks.execution.reconcile import reconcile_orders
from stonks.notify.events import Audience, Event
from stonks.notify.router import NotificationRouter
from stonks.notify.settings import OutboxSettings
from stonks.production.fill_alerts import notify_live_fills
from stonks.production.live.stages import change_stage

from .fakes import FakeChannel, FakePush

FILLED_AT = datetime(2026, 1, 5, 15, 0, tzinfo=UTC)


def _go_live(state, portfolio_id: str) -> None:
    for to in ("gateway_readonly", "broker_paper", "live_small"):
        change_stage(
            state,
            portfolio_id,
            to,  # type: ignore[arg-type]
            actor="user:test",
            reason="test",
            gate_report={"target": to, "passed": True},
        )


@pytest.fixture
def book(state, users):
    return PortfolioRepository(state).create(Scope.for_user(users["alice"]), name="Main")


def _order(state, client_id: str, portfolio_id: str, *, side="buy", ticker="AAPL.US") -> None:
    state.execute(
        "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status,"
        " created_at, updated_at, portfolio_id)"
        " VALUES (?, ?, ?, 10, 'market', 'pending', 'x', 'x', ?)",
        [client_id, ticker, side, portfolio_id],
    )


class _FillBroker:
    """The fill-list path of ``reconcile_orders``: it reports completed fills."""

    def __init__(self, fills: list[Fill]) -> None:
        self._fills = fills

    def reconcile(self) -> list[Fill]:
        return list(self._fills)


def _fill(client_id: str, ticker="AAPL.US", side="buy") -> Fill:
    return Fill(
        order_client_id=client_id,
        ticker=ticker,
        quantity=10,
        price=100.0,
        fee=0.0,
        filled_at=FILLED_AT,
        side=side,  # type: ignore[arg-type]
    )


def _fill_alerts(state):
    return [
        dict(r)
        for r in state.sql("SELECT * FROM notification_outbox WHERE category = 'fill' ORDER BY id")
    ]


def test_a_live_fill_notifies_the_owner_once_per_order(state, users, book, monkeypatch):
    monkeypatch.setattr("stonks.notify.router._app_settings", lambda: None)
    _go_live(state, book.id)
    _order(state, "o1", book.id)
    _order(state, "o2", book.id, side="sell", ticker="MSFT.US")
    broker = _FillBroker([_fill("o1"), _fill("o2", "MSFT.US", "sell")])

    reconcile_orders(broker, state, now=FILLED_AT, portfolio_id=book.id)  # type: ignore[arg-type]
    reconcile_orders(broker, state, now=FILLED_AT, portfolio_id=book.id)  # type: ignore[arg-type]

    rows = _fill_alerts(state)
    assert [r["dedupe_key"] for r in rows] == ["fill:o1", "fill:o2"]
    assert {r["user_id"] for r in rows} == {users["alice"].id}
    first = rows[0]
    assert first["title"].startswith("LIVE ")
    assert "Main" in first["title"]
    assert first["body"] == "Buy AAPL.US filled."
    assert rows[1]["body"] == "Sell MSFT.US filled."
    # Normal urgency: a fill waits out quiet hours.
    assert {r["urgency"] for r in rows} == {"normal"}
    # No amounts or prices leave the server.
    assert "100" not in first["body"] and "10 " not in first["body"]
    assert first["portfolio_id"] == book.id
    assert first["deep_link"] == "/orders/o1"


def test_a_paper_fill_sends_nothing(state, users, book):
    _order(state, "p1", book.id)
    reconcile_orders(_FillBroker([_fill("p1")]), state, now=FILLED_AT, portfolio_id=book.id)  # type: ignore[arg-type]
    assert state.sql("SELECT COUNT(*) FROM fills")[0][0] == 1
    assert _fill_alerts(state) == []


def test_a_failing_publish_never_breaks_reconcile(state, users, book, monkeypatch):
    monkeypatch.setattr("stonks.notify.router._app_settings", lambda: None)
    _go_live(state, book.id)
    _order(state, "o1", book.id)

    def boom(*_a, **_k):
        raise RuntimeError("router down")

    monkeypatch.setattr("stonks.production.fill_alerts._publisher", boom)
    summary = reconcile_orders(
        _FillBroker([_fill("o1")]),  # type: ignore[arg-type]
        state,
        now=FILLED_AT,
        portfolio_id=book.id,
    )
    assert summary.fills_inserted == 1


def test_a_partial_fill_says_partly(state, users, book, monkeypatch):
    monkeypatch.setattr("stonks.notify.router._app_settings", lambda: None)
    _go_live(state, book.id)
    _order(state, "o1", book.id)
    state.execute(
        "INSERT INTO fills (order_client_id, ticker, quantity, price, fee, filled_at, portfolio_id)"
        " VALUES ('o1', 'AAPL.US', 4, 100, 0, ?, ?)",
        [FILLED_AT.isoformat(), book.id],
    )
    state.execute("UPDATE orders SET status = 'partially_filled' WHERE client_id = 'o1'")
    sent = notify_live_fills(state, book.id, since=FILLED_AT)
    assert sent == 1
    [row] = _fill_alerts(state)
    assert row["body"] == "Buy AAPL.US partly filled."


# ---- urgency: only real money bypasses quiet hours ---------------------------------


@pytest.fixture
def router(state, clock):
    return NotificationRouter(
        state,
        {"webpush": FakePush(), "webhook": FakeChannel("webhook", fallback=True)},
        OutboxSettings(),
        clock=clock,
    )


def _risk(portfolio_id: str | None, audience: Audience) -> Event:
    return Event(
        category="risk",
        title="Halted",
        body="New orders are blocked.",
        audience=audience,
        portfolio_id=portfolio_id,
    )


def test_a_paper_portfolio_event_is_never_high_urgency(state, users, book, router):
    router.publish(_risk(book.id, Audience.owner_of(book.id)))
    [row] = state.sql("SELECT urgency FROM notification_outbox")
    assert row["urgency"] == "normal"
    # Normal urgency: no fallback to the webhook either.
    assert state.sql("SELECT COUNT(*) FROM notification_deliveries")[0][0] == 0


def test_a_real_money_portfolio_event_stays_high(state, users, book, router, monkeypatch):
    monkeypatch.setattr("stonks.notify.router._app_settings", lambda: None)
    _go_live(state, book.id)
    router.publish(_risk(book.id, Audience.owner_of(book.id)))
    [row] = state.sql("SELECT urgency FROM notification_outbox")
    assert row["urgency"] == "high"
    assert [r["channel"] for r in state.sql("SELECT channel FROM notification_deliveries")] == [
        "webhook"
    ]


def test_an_event_about_no_portfolio_keeps_its_urgency(state, users, router):
    router.publish(_risk(None, Audience.users(users["alice"].id)))
    [row] = state.sql("SELECT urgency FROM notification_outbox")
    assert row["urgency"] == "high"
