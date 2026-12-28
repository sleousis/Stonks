"""Halts on real money vs paper (owner decisions PORT3, PORT4, PORT5 of
2026-12-06): a paper resume needs only a reason, a real-money resume keeps
the typed words and a fresh second factor, clearing a halt on a real-money
book needs a fresh second factor, and a trader stops one strategy in their
own portfolios."""

from __future__ import annotations

import sqlite3

import pydantic
import pytest

from stonks.accounts import PortfolioRepository, Role, Scope, UserRepository
from stonks.app.errors import ConflictError, NotFoundError, ValidationError
from stonks.app.halts import (
    RESUME_PHRASE,
    ClearHaltRequest,
    HaltService,
    KillSwitchRequest,
    ResumeRequest,
    StrategyStopRequest,
)
from stonks.auth import Principal, StepUpRequired
from stonks.auth.principal import ROLE_SCOPES
from stonks.production.halts import trip_halt
from stonks.production.live.stages import change_stage
from stonks.production.strategy_stops import gate_stopped, stopped_strategies
from stonks.store.state import SqliteState
from tests.integration.app.test_api import AUTH
from tests.integration.app.test_halts import CheckedBroker


@pytest.fixture
def halts(services) -> HaltService:
    return HaltService(services.context)


def _follow(state: SqliteState, user_id: str, pid: str, strategy: str = "bah_active") -> None:
    state.execute(
        "INSERT INTO subscriptions (id, user_id, strategy_id, portfolio_id, mode,"
        " created_at, updated_at) VALUES (?, ?, ?, ?, 'paper', 'x', 'x')",
        [f"sub_{pid}_{strategy}", user_id, strategy, pid],
    )


@pytest.fixture
def people(settings, services):
    with SqliteState(settings.state.path) as state:
        users = UserRepository(state)
        trader = Scope.for_user(users.create(display_name="T", role=Role.TRADER, actor="t"))
        other = Scope.for_user(users.create(display_name="O", role=Role.TRADER, actor="t"))
        repo = PortfolioRepository(state)
        paper = repo.create(trader, name="Paper book").id
        live = repo.create(trader, name="Live book", kind="broker").id
        for stage in ("gateway_readonly", "broker_paper", "live_small"):
            change_stage(
                state,
                live,
                stage,
                actor="t",
                reason="setup",
                gate_report={"target": stage, "passed": True},
            )
        _follow(state, trader.user_id or "", paper)
        _follow(state, trader.user_id or "", live)
    return {"trader": trader, "other": other, "paper": paper, "live": live}


def _principal(scope: Scope, *, via: str = "session", fresh: bool = False) -> Principal:
    return Principal.create(
        user_id=scope.user_id,
        kind=scope.kind,
        role=scope.role,
        scopes=ROLE_SCOPES[scope.role],
        mfa_fresh=fresh,
        via=via,
    )


def _kill(halts, scope, pid) -> int:
    return halts.engage_kill(
        scope, KillSwitchRequest(scope="portfolio", portfolio_id=pid, reason="r")
    ).id


# ---- resume (PORT3) ---------------------------------------------------------------


def test_a_paper_resume_needs_a_reason_only(halts, people):
    """REQ-PORT-HALT-10: no typed words and no fresh code on paper."""
    halt_id = _kill(halts, people["trader"], people["paper"])
    token = _principal(people["trader"], via="token")
    view = halts.resume_kill(token, halt_id, ResumeRequest(reason="back"))
    assert view.active is False


def test_a_real_money_resume_keeps_the_typed_words_and_a_fresh_code(services, people):
    """REQ-PORT-HALT-10, REQ-EXEC-HALT-4: the live ritual stays."""
    halts = HaltService(
        services.context, brokers=lambda pid: CheckedBroker() if pid == people["live"] else None
    )
    trader = people["trader"]
    halt_id = _kill(halts, trader, people["live"])
    assert halts.get(trader, halt_id).real_money is True
    body = ResumeRequest(confirmation=RESUME_PHRASE, reason="back")
    with pytest.raises(StepUpRequired):
        halts.resume_kill(_principal(trader, via="token"), halt_id, body)
    with pytest.raises(StepUpRequired):
        halts.resume_kill(_principal(trader, fresh=False), halt_id, body)
    with pytest.raises(ValidationError, match=RESUME_PHRASE):
        halts.resume_kill(_principal(trader, fresh=True), halt_id, ResumeRequest(reason="back"))
    view = halts.resume_kill(_principal(trader, fresh=True), halt_id, body)
    assert view.active is False


def test_a_live_book_whose_broker_cannot_be_opened_is_resumed_knowingly(halts, people):
    """The book is linked to no account, so no check of it can pass. The
    owner may still resume it alone, by saying so (REQ-EXEC-HALT-4)."""
    trader = people["trader"]
    halt_id = _kill(halts, trader, people["live"])
    body = ResumeRequest(confirmation=RESUME_PHRASE, reason="back")
    with pytest.raises(ConflictError, match="gateway up"):
        halts.resume_kill(_principal(trader, fresh=True), halt_id, body)
    knowingly = body.model_copy(update={"override_checks": True})
    view = halts.resume_kill(_principal(trader, fresh=True), halt_id, knowingly)
    assert view.active is False


def test_a_user_switch_over_a_live_book_is_real_money(halts, people):
    trader = people["trader"]
    view = halts.engage_kill(trader, KillSwitchRequest(scope="user", reason="away"))
    assert view.real_money is True
    with pytest.raises(StepUpRequired):
        halts.resume_kill(
            _principal(trader, via="token"),
            view.id,
            ResumeRequest(confirmation=RESUME_PHRASE, reason="back"),
        )


# ---- clear (PORT4) ----------------------------------------------------------------


@pytest.mark.parametrize("kind", ["broker_drift", "runaway", "drawdown"])
def test_clearing_a_real_money_halt_needs_a_fresh_code(halts, people, settings, kind):
    """REQ-PORT-HALT-19, REQ-EXEC-HALT-5."""
    trader = people["trader"]
    with SqliteState(settings.state.path) as state:
        halt, _ = trip_halt(state, kind, reason="x", actor="system", portfolio_id=people["live"])
    with pytest.raises(StepUpRequired):
        halts.clear(_principal(trader, via="token"), halt.id, ClearHaltRequest(reason="ok"))
    with pytest.raises(StepUpRequired):
        halts.clear(_principal(trader), halt.id, ClearHaltRequest(reason="ok"))
    view = halts.clear(_principal(trader, fresh=True), halt.id, ClearHaltRequest(reason="ok"))
    assert view.active is False


def test_clearing_a_paper_halt_needs_no_fresh_code(halts, people, settings):
    trader = people["trader"]
    with SqliteState(settings.state.path) as state:
        halt, _ = trip_halt(
            state, "drawdown", reason="x", actor="system", portfolio_id=people["paper"]
        )
    view = halts.clear(_principal(trader, via="token"), halt.id, ClearHaltRequest(reason="ok"))
    assert view.active is False


# ---- one strategy (PORT5) ---------------------------------------------------------


def test_a_trader_stops_one_strategy_in_every_portfolio_that_follows_it(halts, people, settings):
    """REQ-PORT-HALT-23."""
    trader = people["trader"]
    stops = halts.stop_strategy(
        _principal(trader, via="token"),
        StrategyStopRequest(strategy_id="bah_active", reason="odd fills"),
    )
    assert sorted(s.portfolio_id for s in stops) == sorted([people["paper"], people["live"]])
    again = halts.stop_strategy(trader, StrategyStopRequest(strategy_id="bah_active", reason="x"))
    assert {s.id for s in again} == {s.id for s in stops}
    with SqliteState(settings.state.path) as state:
        assert stopped_strategies(state, [people["paper"]]) == {"bah_active"}
        audit = state.sql(
            "SELECT COUNT(*) AS n FROM audit_log WHERE action = ?", ["strategy_stop.engage"]
        )
    assert audit[0]["n"] == 2
    assert [s.strategy_id for s in halts.strategy_stops(people["other"])] == []


def test_stopping_a_strategy_stops_its_sliced_parents_at_once(services, people, settings):
    """REQ-PORT-HALT-23: the stop reaches a parent the algo worker is
    sending in parts: its planned slices are skipped there and then."""
    from datetime import UTC, datetime

    from stonks.core.types import Order
    from stonks.production.algo_slices import get_parent, start_parent

    now = datetime(2026, 3, 18, 13, 0, tzinfo=UTC)
    window = {"start": "2026-03-18T13:30:00+00:00", "end": "2026-03-18T14:30:00+00:00"}
    algo = {"name": "twap", "params": {"slices": 2}, "window": window}
    with SqliteState(settings.state.path) as state:
        for cid, strategy in (("p_stop", "bah_active"), ("p_keep", "other_one")):
            order = Order(client_id=cid, ticker="AAPL.US", side="buy", quantity=10.0,
                          strategy_id=strategy, algo=algo)  # fmt: skip
            start_parent(state, order, portfolio_id=people["live"], ticket_id=None, now=now)
    halts = HaltService(services.context, brokers=lambda _pid: None)
    halts.stop_strategy(
        people["trader"],
        StrategyStopRequest(strategy_id="bah_active", portfolio_id=people["live"], reason="x"),
    )
    with SqliteState(settings.state.path) as state:
        stopped, kept = get_parent(state, "p_stop"), get_parent(state, "p_keep")
    assert stopped.state == "cancelled"
    assert (stopped.state_reason or "").startswith("stopped by strategy stop")
    assert [s["status"] for s in stopped.slices] == ["skipped", "skipped"]
    assert kept.state == "accepted" and kept.state_reason is None


def test_a_strategy_nobody_of_mine_follows_cannot_be_stopped(halts, people):
    with pytest.raises(ValidationError, match="follows"):
        halts.stop_strategy(
            people["trader"], StrategyStopRequest(strategy_id="momentum", reason="x")
        )
    with pytest.raises(NotFoundError):
        halts.stop_strategy(
            people["other"],
            StrategyStopRequest(
                strategy_id="bah_active", portfolio_id=people["paper"], reason="not mine"
            ),
        )


def test_resuming_a_strategy_on_real_money_needs_a_fresh_code(halts, people):
    trader = people["trader"]
    stops = {
        s.portfolio_id: s
        for s in halts.stop_strategy(
            trader, StrategyStopRequest(strategy_id="bah_active", reason="x")
        )
    }
    paper, live = stops[people["paper"]], stops[people["live"]]
    assert live.real_money and not paper.real_money
    token = _principal(trader, via="token")
    assert halts.resume_strategy(token, paper.id, ClearHaltRequest(reason="ok")).active is False
    with pytest.raises(StepUpRequired):
        halts.resume_strategy(token, live.id, ClearHaltRequest(reason="ok"))
    with pytest.raises(NotFoundError):
        halts.resume_strategy(people["other"], live.id, ClearHaltRequest(reason="ok"))
    done = halts.resume_strategy(
        _principal(trader, fresh=True), live.id, ClearHaltRequest(reason="ok")
    )
    assert done.active is False and done.cleared_by == trader.actor
    with pytest.raises(ValidationError, match="already"):
        halts.resume_strategy(trader, live.id, ClearHaltRequest(reason="again"))


def test_strategy_stops_are_append_only(halts, people, settings):
    halts.stop_strategy(people["trader"], StrategyStopRequest(strategy_id="bah_active", reason="x"))
    with SqliteState(settings.state.path) as state:
        with pytest.raises(sqlite3.DatabaseError):
            state.execute("DELETE FROM strategy_stops")
        with pytest.raises(sqlite3.DatabaseError):
            state.execute("UPDATE strategy_stops SET reason = 'other'")


def test_the_gate_drops_opening_orders_and_keeps_exits():
    from stonks.core.types import Order

    buy = Order(client_id="a", ticker="AAA", side="buy", quantity=1, strategy_id="s1")
    sell = Order(client_id="b", ticker="BBB", side="sell", quantity=1, strategy_id="s1")
    other = Order(client_id="c", ticker="CCC", side="buy", quantity=1, strategy_id="s2")
    kept, dropped = gate_stopped([buy, sell, other], {"s1"})
    assert kept == [sell, other] and dropped == [buy]
    assert gate_stopped([buy], set()) == ([buy], [])


# ---- REST ---------------------------------------------------------------------------


def test_the_strategy_stop_routes(client, people, settings):
    from stonks.api.deps import current_principal

    trader = people["trader"]
    client.app.dependency_overrides[current_principal] = lambda: _principal(trader, via="token")
    try:
        r = client.post(
            "/api/halts/strategy-stops",
            json={"strategy_id": "bah_active", "portfolio_id": people["paper"], "reason": "r"},
            headers=AUTH,
        )
        assert r.status_code == 201, r.text
        [stop] = r.json()
        listed = client.get("/api/halts/strategy-stops", headers=AUTH).json()
        assert [s["id"] for s in listed["items"]] == [stop["id"]]
        ok = client.post(
            f"/api/halts/strategy-stops/{stop['id']}/resume", json={"reason": "fine"}, headers=AUTH
        )
        assert ok.status_code == 200 and ok.json()["active"] is False
        assert client.get("/api/halts/strategy-stops", headers=AUTH).json()["total"] == 0
    finally:
        client.app.dependency_overrides.clear()


# ---- intraday halts on a live book (REQ-ADV-IRISK-10) --------------------------------


@pytest.fixture
def engine_book(services, people):
    """The live portfolio trades an intraday engine book."""
    from stonks.engine.settings import EngineBookSettings

    base = services.context.base_settings
    base.engine.books = [
        EngineBookSettings(id="bars", portfolio_id=people["live"], strategies=["x"])
    ]
    services.context.invalidate_settings()
    return "bars"


def _admin(settings, name: str) -> Scope:
    with SqliteState(settings.state.path) as state:
        return Scope.for_user(
            UserRepository(state).create(display_name=name, role=Role.ADMIN, actor="t")
        )


@pytest.mark.parametrize("kind", ["intraday_loss", "runaway"])
def test_clearing_an_intraday_halt_on_a_live_book(halts, people, settings, engine_book, kind):
    """The portfolio's trader or an admin, a reason, a fresh second factor,
    and an audit_log row. Another trader cannot see the halt at all."""
    trader, other = people["trader"], people["other"]
    with SqliteState(settings.state.path) as state:
        halt, _ = trip_halt(
            state, kind, reason="engine", actor="service:intraday", portfolio_id=people["live"]
        )
    admin = _admin(settings, "A")
    with pytest.raises(pydantic.ValidationError):
        ClearHaltRequest(reason="")
    with pytest.raises(NotFoundError):
        halts.clear(_principal(other, fresh=True), halt.id, ClearHaltRequest(reason="not mine"))
    with pytest.raises(StepUpRequired):
        halts.clear(_principal(trader, via="token"), halt.id, ClearHaltRequest(reason="ok"))
    with pytest.raises(StepUpRequired):
        halts.clear(_principal(admin), halt.id, ClearHaltRequest(reason="ok"))
    view = halts.clear(
        _principal(trader, fresh=True), halt.id, ClearHaltRequest(reason="loss explained")
    )
    assert view.active is False
    with SqliteState(settings.state.path) as state:
        rows = state.sql(
            "SELECT actor, action, details_json FROM audit_log"
            " WHERE action = 'risk_halt.clear' AND target_id = ?",
            [str(halt.id)],
        )
    assert len(rows) == 1
    assert trader.user_id in rows[0]["actor"]
    assert "loss explained" in rows[0]["details_json"]


def test_an_admin_clears_an_intraday_halt_on_a_live_engine_book(
    halts, people, settings, engine_book
):
    with SqliteState(settings.state.path) as state:
        halt, _ = trip_halt(
            state, "intraday_loss", reason="engine", actor="service:intraday",
            portfolio_id=people["live"],
        )  # fmt: skip
    admin = _admin(settings, "A2")
    view = halts.clear(_principal(admin, fresh=True), halt.id, ClearHaltRequest(reason="checked"))
    assert view.active is False


def test_an_admin_does_not_see_halts_on_a_book_without_an_engine(halts, people, settings):
    with SqliteState(settings.state.path) as state:
        halt, _ = trip_halt(
            state, "drawdown", reason="x", actor="system", portfolio_id=people["live"]
        )
    admin = _admin(settings, "A3")
    with pytest.raises(NotFoundError):
        halts.clear(_principal(admin, fresh=True), halt.id, ClearHaltRequest(reason="no"))
