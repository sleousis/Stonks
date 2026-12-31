"""Which symbols the app streams (REQ-LEAD-LIVE-2): orders and holdings of
the key holder first, then intraday portfolios, alerts and watchlists."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest

from stonks.accounts import PortfolioRepository, Role, Scope, UserRepository
from stonks.accounts.models import DEFAULT_OWNER_ID, DEFAULT_PORTFOLIO_ID
from stonks.store.state import SqliteState
from stonks.streaming.access import key_holder, may_use_live
from stonks.streaming.symbols import pick_symbols

NOW = datetime(2026, 9, 28, 15, 0, tzinfo=UTC)


@pytest.fixture
def state(tmp_path):
    st = SqliteState(tmp_path / "state.sqlite")
    st.migrate()
    yield st
    st.close()


def person(state, name: str, role: Role) -> tuple[str, str]:
    uid = (
        UserRepository(state)
        .create(display_name=name, role=role, actor="t", email=f"{name}@x.io")
        .id
    )
    book = PortfolioRepository(state).create(Scope(user_id=uid, role=role), name=f"{name}'s")
    return uid, book.id


@pytest.fixture
def ada(state) -> str:
    """The person who runs the install, so the holder of its data key."""
    return DEFAULT_OWNER_ID


def order(state, book: str, ticker: str, status: str = "pending", hours_ago: float = 0) -> None:
    at = (NOW - timedelta(hours=hours_ago)).isoformat()
    state.execute(
        "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status, created_at,"
        " updated_at, portfolio_id) VALUES (?, ?, 'buy', 1, 'market', ?, ?, ?, ?)",
        [f"o-{book}-{ticker}-{status}", ticker, status, at, at, book],
    )


def alert(state, owner: str, ticker: str, **kw) -> None:
    state.execute(
        "INSERT INTO price_alert_rules (id, owner_id, target_kind, ticker, condition, level,"
        " enabled, created_at, updated_at, trigger_mode, expires_on)"
        " VALUES (?, ?, 'ticker', ?, 'crosses_above', 1.0, ?, 'x', 'x', 'once', ?)",
        [f"pal-{ticker}", owner, ticker, int(kw.get("enabled", True)), kw.get("expires_on")],
    )


def watch(state, owner: str, tickers: list[str]) -> None:
    state.execute(
        "INSERT INTO watchlists (id, owner_id, name, tickers_json, created_at, updated_at)"
        " VALUES (?, ?, 'mine', ?, 'x', 'x')",
        [f"wl-{owner}", owner, json.dumps(tickers)],
    )


def test_the_key_holder_is_the_first_active_admin(state):
    assert key_holder(state) == DEFAULT_OWNER_ID
    bob, _ = person(state, "bob", Role.TRADER)
    eve, _ = person(state, "eve", Role.ADMIN)
    assert key_holder(state) == DEFAULT_OWNER_ID and not may_use_live(state, eve)
    state.execute("UPDATE users SET status = 'disabled' WHERE id = ?", [DEFAULT_OWNER_ID])
    assert key_holder(state) == eve and may_use_live(state, eve)
    assert not may_use_live(state, bob) and not may_use_live(state, None)


def test_the_most_useful_symbols_come_first_up_to_the_limit(state, ada):
    book = DEFAULT_PORTFOLIO_ID
    watch(state, ada, ["WATCH.US", "ORDER.US"])
    alert(state, ada, "ALERT.US")
    alert(state, ada, "OLD.US", expires_on="2026-09-01")
    alert(state, ada, "OFF.US", enabled=False)
    order(state, book, "ORDER.US")
    order(state, book, "PART.US", "partially_filled", hours_ago=30)
    order(state, book, "BOUGHT.US", "filled", hours_ago=2)
    order(state, book, "LASTWEEK.US", "filled", hours_ago=200)
    picked = pick_symbols(state, now=NOW, limit=50, intraday=["DAY.US"], extra=["FILE.US"])
    assert set(picked[:3]) == {"ORDER.US", "PART.US", "BOUGHT.US"}
    assert picked[3:] == ["DAY.US", "ALERT.US", "WATCH.US", "FILE.US"]
    assert pick_symbols(state, now=NOW, limit=3, intraday=["DAY.US"]) == picked[:3]


def test_other_people_s_lists_never_take_a_place(state):
    bob, book = person(state, "bob", Role.TRADER)
    watch(state, bob, ["BOB.US"])
    order(state, book, "BOBS.US")
    assert pick_symbols(state, now=NOW, limit=50) == []


def test_a_symbol_the_source_cannot_stream_takes_no_place(state, ada):
    watch(state, ada, ["A.XX", "B.US"])
    picked = pick_symbols(state, now=NOW, limit=1, supports=lambda t: t.endswith(".US"))
    assert picked == ["B.US"]


def test_without_anyone_the_file_s_tickers_stream(state):
    assert pick_symbols(state, now=NOW, limit=50, extra=["A.US", "A.US"]) == ["A.US"]
