"""REQ-STRAT-XA-2: retiring a strategy asks each portfolio owner who holds
its positions what to do with them (exit at the next run or keep holding).
Positions are held until the owner answers, one reminder goes out after 3
days, and each answer is logged."""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from pathlib import Path

import pytest

from stonks.accounts import (
    Mode,
    PortfolioRepository,
    Role,
    Scope,
    SubscriptionRepository,
    UserRepository,
)
from stonks.accounts.models import AccountsError, NotFound
from stonks.accounts.retirement import (
    REMIND_AFTER_DAYS,
    answer_choice,
    ask_retirement_choices,
    choice_for,
    open_choices,
    send_reminders,
)
from stonks.registry.store import StrategyRegistry
from stonks.store.state import SqliteState

NOW = "2026-01-02T15:00:00+00:00"


@pytest.fixture
def state(tmp_path):
    s = SqliteState(tmp_path / "state.sqlite")
    s.migrate()
    s.execute(
        "INSERT INTO strategies (id, class_path, params_json, status, created_at, updated_at)"
        " VALUES ('s1', 'm:C', '{}', 'active', ?, ?)",
        [NOW, NOW],
    )
    yield s
    s.close()


@pytest.fixture
def people(state):
    users = UserRepository(state)
    alice = Scope.for_user(users.create(display_name="Alice", role=Role.TRADER, actor="t"))
    bob = Scope.for_user(users.create(display_name="Bob", role=Role.TRADER, actor="t"))
    portfolios = PortfolioRepository(state)
    subs = SubscriptionRepository(state)
    books = {}
    for who, name in ((alice, "A"), (bob, "B")):
        pf = portfolios.create(who, name=name).id
        subs.subscribe(who, strategy_id="s1", mode=Mode.PAPER, portfolio_id=pf)
        books[name] = pf
    return alice, bob, books


def _stop(state, status: str) -> None:
    registry = StrategyRegistry(state=state, artifacts_dir=Path(state.path).parent / "artifacts")
    registry.set_status("s1", status, actor="t", reason="no edge left now")


def _held(state, portfolio_id: str, ticker: str, qty: float, as_of: str = "2026-01-02") -> None:
    state.execute(
        "INSERT OR IGNORE INTO tick_runs (id, started_at, status) VALUES ('t1', ?, 'ok')", [NOW]
    )
    state.execute(
        "INSERT INTO position_attribution (tick_id, portfolio_id, as_of, ticker, strategy_id,"
        " quantity, weight_share, source, created_at)"
        " VALUES ('t1', ?, ?, ?, 's1', ?, 1.0, 'decision', ?)",
        [portfolio_id, as_of, ticker, qty, NOW],
    )


def test_only_owners_whose_books_hold_positions_are_asked(state, people):
    alice, bob, books = people
    _held(state, books["A"], "UP.US", 10.0)
    _held(state, books["B"], "UP.US", 0.0)  # Bob is flat
    [asked] = ask_retirement_choices(state, "s1")
    assert (asked.portfolio_id, asked.owner_id, asked.tickers) == (
        books["A"],
        alice.user_id,
        ("UP.US",),
    )
    assert choice_for(state, books["A"], "s1") == "open"
    assert choice_for(state, books["B"], "s1") is None
    [note] = state.sql("SELECT user_id, title FROM notification_outbox")
    assert note["user_id"] == alice.user_id and "s1" in note["title"]
    # asking again opens nothing new
    assert ask_retirement_choices(state, "s1") == []


def test_the_owner_answers_once_and_the_answer_is_logged(state, people):
    alice, bob, books = people
    _held(state, books["A"], "UP.US", 10.0)
    [asked] = ask_retirement_choices(state, "s1")
    with pytest.raises(NotFound):
        answer_choice(state, bob, asked.id, "exit")
    done = answer_choice(state, alice, asked.id, "exit")
    assert done.choice == "exit" and done.answered_by == f"user:{alice.user_id}"
    assert choice_for(state, books["A"], "s1") == "exit"
    assert open_choices(state, alice) == []
    with pytest.raises(AccountsError):
        answer_choice(state, alice, asked.id, "keep")
    [audit] = state.sql(
        "SELECT actor, details_json FROM audit_log WHERE action = 'retirement_choice.answer'"
    )
    assert audit["actor"] == f"user:{alice.user_id}" and '"exit"' in audit["details_json"]
    with pytest.raises(sqlite3.IntegrityError):
        state.execute("DELETE FROM retirement_choices")


def test_one_reminder_after_three_days(state, people):
    alice, _, books = people
    _held(state, books["A"], "UP.US", 10.0)
    _stop(state, "retired")
    [asked] = ask_retirement_choices(state, "s1")
    day = date.fromisoformat(asked.asked_at[:10])
    assert REMIND_AFTER_DAYS == 3
    assert send_reminders(state, day + timedelta(days=2)) == []
    assert send_reminders(state, day + timedelta(days=3)) == [asked.id]
    assert send_reminders(state, day + timedelta(days=4)) == []
    # the ask and one reminder (retiring also tells every follower, apart from these)
    asks = "SELECT COUNT(*) FROM notification_outbox WHERE dedupe_key LIKE 'retirement_choice:%'"
    assert state.sql(asks)[0][0] == 2
    answer_choice(state, alice, asked.id, "keep")
    assert choice_for(state, books["A"], "s1") == "keep"


def test_the_reminder_hook_is_registered_and_skips_dry_runs(state, people):
    from stonks.production.hooks import TickHookContext, registered_hooks

    _, _, books = people
    _held(state, books["A"], "UP.US", 10.0)
    _stop(state, "shadow")
    [asked] = ask_retirement_choices(state, "s1")
    [hook] = [h for h in registered_hooks("tick") if h.name == "retirement_reminders"]
    later = date.fromisoformat(asked.asked_at[:10]) + timedelta(days=3)

    def ctx(dry_run: bool) -> TickHookContext:
        return TickHookContext(
            state=state, lake=None, tick_id="t", as_of=later, dry_run=dry_run, signals=None,
            portfolios={},
        )  # fmt: skip

    assert hook.run(ctx(True)) is None
    out = hook.run(ctx(False))
    assert out == {"retirement_reminders": [asked.id]}
