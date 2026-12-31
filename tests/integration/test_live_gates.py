"""Daily gate metrics and gate reports of the live stages (roadmap 19.9)."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta

import pytest

from stonks.core.clock import FixedClock
from stonks.execution.brokers.base import StopSupport
from stonks.production.live.gates import (
    GateDay,
    GateFacts,
    ReconcileReportDrift,
    compute_gate_day,
    gate_days,
    gate_report,
    live_portfolios,
    record_gate_day,
    record_gate_days,
    stage_metrics,
)
from stonks.production.live.settings import StageGateSettings
from stonks.production.live.stages import change_stage

PF = "pf_default"
DAY = date(2026, 9, 28)
CLOCK = FixedClock(datetime(2026, 9, 28, 22, 0, tzinfo=UTC))
#: Stages move long before the sessions the tests record.
PROMOTED = FixedClock(datetime(2026, 8, 3, 12, 0, tzinfo=UTC))
#: A broker that can hold a protective stop.
HOLDS = StopSupport("Interactive Brokers", holds=True)
NO_DRIFT = type("NoDrift", (), {"unexplained": lambda self, s, p, d: 0})()
NO_MODEL = type("NoModel", (), {"session_return": lambda self, s, p, d: None})()


def _order(state, cid, *, status="filled", state_=None, day=DAY, **kw):
    cols = {
        "client_id": cid,
        "ticker": "AAPL.US",
        "side": "buy",
        "quantity": 10.0,
        "order_type": "limit",
        "status": status,
        "state": state_ or status,
        "portfolio_id": PF,
        "created_at": f"{day.isoformat()}T13:30:00+00:00",
        "updated_at": f"{day.isoformat()}T13:31:00+00:00",
        **kw,
    }
    state.execute(
        f"INSERT INTO orders ({', '.join(cols)}) VALUES ({', '.join('?' for _ in cols)})",
        list(cols.values()),
    )


def _fill(state, cid, *, exec_id="e1", fee_currency="USD", price=100.0, day=DAY):
    state.execute(
        "INSERT INTO fills (order_client_id, ticker, quantity, price, fee, filled_at,"
        " portfolio_id, broker_exec_id, fee_currency) VALUES (?, 'AAPL.US', 10, ?, 1, ?, ?, ?, ?)",
        [cid, price, f"{day.isoformat()}T13:30:05+00:00", PF, exec_id, fee_currency],
    )


def _snapshot(state, day, value, pf=PF):
    state.execute(
        "INSERT INTO portfolio_snapshots (taken_at, cash, positions_json, total_value, as_of,"
        " portfolio_id) VALUES (?, 0, '{}', ?, ?, ?)",
        [f"{day.isoformat()}T21:00:00+00:00", value, day.isoformat(), pf],
    )


def _promote(state, *targets):
    if targets and targets[0] != "gateway_readonly":
        targets = ("gateway_readonly", *targets)  # the ladder's second rung
    for t in targets:
        change_stage(
            state, PF, t, actor="u", reason="r", gate_report={"target": t, "passed": True},
            clock=PROMOTED,
        )  # fmt: skip


def _passing_drill(state, day=DAY):
    from stonks.production.drills import DrillReport, DrillStep, record_drill

    when = datetime.combine(day, datetime.min.time(), tzinfo=UTC)
    report = DrillReport(
        broker="simulated",
        portfolio_id="pf_drill",
        client_id="drill-1",
        started_at=when,
        finished_at=when,
        steps=(DrillStep("engage_kill", True, "engaged", 1.0),),
    )
    record_drill(state, report, ran_by="cli:ops")
    _passing_rehearsals(state, day)


def _passing_rehearsals(state, day=DAY):
    """Every rehearsal of the gate to real money, passed on ``day``
    (REQ-EXEC-STAGE-7, REQ-EXEC-DOWN-8)."""
    from stonks.production.live.rehearsals import REHEARSAL_KINDS, RehearsalCheck, record_rehearsal

    when = FixedClock(datetime.combine(day, datetime.min.time(), tzinfo=UTC))
    for kind in REHEARSAL_KINDS:
        record_rehearsal(state, PF, kind, [RehearsalCheck("stage", True, "ok")], ran_by="cli:ops",
                         clock=when)  # fmt: skip


def test_a_session_counts_orders_fills_and_stuck_orders(state):
    _order(state, "o1")
    _fill(state, "o1")
    _order(state, "o2", status="rejected")
    _order(state, "o3", status="pending", state_="submitted")
    _order(state, "o4")
    _fill(state, "o4", exec_id="e2", fee_currency=None)
    _order(state, "old", day=DAY - timedelta(days=1))
    gate = compute_gate_day(state, PF, DAY, drift=NO_DRIFT, model=NO_MODEL, clock=CLOCK)
    assert (gate.orders_sent, gate.orders_filled, gate.orders_rejected, gate.stuck_orders) == (
        4,
        2,
        1,
        1,
    )
    assert (gate.fills, gate.fills_missing_commission) == (2, 1)
    assert not gate.clean
    assert set(gate.dirty_reasons(StageGateSettings())) == {
        "1 stuck order",
        "1 fill with no commission",
        "rejection rate 25.0%",
    }


def test_a_quiet_session_is_clean(state):
    gate = compute_gate_day(state, PF, DAY, drift=NO_DRIFT, model=NO_MODEL)
    assert gate.clean and gate.orders_sent == 0 and gate.reject_rate == 0.0


def test_book_and_model_returns_give_the_tracking_difference(state):
    _snapshot(state, DAY - timedelta(days=1), 1000.0)
    _snapshot(state, DAY, 1010.0)
    model = type("M", (), {"session_return": lambda self, s, p, d: 0.004})()
    gate = compute_gate_day(state, PF, DAY, drift=NO_DRIFT, model=model)
    assert gate.live_return == pytest.approx(0.01)
    assert gate.tracking_diff == pytest.approx(0.006)


def test_a_deposit_on_the_day_is_not_part_of_the_book_return(state):
    _snapshot(state, DAY - timedelta(days=1), 1000.0)
    _snapshot(state, DAY, 2010.0)
    state.execute(
        "INSERT INTO portfolio_cash_flows (portfolio_id, flow_date, kind, amount, created_at,"
        " created_by) VALUES (?, ?, 'deposit', 1000, ?, 'test')",
        [PF, DAY.isoformat(), f"{DAY.isoformat()}T12:00:00+00:00"],
    )
    gate = compute_gate_day(state, PF, DAY, drift=NO_DRIFT, model=NO_MODEL)
    assert gate.live_return == pytest.approx(0.005)


def test_a_foreign_deposit_on_the_day_is_converted_for_the_book_return(state, monkeypatch):
    from stonks.fx import FxRates
    from stonks.insights import flows
    from stonks.insights.flows import RecordedFlow

    eur = RecordedFlow(
        day=DAY,
        kind="deposit",
        amount=1_000.0,
        source="broker",
        currency="EUR",
        account_currency="USD",
    )
    old = RecordedFlow(
        day=date(2024, 1, 2),
        kind="deposit",
        amount=500.0,
        source="broker",
        currency="GBP",
        account_currency="USD",
    )
    monkeypatch.setattr(flows, "recorded_flows", lambda s, p: [old, eur])
    _snapshot(state, DAY - timedelta(days=1), 1000.0)
    _snapshot(state, DAY, 2110.5)  # 1,100 USD deposited, then +0.5%
    rates = FxRates([("EUR", "USD", DAY, 1.10)])
    gate = compute_gate_day(
        state, PF, DAY, drift=NO_DRIFT, model=NO_MODEL, fx_loader=lambda codes: rates
    )
    assert gate.live_return == pytest.approx(0.005)


def test_the_shadow_model_book_weights_its_subscriptions(state):
    from stonks.production.live.gates import ShadowModelBook

    for sid in ("s_a", "s_b"):
        state.execute(
            "INSERT INTO strategies (id, class_path, params_json, status, created_at, updated_at)"
            " VALUES (?, 'x.Y', '{}', 'active', 'x', 'x')",
            [sid],
        )
    state.execute("INSERT INTO tick_runs (id, started_at, status) VALUES ('t0', 'x', 'ok')")
    for sid, before, after, weight in (("s_a", 100, 110, 1.0), ("s_b", 100, 100, 3.0)):
        state.execute(
            "INSERT INTO subscriptions (id, user_id, strategy_id, portfolio_id, mode, weight,"
            " created_at, updated_at) VALUES (?, 'usr_owner', ?, ?, 'auto', ?, 'x', 'x')",
            [f"sub_{sid}", sid, PF, weight],
        )
        for day, value in ((DAY - timedelta(days=1), before), (DAY, after)):
            state.execute(
                "INSERT INTO shadow_portfolio_snapshots (tick_id, strategy_id, as_of, taken_at,"
                " cash, positions_json, total_value) VALUES ('t0', ?, ?, 'x', 0, '{}', ?)",
                [sid, day.isoformat(), value],
            )
    assert ShadowModelBook().session_return(state, PF, DAY) == pytest.approx(0.1 / 4)
    assert ShadowModelBook().session_return(state, PF, DAY + timedelta(days=1)) is None


def test_drift_reads_the_sessions_end_of_day_report(state):
    assert ReconcileReportDrift().unexplained(state, PF, DAY) is None
    state.execute(
        "INSERT INTO reconcile_reports (id, portfolio_id, kind, as_of, taken_at, status,"
        " items_json) VALUES ('rec_a', ?, 'sod', ?, ?, 'drift', ?),"
        " ('rec_b', ?, 'eod', ?, ?, 'clean', '[]')",
        [PF, DAY.isoformat(), f"{DAY}T12:00:00+00:00", json.dumps([{"kind": "cash"}]),
         PF, DAY.isoformat(), f"{DAY}T20:15:00+00:00"],
    )  # fmt: skip
    # the end-of-day report wins over the start-of-day one
    assert ReconcileReportDrift().unexplained(state, PF, DAY) == 0


def test_only_live_stages_record_gate_days(state):
    assert live_portfolios(state) == []
    _promote(state, "broker_paper")
    assert live_portfolios(state) == [PF]


def _clean_days(state, n, stage, start=DAY):
    for i in range(n):
        record_gate_day(
            state,
            GateDay(
                portfolio_id=PF,
                session_date=start - timedelta(days=n - 1 - i),
                stage=stage,
                orders_sent=2,
                orders_filled=2,
                drift_items=0,
                clean=True,
                computed_at="x",
            ),
        )


def test_record_gate_days_alerts_a_dirty_week_and_never_changes_the_stage(state):
    _promote(state, "broker_paper")
    _clean_days(state, 4, "broker_paper", start=DAY - timedelta(days=1))
    _order(state, "stuck", status="pending", state_="submitted")
    alerts = []
    run = record_gate_days(
        state, DAY, drift=NO_DRIFT, model=NO_MODEL, alert=lambda pid, week: alerts.append(pid)
    )
    assert [g.portfolio_id for g in run.recorded] == [PF]
    assert run.dirty_weeks == (PF,) and alerts == [PF]
    assert len(gate_days(state, PF)) == 5
    from stonks.production.live.stages import get_stage

    assert get_stage(state, PF) == "broker_paper"
    # a rerun replaces the day
    record_gate_days(state, DAY, drift=NO_DRIFT, model=NO_MODEL, alert=lambda *a: None)
    assert len(gate_days(state, PF)) == 5


def test_gate_one_needs_paper_days_and_a_broker(state):
    report = gate_report(state, PF, facts=GateFacts(broker_linked=False), clock=CLOCK)
    assert report.target == "gateway_readonly" and not report.passed
    failed = {c.name for c in report.checks if c.passed is False}
    assert {"broker_linked", "subscriptions", "paper_days"} <= failed


def _readonly_days(state, n, *, drift=0, sent=0):
    for i in range(n):
        record_gate_day(
            state,
            GateDay(
                portfolio_id=PF,
                session_date=DAY - timedelta(days=n - 1 - i),
                stage="gateway_readonly",
                orders_sent=sent,
                drift_items=drift,
                clean=drift == 0,
                computed_at="x",
            ),
        )


def test_the_read_only_gate_needs_clean_reconciled_sessions(state):
    """REQ-EXEC-STAGE-14: moving from gateway_readonly to broker_paper has its
    own gate report."""
    _promote(state, "gateway_readonly")
    facts = GateFacts(broker_linked=True)
    settings = StageGateSettings(min_gateway_readonly_sessions=3)
    empty = gate_report(state, PF, facts=facts, settings=settings, clock=CLOCK)
    assert empty.target == "broker_paper" and not empty.passed
    assert {c.name for c in empty.checks if c.passed is False} >= {"sessions", "reconciliation"}
    _readonly_days(state, 3)
    report = gate_report(state, PF, facts=facts, settings=settings, clock=CLOCK)
    assert report.passed, [c for c in report.checks if c.passed is False]
    assert {c.name for c in report.checks} == {
        "broker_linked", "sessions", "clean_sessions", "reconciliation", "read_only_kept",
        "uptime",  # REQ-EXEC-STAGE-6, no window checked yet: shown, not blocking
    }  # fmt: skip


def test_the_read_only_gate_fails_on_drift_or_a_sent_order(state):
    _promote(state, "gateway_readonly")
    facts = GateFacts(broker_linked=True)
    settings = StageGateSettings(min_gateway_readonly_sessions=2)
    _readonly_days(state, 2, drift=1)
    drift = gate_report(state, PF, facts=facts, settings=settings, clock=CLOCK)
    assert {c.name for c in drift.checks if c.passed is False} == {"clean_sessions"}
    _readonly_days(state, 2, sent=1)
    sent = gate_report(state, PF, facts=facts, settings=settings, clock=CLOCK)
    assert "read_only_kept" in {c.name for c in sent.checks if c.passed is False}


def test_the_live_small_report_says_when_paper_could_not_prove_the_auction(state):
    """REQ-EXEC-BRK-19: never blocking, but the report says it."""
    from stonks.accounts.audit import AuditLog
    from stonks.production.live.gates import AUCTION_FALLBACK_ACTION

    _promote(state, "broker_paper")
    by = {c.name: c for c in gate_report(state, PF, clock=CLOCK).checks}
    assert by["opening_auction"].passed is None
    _order(state, "auc1")
    by = {c.name: c for c in gate_report(state, PF, clock=CLOCK).checks}
    assert by["opening_auction"].passed is True and by["opening_auction"].value == 1
    AuditLog(state).record(
        "system:ibkr", AUCTION_FALLBACK_ACTION, "order", "auc2", portfolio_id=PF,
        details={"error": "OPG not supported"},
    )  # fmt: skip
    by = {c.name: c for c in gate_report(state, PF, clock=CLOCK).checks}
    assert by["opening_auction"].passed is None
    assert "could not prove the opening-auction path" in by["opening_auction"].detail


def test_gate_two_counts_clean_sessions_in_broker_paper(state):
    _promote(state, "broker_paper")
    settings = StageGateSettings(min_broker_paper_sessions=5, broker_paper_clean_sessions=5)
    facts = GateFacts(broker_linked=True, allocation_set=True, profile_set=True, stops_on=True,
                      stop_support=HOLDS)  # fmt: skip
    _clean_days(state, 4, "broker_paper")
    early = gate_report(state, PF, facts=facts, settings=settings, clock=CLOCK)
    assert early.target == "live_small" and not early.passed
    _clean_days(state, 5, "broker_paper")
    undrilled = gate_report(state, PF, facts=facts, settings=settings, clock=CLOCK)
    assert not undrilled.passed  # no kill switch drill yet: blocked
    _passing_drill(state)
    report = gate_report(state, PF, facts=facts, settings=settings, clock=CLOCK)
    by = {c.name: c for c in report.checks}
    assert by["sessions"].passed and by["clean_sessions"].passed
    assert by["kill_switch_drill"].passed is True
    assert report.passed
    assert report.as_dict()["metrics"]["sessions"] == 5


@pytest.mark.parametrize("stage", ["broker_paper", "live_small"])
@pytest.mark.parametrize(("known", "passed"), [(0, False), (2, False), (3, True)])
def test_real_money_needs_every_session_reconciled(state, stage, known, passed):
    """Sessions with no report at all are no better than one missed day."""
    _promote(state, *(["broker_paper"] if stage == "broker_paper" else ["broker_paper", stage]))
    _clean_days(state, 3, stage)
    state.execute(
        "UPDATE live_gate_days SET drift_items = NULL WHERE session_date <= ?",
        [(DAY - timedelta(days=known)).isoformat()],
    )
    settings = StageGateSettings(min_broker_paper_sessions=3, broker_paper_clean_sessions=3,
                                 min_live_small_sessions=3, live_small_clean_sessions=3,
                                 min_live_fills=0)  # fmt: skip
    _passing_drill(state)
    facts = GateFacts(broker_linked=True, allocation_set=True, profile_set=True, stops_on=True,
                      stop_support=HOLDS)  # fmt: skip
    report = gate_report(state, PF, facts=facts, settings=settings, clock=CLOCK)
    [check] = [c for c in report.checks if c.name == "reconciliation"]
    assert (check.passed, check.value, check.required) == (passed, known, 3)
    assert report.passed is passed


def test_gate_two_needs_the_allocation_and_profile(state):
    _promote(state, "broker_paper")
    _clean_days(state, 1, "broker_paper")
    settings = StageGateSettings(min_broker_paper_sessions=0, broker_paper_clean_sessions=0)
    _passing_drill(state, datetime.now(UTC).date())
    report = gate_report(state, PF, facts=GateFacts(broker_linked=True), settings=settings)
    failed = {c.name for c in report.checks if c.passed is False}
    assert failed == {"allocation_set", "account_profile_set", "protective_stops"}


@pytest.mark.parametrize("stage", ["broker_paper", "live_small"])
def test_real_money_needs_stops_or_the_owners_written_word(state, stage):
    """REQ-EXEC-DOWN-2: before live_small and again before live_scale."""
    from stonks.accounts.scope import Scope
    from stonks.production.live.stop_choice import accept_stop_risk, turn_stops_on

    _promote(state, *(["broker_paper"] if stage == "broker_paper" else ["broker_paper", stage]))

    def check(**facts):
        report = gate_report(state, PF, facts=GateFacts(**facts))
        return next(c for c in report.checks if c.name == "protective_stops")

    missing = check()
    assert missing.passed is False and "accept in writing" in missing.detail
    on = check(stops_on=True, stop_support=HOLDS)
    assert on.passed is True and on.value == "on"
    assert check(stop_support=HOLDS).value == "off"
    accept_stop_risk(state, Scope.service("t"), PF)
    accepted = check()
    assert accepted.passed is True and accepted.value == "risk_accepted"
    assert "accepted in writing" in accepted.detail
    at_ibkr = check(stop_support=HOLDS)
    assert at_ibkr.passed is True and at_ibkr.detail.startswith("protective stops are off")
    turn_stops_on(state, Scope.service("t"), PF)  # takes the acceptance back
    assert check().passed is False


@pytest.mark.parametrize("stage", ["broker_paper", "live_small"])
@pytest.mark.parametrize("stops_on", [True, False])
def test_a_broker_that_holds_no_stop_needs_the_written_word(state, stage, stops_on):
    """REQ-EXEC-DOWN-10: stops on or off, eToro refuses every stop order, so
    the setting is no protection there. The check names it and says why."""
    from stonks.accounts.scope import Scope
    from stonks.execution.brokers.etoro.broker import EtoroBroker
    from stonks.production.live.stop_choice import accept_stop_risk

    _promote(state, *(["broker_paper"] if stage == "broker_paper" else ["broker_paper", stage]))
    facts = GateFacts(stops_on=stops_on, stop_support=EtoroBroker.stop_support)

    def check():
        report = gate_report(state, PF, facts=facts)
        return next(c for c in report.checks if c.name == "protective_stops")

    refused = check()
    assert refused.passed is False and refused.value == "broker_cannot"
    assert refused.detail.startswith("Stonks cannot place a protective stop at eToro: ")
    assert "Accept in writing" in refused.detail
    accept_stop_risk(state, Scope.service("t"), PF)
    accepted = check()
    assert accepted.passed is True and accepted.value == "risk_accepted"
    assert accepted.detail.startswith("Stonks cannot place a protective stop at eToro: ")
    assert "accepted in writing" in accepted.detail


def test_stops_on_with_no_broker_to_hold_them_do_not_pass(state):
    """REQ-EXEC-DOWN-10: real money never takes silence for a yes."""
    _promote(state, "broker_paper")
    report = gate_report(state, PF, facts=GateFacts(stops_on=True))
    check = next(c for c in report.checks if c.name == "protective_stops")
    assert check.passed is False and check.value == "no_broker"
    assert "no broker is linked" in check.detail


def test_gate_three_needs_fills_and_the_tca_interval(state):
    _promote(state, "broker_paper", "live_small")
    settings = StageGateSettings(min_live_small_sessions=3, live_small_clean_sessions=3,
                                 min_live_fills=6)  # fmt: skip
    _clean_days(state, 3, "live_small")
    _passing_drill(state)
    facts = GateFacts(stops_on=True, stop_support=HOLDS)
    report = gate_report(state, PF, facts=facts, settings=settings, clock=CLOCK)
    by = {c.name: c for c in report.checks}
    assert by["filled_orders"].passed and by["filled_orders"].value == 6
    assert by["tca_gap"].passed is None  # no orders with a cost estimate
    assert report.passed


def test_the_top_stage_has_no_gate(state):
    _promote(state, "broker_paper", "live_small", "live_scale")
    report = gate_report(state, PF)
    assert report.target is None and not report.passed


def test_stage_metrics_tracking_error(state):
    for i, (live, model) in enumerate(((0.01, 0.0), (-0.01, 0.0), (0.02, 0.0))):
        record_gate_day(
            state,
            GateDay(
                portfolio_id=PF,
                session_date=DAY + timedelta(days=i),
                stage="sim_paper",
                live_return=live,
                model_return=model,
                computed_at="x",
            ),
        )
    m = stage_metrics(state, PF, "sim_paper", StageGateSettings())
    assert m["tracking_sessions"] == 3
    assert m["tracking_error"] == pytest.approx(0.015275 * 252**0.5, rel=1e-3)


def test_a_cost_model_that_is_too_cheap_fails_gate_three(state):
    _promote(state, "broker_paper", "live_small")
    settings = StageGateSettings(min_live_small_sessions=1, live_small_clean_sessions=1,
                                 min_live_fills=0)  # fmt: skip
    for i, price in enumerate((100.2, 100.3, 100.25)):
        cid = f"tca{i}"
        _order(
            state, cid, decision_price=100.0, decided_at=f"{DAY.isoformat()}T20:00:00+00:00",
            expected_cost_bps=2.0,
        )  # fmt: skip
        _fill(state, cid, exec_id=f"x{i}", price=price)
    gate = compute_gate_day(state, PF, DAY, drift=NO_DRIFT, model=NO_MODEL)
    assert gate.tca_orders == 3 and gate.tca_gap_bps > 15
    record_gate_day(state, gate)
    by = {c.name: c for c in gate_report(state, PF, settings=settings).checks}
    assert by["tca_gap"].passed is False
    assert "too cheap" in by["tca_gap"].detail


# ---- an exchange with no test account (REQ-LEAD-COIN-18) -----------------------------


def _exchange(**facts):
    from stonks.production.live.practice import BrokerRoute

    route = BrokerRoute("Kraken", False, facts.pop("checked", ("market", "limit")), "EUR")
    return GateFacts(broker_linked=True, route=route, **facts)


def _practise(state):
    for t in ("gateway_readonly", "exchange_practice"):
        change_stage(
            state, PF, t, actor="u", reason="r", gate_report={"target": t, "passed": True},
            test_account=False, clock=PROMOTED,
        )  # fmt: skip


def _checked(state, kind, passed=True, day=DAY):
    state.execute(
        "INSERT INTO exchange_order_checks (portfolio_id, order_type, ticker, quantity, passed,"
        " detail, checked_at, checked_by) VALUES (?, ?, 'BTC-EUR.CC', 0.0001, ?, 'said', ?, 'u')",
        [PF, kind, int(passed), f"{day.isoformat()}T10:00:00+00:00"],
    )


def _failed(state, facts, settings=None):
    report = gate_report(state, PF, facts=facts, settings=settings, clock=CLOCK)
    return report, {c.name for c in report.checks if c.passed is False}


def test_the_practice_gate_asks_all_of_broker_paper_and_the_cash(state):
    from stonks.production.live.allocation import set_allocation

    _promote(state, "gateway_readonly")
    settings = StageGateSettings(min_gateway_readonly_sessions=3)
    report, failed = _failed(state, _exchange(), settings)
    assert report.target == "exchange_practice"
    assert {"sessions", "reconciliation", "practice_cash"} <= failed
    _readonly_days(state, 3)
    set_allocation(state, PF, 500, currency="USD", actor="u", reason="r")
    assert _failed(state, _exchange(), settings)[1] == {"practice_cash"}
    set_allocation(state, PF, 500, currency="EUR", actor="u", reason="r")
    assert _failed(state, _exchange(), settings)[0].passed


def test_practice_needs_the_same_twenty_sessions_and_every_check_of_broker_paper(state):
    _practise(state)
    report, failed = _failed(state, _exchange())
    by = {c.name: c for c in report.checks}
    assert (by["sessions"].required, by["clean_sessions"].required) == (20, 20)
    asked = set(by) - {"order_checks"}
    _to_broker_paper(state)
    paper = {c.name for c in gate_report(state, PF, clock=CLOCK).checks}
    assert asked == paper - {"opening_auction"}  # an exchange has no auction
    assert {"sessions", "order_checks", "kill_switch_drill", "protective_stops"} <= failed


def _to_broker_paper(state):
    change_stage(state, PF, "gateway_readonly", actor="u", reason="r", test_account=False)
    change_stage(
        state, PF, "broker_paper", actor="u", reason="r",
        gate_report={"target": "broker_paper", "passed": True}, clock=PROMOTED,
    )  # fmt: skip


def test_every_order_type_is_checked_in_this_stay_and_lately(state):
    _practise(state)
    ready = _exchange(allocation_set=True, profile_set=True, stops_on=True, stop_support=HOLDS)
    _clean_days(state, 20, "exchange_practice")
    _passing_drill(state)
    assert _failed(state, ready)[1] == {"order_checks"}
    _checked(state, "market")
    _checked(state, "limit", day=DAY - timedelta(days=8))  # too old
    report, failed = _failed(state, ready)
    assert failed == {"order_checks"}
    assert "limit" in next(c.detail for c in report.checks if c.name == "order_checks")
    _checked(state, "limit")
    assert _failed(state, ready)[0].passed
    _checked(state, "market", passed=False)  # a refusal after a pass takes its place
    assert _failed(state, ready)[1] == {"order_checks"}


def test_an_exchange_with_no_check_only_mode_is_said_so(state):
    _practise(state)
    by = {c.name: c for c in _failed(state, _exchange(checked=()))[0].checks}
    assert by["order_checks"].passed is None
    assert "no check-only mode" in by["order_checks"].detail


def test_practice_never_stands_in_for_a_test_account(state):
    """The broker changed under the portfolio, either way round."""
    from stonks.production.live.practice import BrokerRoute

    _practise(state)
    _, failed = _failed(state, GateFacts(route=BrokerRoute("Interactive Brokers")))
    assert "practice_path" in failed
    _to_broker_paper(state)
    assert "practice_path" in _failed(state, _exchange())[1]
