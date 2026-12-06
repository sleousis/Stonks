"""The ``risk_halts`` trade gate (BL-28, 12.6): open halts and the circuit
breaker stop a portfolio's new orders before they reach its broker."""

from __future__ import annotations

import json
from datetime import date, timedelta

from stonks.production.halts import active_halts, clear_halt, list_halts, trip_halt
from stonks.production.hooks import GateContext, registered_gates
from stonks.production.hooks.risk_halts import RiskHaltGate
from stonks.store.state import SqliteState
from tests.fixtures.risk_rules import policy

AS_OF = date(2025, 6, 10)
PF = "pf_default"
OWNER = "usr_owner"
BREAKER = policy(circuit_breaker={"max_month_loss": 0.06, "max_drawdown_halt": 0.20})


def _ctx(state, *, pf=PF, owner=OWNER, dry_run=False, pol=None, as_of=AS_OF) -> GateContext:
    return GateContext(
        state=state, as_of=as_of, portfolio_id=pf, owner_id=owner, dry_run=dry_run, policy=pol
    )


def _snapshots(state, start: date, values: list[float], pf: str = PF) -> None:
    for i, v in enumerate(values):
        day = start + timedelta(days=i)
        state.execute(
            "INSERT INTO portfolio_snapshots (taken_at, cash, positions_json, total_value,"
            " as_of, portfolio_id) VALUES (?, ?, ?, ?, ?, ?)",
            [f"{day.isoformat()}T21:00:00+00:00", v, json.dumps({}), v, day.isoformat(), pf],
        )


def test_the_gate_is_registered():
    assert "risk_halts" in [g.name for g in registered_gates()]


def test_no_halt_lets_the_book_trade(state):
    assert RiskHaltGate().check(_ctx(state)) is None


def test_a_global_kill_switch_stops_every_order(state):
    trip_halt(state, "kill", reason="stop", actor="user:usr_owner", scope="global", halt="all")
    verdict = RiskHaltGate().check(_ctx(state, pf="pf_other", owner="usr_x"))
    assert verdict is not None and verdict.halt == "all"
    assert "kill" in verdict.reason and "stop" in verdict.reason


def test_a_user_kill_switch_covers_only_that_users_books(state):
    trip_halt(
        state, "kill", reason="mine", actor="user:usr_a", scope="user", user_id="usr_a", halt="all"
    )
    assert RiskHaltGate().check(_ctx(state, pf="pf_a", owner="usr_a")).halt == "all"
    assert RiskHaltGate().check(_ctx(state, pf="pf_b", owner="usr_b")) is None


def test_a_flatten_kill_switch_lets_sells_through(state):
    trip_halt(state, "kill", reason="flatten", actor="user:usr_owner", portfolio_id=PF, halt="buys")
    assert RiskHaltGate().check(_ctx(state)).halt == "buys"


def test_all_beats_buys(state):
    trip_halt(state, "drawdown", reason="dd", actor="system", portfolio_id=PF)
    trip_halt(state, "kill", reason="k", actor="user:usr_owner", scope="global", halt="all")
    verdict = RiskHaltGate().check(_ctx(state))
    assert verdict.halt == "all" and "drawdown" in verdict.reason


def test_the_breaker_trips_persists_and_notifies(state):
    _snapshots(state, date(2025, 6, 2), [10_000.0, 9_700.0, 9_300.0])
    verdict = RiskHaltGate().check(_ctx(state, pol=BREAKER))
    assert verdict is not None and verdict.halt == "buys" and "month_loss" in verdict.reason
    [halt] = active_halts(state, AS_OF, portfolio_id=PF)
    assert (halt.kind, halt.expires_on, halt.tripped_by) == (
        "month_loss",
        date(2025, 7, 1),
        "system",
    )
    assert state.sql("SELECT COUNT(*) FROM notification_outbox")[0][0] == 1
    # the next tick sees the open halt and notifies nobody again
    RiskHaltGate().check(_ctx(state, pol=BREAKER))
    assert state.sql("SELECT COUNT(*) FROM notification_outbox")[0][0] == 1


def test_the_breaker_in_a_dry_run_halts_without_writing(state):
    _snapshots(state, date(2025, 6, 2), [10_000.0, 9_300.0])
    verdict = RiskHaltGate().check(_ctx(state, pol=BREAKER, dry_run=True))
    assert verdict is not None and verdict.halt == "buys"
    assert list_halts(state, include_cleared=True) == []


def test_without_a_policy_the_breaker_is_not_evaluated(state):
    _snapshots(state, date(2025, 6, 2), [10_000.0, 9_000.0])
    assert RiskHaltGate().check(_ctx(state)) is None


def test_the_latched_drawdown_stays_until_cleared_then_does_not_retrip(state):
    _snapshots(state, date(2025, 4, 1), [10_000.0, 7_900.0])
    _snapshots(state, date(2025, 6, 1), [8_000.0, 8_100.0])
    gate = RiskHaltGate()
    assert "drawdown" in gate.check(_ctx(state, pol=BREAKER)).reason
    later = date(2025, 7, 15)
    assert gate.check(_ctx(state, pol=BREAKER, as_of=later)) is not None  # latched
    [halt] = active_halts(state, later, portfolio_id=PF)
    clear_halt(state, halt.id, actor="user:usr_owner", reason="reviewed")
    assert gate.check(_ctx(state, pol=BREAKER, as_of=later)) is None


def test_without_the_table_the_gate_halts_nothing(tmp_path):
    s = SqliteState(tmp_path / "bare.sqlite")
    try:
        assert RiskHaltGate().check(_ctx(s)) is None  # no table: nothing to enforce
    finally:
        s.close()


def test_a_kill_switch_stops_the_tick(tmp_path, lake_trending):
    from stonks.core.protocols import SurvivalReport
    from stonks.production.tick import TickSettings, run_tick
    from stonks.registry.store import StrategyRegistry
    from stonks.strategies.examples.buy_and_hold import BuyAndHold
    from tests.fixtures.governance import seed_status

    s = SqliteState(tmp_path / "state.sqlite")
    s.migrate()
    try:
        registry = StrategyRegistry(state=s, artifacts_dir=tmp_path / "artifacts")
        registry.register(
            BuyAndHold({"ticker": "UP.US", "allocation": 0.4}),
            reports=[SurvivalReport(test_id="oos", passed=True, metrics={})],
            strategy_id="bh_up",
        )
        seed_status(registry, "bh_up", "active")
        trip_halt(s, "kill", reason="panic", actor="user:usr_owner", scope="global", halt="all")
        settings = TickSettings(universe=["UP.US"], initial_cash=10_000.0)
        result = run_tick(s, lake_trending, registry, settings, as_of=date(2026, 3, 20))
        assert result.orders_placed == 0 and s.count_rows("orders") == 0
        summary = json.loads(s.sql("SELECT summary_json FROM tick_runs")[0][0])
        assert summary["halted"]["gate"] == "risk_halts"
        assert summary["halted"]["halt"] == "all"
    finally:
        s.close()


def _legacy_tick_with_halt(tmp_path, lake, **halt):
    """Trip ``halt`` and run the default plan (the legacy ``pf_default`` book,
    whose TickBook carries no owner id); return (state, result)."""
    from stonks.core.protocols import SurvivalReport
    from stonks.production.tick import TickSettings, run_tick
    from stonks.registry.store import StrategyRegistry
    from stonks.strategies.examples.buy_and_hold import BuyAndHold
    from tests.fixtures.governance import seed_status

    s = SqliteState(tmp_path / "state.sqlite")
    s.migrate()
    registry = StrategyRegistry(state=s, artifacts_dir=tmp_path / "artifacts")
    registry.register(
        BuyAndHold({"ticker": "UP.US", "allocation": 0.4}),
        reports=[SurvivalReport(test_id="oos", passed=True, metrics={})],
        strategy_id="bh_up",
    )
    seed_status(registry, "bh_up", "active")
    trip_halt(s, "kill", reason="stop mine", actor="user:usr_owner", **halt)
    settings = TickSettings(universe=["UP.US"], initial_cash=10_000.0)
    result = run_tick(s, lake, registry, settings, as_of=date(2026, 3, 20))
    return s, result


def test_a_user_kill_switch_stops_the_legacy_default_book(tmp_path, lake_trending):
    """TO-02: pf_default belongs to the bootstrap admin; their user-scope
    kill switch must stop it although the legacy book has no owner id."""
    s, result = _legacy_tick_with_halt(
        tmp_path, lake_trending, scope="user", user_id=OWNER, halt="all"
    )
    try:
        assert result.orders_placed == 0 and s.count_rows("orders") == 0
    finally:
        s.close()


def test_a_portfolio_kill_switch_stops_the_legacy_default_book(tmp_path, lake_trending):
    s, result = _legacy_tick_with_halt(
        tmp_path, lake_trending, scope="portfolio", portfolio_id=PF, halt="all"
    )
    try:
        assert result.orders_placed == 0 and s.count_rows("orders") == 0
    finally:
        s.close()


def test_another_users_kill_switch_leaves_the_default_book_trading(tmp_path, lake_trending):
    s, result = _legacy_tick_with_halt(
        tmp_path, lake_trending, scope="user", user_id="usr_someone_else", halt="all"
    )
    try:
        assert result.orders_placed == 1
    finally:
        s.close()


def test_the_gate_resolves_the_owner_when_the_book_has_none(state):
    trip_halt(state, "kill", reason="m", actor="user:usr_owner", scope="user", user_id=OWNER)
    assert RiskHaltGate().check(_ctx(state, owner=None)).halt == "buys"


def test_a_user_kill_switch_cancels_the_legacy_books_working_paper_orders(tmp_path, lake_trending):
    """P21 paper fills: a working order decided yesterday fills at today's
    open unless a halt holds it. The owner's user-scope kill switch must
    hold pf_default's working orders too, although the legacy book carries
    no owner id (TO-02, as the gate does)."""
    from stonks.core.protocols import SurvivalReport
    from stonks.production.tick import TickSettings, run_tick
    from stonks.registry.store import StrategyRegistry
    from stonks.strategies.examples.buy_and_hold import BuyAndHold
    from tests.fixtures.governance import seed_status

    s = SqliteState(tmp_path / "state.sqlite")
    s.migrate()
    try:
        registry = StrategyRegistry(state=s, artifacts_dir=tmp_path / "artifacts")
        registry.register(
            BuyAndHold({"ticker": "UP.US", "allocation": 0.4}),
            reports=[SurvivalReport(test_id="oos", passed=True, metrics={})],
            strategy_id="bh_up",
        )
        seed_status(registry, "bh_up", "active")
        settings = TickSettings(universe=["UP.US"], initial_cash=10_000.0, paper_fills="next_open")
        run_tick(s, lake_trending, registry, settings, as_of=date(2026, 3, 19))
        [working] = s.sql("SELECT client_id, status FROM orders")
        assert working["status"] == "pending"
        trip_halt(
            s,
            "kill",
            reason="stop mine",
            actor="user:usr_owner",
            scope="user",
            user_id=OWNER,
            halt="all",
            on=date(2026, 3, 20),
        )
        run_tick(s, lake_trending, registry, settings, as_of=date(2026, 3, 20))
        row = s.sql("SELECT status FROM orders WHERE client_id = ?", [working["client_id"]])[0]
        assert row["status"] == "cancelled"
        assert s.count_rows("fills") == 0
    finally:
        s.close()


def _flow(state, day: date, kind: str, amount: float, pf: str = PF) -> None:
    state.execute(
        "INSERT INTO portfolio_cash_flows (portfolio_id, flow_date, kind, amount, created_at,"
        " created_by) VALUES (?, ?, ?, ?, ?, 'test')",
        [pf, day.isoformat(), kind, amount, f"{day.isoformat()}T12:00:00+00:00"],
    )


def test_a_withdrawal_does_not_trip_the_breaker(state):
    _snapshots(state, date(2025, 6, 2), [10_000.0, 10_100.0, 5_100.0])
    _flow(state, date(2025, 6, 4), "withdrawal", 5_000.0)
    assert RiskHaltGate().check(_ctx(state, pol=BREAKER)) is None
    assert active_halts(state, AS_OF, portfolio_id=PF) == []


def test_a_deposit_does_not_hide_a_loss_from_the_breaker(state):
    _snapshots(state, date(2025, 6, 2), [10_000.0, 9_300.0, 19_300.0])
    _flow(state, date(2025, 6, 4), "deposit", 10_000.0)
    # only today counts, so the raw curve (19 300 against 10 000) would not trip
    pol = policy(circuit_breaker={"max_month_loss": 0.06, "cooldown": "none"})
    verdict = RiskHaltGate().check(_ctx(state, pol=pol, dry_run=True))
    assert verdict is not None and "month_loss" in verdict.reason


def test_rule20_a_bad_day_opens_a_day_loss_halt_that_lifts_tomorrow(state):
    """REQ-PORT-RULE-20: the day loss is a named halt the owner sees, held
    for the rest of the day only."""
    _snapshots(state, date(2025, 6, 8), [10_000.0, 10_100.0, 9_700.0])
    day = policy(circuit_breaker={"max_day_loss": 0.03})
    verdict = RiskHaltGate().check(_ctx(state, pol=day))
    assert verdict is not None and verdict.halt == "buys" and "day_loss" in verdict.reason
    [halt] = active_halts(state, AS_OF, portfolio_id=PF)
    assert (halt.kind, halt.expires_on) == ("day_loss", AS_OF + timedelta(days=1))
    assert active_halts(state, AS_OF + timedelta(days=1), portfolio_id=PF) == []
