"""Gate uptime per submit window (REQ-EXEC-STAGE-6): every broker health
check taken inside a submit window is counted for the portfolios of its
gateway, and a window is up only when each of its checks found the gateway
connected, logged in and on the right account."""

from __future__ import annotations

from datetime import UTC, date, datetime

from stonks.core.clock import FakeClock
from stonks.execution.brokers.ibkr.settings import IbkrHealthSettings
from stonks.production.broker_health import GatewayTarget, ProbeResult, check_gateways
from stonks.production.live.gates import gate_report
from stonks.production.live.settings import StageGateSettings, SubmitSettings
from stonks.production.live.stages import change_stage
from stonks.production.live.uptime import (
    record_window_check,
    window_session,
    window_uptime,
)

PF = "pf_default"
SUBMIT = SubmitSettings()  # XNYS, the window opens 20 minutes before the open
#: Monday 2026-09-28: the NYSE opens at 13:30 UTC, the window opens at 13:10.
IN_WINDOW = datetime(2026, 9, 28, 13, 15, tzinfo=UTC)
BEFORE_WINDOW = datetime(2026, 9, 28, 12, 0, tzinfo=UTC)
AFTER_OPEN = datetime(2026, 9, 28, 14, 0, tzinfo=UTC)
NEXT_WINDOW = datetime(2026, 9, 29, 13, 20, tzinfo=UTC)
SATURDAY = datetime(2026, 10, 3, 13, 15, tzinfo=UTC)
TARGET = GatewayTarget(name="paper", host="h", port=4004, mode="paper", portfolios=(PF,))
HEALTH = IbkrHealthSettings(alert_after_failures=99, pause_after_sessions=99)
UP = ProbeResult(connected=True, detail="ok", latency_ms=3.0)
DOWN = ProbeResult(connected=False, detail="refused")
WRONG = ProbeResult(connected=False, detail="account U1", fault="wrong_account")


class Probe:
    def __init__(self, *results: ProbeResult) -> None:
        self.results = list(results)

    def probe(self, target):
        return self.results.pop(0)


def test_only_a_moment_inside_a_submit_window_has_a_window_session():
    assert window_session(IN_WINDOW, SUBMIT) == date(2026, 9, 28)
    assert window_session(datetime(2026, 9, 28, 13, 30, tzinfo=UTC), SUBMIT) == date(2026, 9, 28)
    assert window_session(BEFORE_WINDOW, SUBMIT) is None
    assert window_session(AFTER_OPEN, SUBMIT) is None
    assert window_session(SATURDAY, SUBMIT) is None


def test_a_window_is_up_only_when_every_check_in_it_was_good(state):
    record_window_check(state, TARGET, UP, IN_WINDOW, SUBMIT)
    record_window_check(state, TARGET, UP, NEXT_WINDOW, SUBMIT)
    record_window_check(state, TARGET, WRONG, NEXT_WINDOW, SUBMIT)
    assert record_window_check(state, TARGET, DOWN, AFTER_OPEN, SUBMIT) is None
    up = window_uptime(state, PF)
    assert (up.windows, up.up) == (2, 1)
    assert up.share == 0.5
    assert window_uptime(state, PF, since=date(2026, 9, 29)).windows == 1
    assert window_uptime(state, "pf_other").windows == 0
    assert window_uptime(state, "pf_other").share is None


def test_the_health_job_counts_its_checks_inside_a_submit_window(state):
    check_gateways(state, [TARGET], Probe(UP), HEALTH, clock=FakeClock(IN_WINDOW), submit=SUBMIT)
    check_gateways(state, [TARGET], Probe(DOWN), HEALTH, clock=FakeClock(AFTER_OPEN), submit=SUBMIT)
    check_gateways(
        state, [TARGET], Probe(DOWN), HEALTH, clock=FakeClock(NEXT_WINDOW), submit=SUBMIT
    )
    up = window_uptime(state, PF)
    assert (up.windows, up.up) == (2, 1)


def test_without_submit_settings_the_health_job_records_no_window(state):
    check_gateways(state, [TARGET], Probe(UP), HEALTH, clock=FakeClock(IN_WINDOW))
    assert window_uptime(state, PF).windows == 0


def test_the_gate_report_reads_uptime_since_the_stage_began(state):
    when = FakeClock(datetime(2026, 9, 1, 12, 0, tzinfo=UTC))
    change_stage(
        state, PF, "gateway_readonly", actor="u", reason="r",
        gate_report={"target": "gateway_readonly", "passed": True}, clock=when,
    )  # fmt: skip
    record_window_check(state, TARGET, UP, IN_WINDOW, SUBMIT)
    record_window_check(state, TARGET, DOWN, NEXT_WINDOW, SUBMIT)
    report = gate_report(state, PF, settings=StageGateSettings(min_window_uptime=0.95))
    assert report.metrics["submit_windows"] == 2
    assert report.metrics["submit_windows_up"] == 1
    assert report.metrics["uptime"] == 0.5
    check = next(c for c in report.checks if c.name == "uptime")
    assert check.passed is False
    assert "1 of 2 submit windows" in check.detail


def test_no_window_yet_does_not_block(state):
    when = FakeClock(datetime(2026, 9, 1, 12, 0, tzinfo=UTC))
    change_stage(
        state, PF, "gateway_readonly", actor="u", reason="r",
        gate_report={"target": "gateway_readonly", "passed": True}, clock=when,
    )  # fmt: skip
    check = next(c for c in gate_report(state, PF).checks if c.name == "uptime")
    assert check.passed is None
