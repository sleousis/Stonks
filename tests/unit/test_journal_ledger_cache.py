"""The journal's ledger cache (REQ-BOOKS-PERF-3) and the review history
(REQ-BOOKS-JRN-22) at the store level."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from stonks.journal import store
from stonks.journal.ledger_cache import LedgerCache, TradeCache
from stonks.journal.trips import Ledger
from stonks.store.state import SqliteState

TS = "2026-03-02T15:00:00+00:00"


@pytest.fixture
def state(tmp_path):
    with SqliteState(tmp_path / "state.sqlite") as s:
        s.migrate()
        owner = s.sql("SELECT id FROM users ORDER BY created_at LIMIT 1")[0]["id"]
        s.execute(
            "INSERT INTO portfolios (id, owner_id, name, kind, created_at)"
            " VALUES ('pf', ?, 'pf', 'simulated', ?)",
            [owner, TS],
        )
        yield s


def _fill(state: SqliteState, cid: str, side: str, price: float = 100.0) -> int:
    state.execute(
        "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status, created_at,"
        " updated_at, portfolio_id, origin) VALUES (?, 'X.US', ?, 10, 'market', 'filled', ?,"
        " ?, 'pf', 'manual')",
        [cid, side, TS, TS],
    )
    cur = state.execute(
        "INSERT INTO fills (order_client_id, ticker, quantity, price, fee, filled_at,"
        " portfolio_id) VALUES (?, 'X.US', 10, ?, 0, ?, 'pf')",
        [cid, price, TS],
    )
    return int(cur.lastrowid or 0)


def test_the_ledger_is_built_once_until_a_fill_changes_it(state):
    cache = LedgerCache()
    _fill(state, "b1", "buy")
    first = cache.ledger(state, "s", "pf")
    assert cache.ledger(state, "s", "pf") is first
    assert cache.builds == 1
    _fill(state, "s1", "sell", 110.0)
    second = cache.ledger(state, "s", "pf")
    assert cache.builds == 2 and len(second.fills) == 2


def test_an_order_update_builds_again(state):
    cache = LedgerCache()
    _fill(state, "b1", "buy")
    cache.ledger(state, "s", "pf")
    state.execute("UPDATE orders SET updated_at = '2026-03-03T00:00:00+00:00'")
    cache.ledger(state, "s", "pf")
    assert cache.builds == 2
    cache.ledger(state, "s", "pf")
    assert cache.builds == 2


def test_books_of_other_state_files_never_mix(state):
    cache = LedgerCache(max_books=1)
    _fill(state, "b1", "buy")
    cache.ledger(state, "one", "pf")
    cache.ledger(state, "two", "pf")
    cache.ledger(state, "one", "pf")
    assert cache.builds == 3  # the oldest book left the cache


def test_each_save_adds_a_review_version(state):
    trade = _fill(state, "b1", "buy")
    for text in ("first", "second"):
        store.save_annotation(
            state,
            "pf",
            trade,
            playbook_id=None,
            followed_plan=None,
            review=text,
            tags=["Breakout"],
            mistakes=[],
            actor="user:u",
        )
    history = store.review_history(state, "pf", trade)
    assert [(v.version, v.review, v.tags) for v in history] == [
        (2, "second", ("breakout",)),
        (1, "first", ("breakout",)),
    ]
    assert store.load_annotations(state, "pf")[trade].review == "second"


def test_a_corrected_fee_and_a_stage_move_build_again(state):
    cache = LedgerCache()
    _fill(state, "b1", "buy")
    cache.ledger(state, "s", "pf")
    state.execute("UPDATE fills SET fee = 1.25")
    assert cache.ledger(state, "s", "pf").fills[0].fee == 1.25
    state.execute(
        "INSERT INTO live_stage_changes (portfolio_id, from_stage, to_stage, direction, actor,"
        " reason, gate_report_json, created_at) VALUES ('pf', 'sim_paper', 'gateway_readonly',"
        " 'promote', 't', 'soak', '{}', ?)",
        [TS],
    )
    cache.ledger(state, "s", "pf")
    assert cache.builds == 3


def test_built_trades_are_kept_for_a_minute_and_the_same_inputs():
    cache = TradeCache()
    now = datetime(2026, 3, 2, 23, 59, 30, tzinfo=UTC)
    ledger, other = Ledger(fills=()), Ledger(fills=())

    def builds(ledger=ledger, basis=("bars",), at=now) -> int:
        before = cache.builds
        cache.trades("book", ledger, basis, at, list)
        return cache.builds - before

    assert builds() == 1
    assert builds(at=now + timedelta(seconds=20)) == 0
    assert builds(at=now + timedelta(seconds=40)) == 1  # another day
    assert builds(at=now + timedelta(seconds=101)) == 1  # over a minute later
    assert builds(basis=("new bars",), at=now + timedelta(seconds=102)) == 1
    assert builds(ledger=other, basis=("new bars",), at=now + timedelta(seconds=103)) == 1


def test_trades_past_their_minute_leave_the_memory():
    cache = TradeCache()
    now = datetime(2026, 3, 2, 12, tzinfo=UTC)
    ledger = Ledger(fills=())
    cache.trades("old", ledger, (), now, list)
    cache.trades("recent", ledger, (), now + timedelta(seconds=30), list)
    cache.trades("new", ledger, (), now + timedelta(seconds=61), list)
    assert set(cache._books) == {"recent", "new"}
