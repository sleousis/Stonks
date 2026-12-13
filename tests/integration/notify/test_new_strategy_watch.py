"""The closer watch on a newly approved strategy (REQ-STRAT-MON-6): for its
first ten trading days the approving admin hears of every live fill and
every risk rule hit, without any other person's holdings."""

from __future__ import annotations

from datetime import UTC, date, datetime
from types import SimpleNamespace

import pytest

from stonks.accounts import PortfolioRepository, Scope
from stonks.core.types import Fill, Order
from stonks.execution.reconcile import reconcile_orders
from stonks.production.hooks import PortfolioHookContext, registered_hooks, run_portfolio_hooks
from stonks.production.live.stages import change_stage
from stonks.production.new_strategy_watch import hits_by_strategy, notify_rule_hits, watched
from stonks.production.new_strategy_watch_settings import NewStrategyWatchSettings
from stonks.production.rules import RiskAdjustment

APPROVED = "2026-01-02T15:00:00+00:00"  # a Friday
MONDAY = date(2026, 1, 5)  # the first trading day after it
LAST_DAY = date(2026, 1, 16)  # the tenth
FILLED_AT = datetime(2026, 1, 5, 15, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _paper_by_default(monkeypatch):
    monkeypatch.setattr("stonks.notify.router._app_settings", lambda: None)


def _approve(state, sid: str, actor: str, *, at: str = APPROVED, status: str = "active") -> None:
    state.execute(
        "INSERT INTO strategies (id, class_path, params_json, status, created_at, updated_at)"
        " VALUES (?, 'x.Momentum', '{}', ?, 'x', 'x')",
        [sid, status],
    )
    state.execute(
        "INSERT INTO status_changes (strategy_id, kind, from_status, to_status, actor, reason,"
        " override, created_at) VALUES (?, 'status', 'shadow', 'active', ?, 'ok', 0, ?)",
        [sid, actor, at],
    )


@pytest.fixture
def ada(users) -> str:
    return users["admin"].id


@pytest.fixture
def book(state, users):
    return PortfolioRepository(state).create(Scope.for_user(users["alice"]), name="Main")


def _go_live(state, portfolio_id: str) -> None:
    for to in ("gateway_readonly", "broker_paper", "live_small"):
        change_stage(
            state, portfolio_id, to,  # type: ignore[arg-type]
            actor="user:test", reason="test", gate_report={"target": to, "passed": True},
        )  # fmt: skip


def _fill_one(state, portfolio_id: str, client_id: str, strategy_id: str | None) -> None:
    state.execute(
        "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status,"
        " created_at, updated_at, portfolio_id, strategy_id)"
        " VALUES (?, 'AAPL.US', 'buy', 10, 'market', 'pending', 'x', 'x', ?, ?)",
        [client_id, portfolio_id, strategy_id],
    )
    fill = Fill(
        order_client_id=client_id, ticker="AAPL.US", quantity=10, price=100.0, fee=0.0,
        filled_at=FILLED_AT, side="buy",
    )  # fmt: skip
    broker = SimpleNamespace(reconcile=lambda: [fill])
    reconcile_orders(broker, state, now=FILLED_AT, portfolio_id=portfolio_id)  # type: ignore[arg-type]


def _outbox(state, user_id: str) -> list[dict]:
    rows = state.sql("SELECT * FROM notification_outbox WHERE user_id = ? ORDER BY id", [user_id])
    return [dict(r) for r in rows]


def _hit(rule="max_weight_per_ticker", ticker="AAPL.US", side="buy") -> RiskAdjustment:
    return RiskAdjustment(ticker, side, rule, 10, 4, "position would be 12,000 USD")


def _pipeline(*orders: tuple[str, str], decided_by=None, attribution=None):
    proposed = [
        Order(client_id=f"{s}-{t}", ticker=t, side="buy", quantity=1, strategy_id=s)
        for t, s in orders
    ]
    return SimpleNamespace(
        proposed=proposed, attribution=attribution or {}, decided_by=decided_by, adjustments=[]
    )


# ---- who is watched, by whom and how long ----------------------------------------------


def test_the_watch_lasts_ten_trading_days_after_the_approval(state, users, ada):
    _approve(state, "new", f"user:{ada}")
    assert watched(state, ["new"], date(2026, 1, 2))["new"].audience.user_ids == (ada,)
    assert "new" in watched(state, ["new"], LAST_DAY)
    assert watched(state, ["new"], date(2026, 1, 20)) == {}  # Monday the 19th is a holiday
    assert watched(state, ["new"], LAST_DAY, NewStrategyWatchSettings(sessions=9)) == {}
    assert watched(state, ["new"], MONDAY, NewStrategyWatchSettings(enabled=False)) == {}
    assert watched(state, [], MONDAY) == {} and watched(state, ["other"], MONDAY) == {}


def test_a_retired_strategy_is_not_watched(state, users, ada):
    _approve(state, "gone", f"user:{ada}", status="retired")
    assert watched(state, ["gone"], MONDAY) == {}


def test_a_new_approval_starts_the_watch_again(state, users, ada):
    _approve(state, "back", f"user:{ada}", at="2025-06-02T15:00:00+00:00")
    assert watched(state, ["back"], MONDAY) == {}
    state.execute(
        "INSERT INTO status_changes (strategy_id, kind, from_status, to_status, actor, reason,"
        " override, created_at) VALUES ('back', 'status', 'shadow', 'active', ?, 'ok', 0, ?)",
        [f"user:{ada}", APPROVED],
    )
    assert "back" in watched(state, ["back"], MONDAY)


@pytest.mark.parametrize("who", ["cli:operator", "alice"])
def test_without_an_approving_admin_every_admin_watches(state, users, who):
    actor = f"user:{users['alice'].id}" if who == "alice" else who
    _approve(state, "new", actor)
    assert watched(state, ["new"], MONDAY)["new"].audience.kind == "admins"


# ---- fills -------------------------------------------------------------------------------


def test_a_live_fill_reaches_the_owner_and_the_approving_admin(state, users, ada, book):
    _approve(state, "new", f"user:{ada}")
    _go_live(state, book.id)
    _fill_one(state, book.id, "o1", "new")
    _fill_one(state, book.id, "manual", None)

    assert len(_outbox(state, users["alice"].id)) == 2
    [row] = _outbox(state, ada)
    assert (row["category"], row["urgency"], row["strategy_id"]) == ("fill", "normal", "new")
    assert row["title"].startswith("LIVE")
    assert row["deep_link"] == "/strategies/new"
    assert "approved on 2026-01-02" in row["body"]
    # nothing of the owner's book: no portfolio, ticker, quantity or price
    text = f"{row['title']} {row['body']}"
    assert row["portfolio_id"] is None
    assert not any(word in text for word in ("Main", "AAPL", "Alice", "100"))


def test_an_admin_who_owns_the_book_hears_of_an_order_once(state, users, ada):
    own = PortfolioRepository(state).create(Scope.for_user(users["admin"]), name="Mine")
    _approve(state, "new", f"user:{ada}")
    _go_live(state, own.id)
    _fill_one(state, own.id, "o1", "new")
    assert [r["dedupe_key"] for r in _outbox(state, ada)] == ["fill:o1"]


def test_a_paper_fill_tells_nobody(state, users, ada, book):
    _approve(state, "new", f"user:{ada}")
    _fill_one(state, book.id, "o1", "new")
    assert _outbox(state, ada) == []


# ---- rule hits ---------------------------------------------------------------------------


def test_a_rule_hit_reaches_the_approving_admin_once_a_day(state, users, ada, book):
    _approve(state, "new", f"user:{ada}")
    _approve(state, "old", f"user:{ada}", at="2025-06-02T15:00:00+00:00")
    pipeline = _pipeline(("AAPL.US", "new"), ("MSFT.US", "new"), ("TSLA.US", "old"))
    hits = [_hit(), _hit(ticker="MSFT.US"), _hit("cash_buffer"), _hit(ticker="TSLA.US")]
    for _ in range(2):
        notify_rule_hits(state, book.id, hits, pipeline, on=MONDAY)  # type: ignore[arg-type]

    rows = _outbox(state, ada)
    assert [r["body"].split(".")[0] for r in rows] == [
        "Cash buffer changed or dropped 1 order",
        "Max weight per ticker changed or dropped 2 orders",
    ]
    assert {(r["category"], r["urgency"], r["level"]) for r in rows} == {
        ("risk", "normal", "warning")
    }
    assert all(r["title"].startswith("PAPER") and "12,000" not in r["body"] for r in rows)
    assert _outbox(state, users["alice"].id) == []
    # other orders hit by the same rule later that day are news
    notify_rule_hits(state, book.id, [_hit(ticker="MSFT.US")], pipeline, on=MONDAY)  # type: ignore[arg-type]
    assert len(_outbox(state, ada)) == 3


def test_a_hit_belongs_to_the_strategies_behind_the_order():
    hit = _hit()
    shared = _pipeline(("AAPL.US", "a"), attribution={"AAPL.US": {"b": 1.0}})
    assert set(hits_by_strategy([hit], shared)) == {"a", "b"}  # type: ignore[arg-type]
    winner = _pipeline(decided_by="w")
    assert set(hits_by_strategy([hit], winner)) == {"w"}  # type: ignore[arg-type]
    assert set(hits_by_strategy([hit], _pipeline(), ["x", "y"])) == {"x", "y"}  # type: ignore[arg-type]
    assert hits_by_strategy([hit], None) == {}


def test_the_tick_hook_reports_every_pass_of_the_rules(state, users, ada, book):
    assert "new_strategy_watch" in {h.name for h in registered_hooks("portfolio")}
    _approve(state, "new", f"user:{ada}")
    context = PortfolioHookContext(
        state=state, tick_id="t1", as_of=MONDAY, portfolio_id=book.id,
        portfolio=SimpleNamespace(positions={}, cash=0.0), prices={}, pipeline=None, outcomes=[],  # type: ignore[arg-type]
        subscription_ids={"new": "sub_1"}, adjustments=(_hit(),),
    )  # fmt: skip
    with state.transaction():
        assert "hook_errors" not in run_portfolio_hooks(context)
    assert len(_outbox(state, ada)) == 1


def test_a_broken_router_never_raises(state, users, ada, book, monkeypatch):
    _approve(state, "new", f"user:{ada}")
    _go_live(state, book.id)

    def boom(*_a, **_k):
        raise RuntimeError("router down")

    monkeypatch.setattr("stonks.production.new_strategy_watch._publisher", boom)
    assert notify_rule_hits(state, book.id, [_hit()], _pipeline(("AAPL.US", "new")), on=MONDAY) == 0  # type: ignore[arg-type]
    _fill_one(state, book.id, "o1", "new")
    assert state.sql("SELECT COUNT(*) FROM fills")[0][0] == 1
