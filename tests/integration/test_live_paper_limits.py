"""What IBKR's paper simulator does not model (REQ-EXEC-STAGE-10) and the
algos it does not run (REQ-EXEC-ALGO-9): the gate report around
``broker_paper`` lists them, and a portfolio in ``broker_paper`` that uses
VWAP is warned and told the algo was not exercised in paper."""

from __future__ import annotations

from datetime import UTC, datetime

from stonks.core.clock import FixedClock
from stonks.execution.algos import get_algo
from stonks.execution.algos.settings import set_setting
from stonks.production.live.gates import gate_report
from stonks.production.live.paper_limits import (
    PAPER_SIMULATOR_LIMITS,
    paper_algo_warnings,
    unsupported_paper_algos,
)
from stonks.production.live.stages import change_stage

PF = "pf_default"
WHEN = FixedClock(datetime(2026, 9, 1, 12, 0, tzinfo=UTC))
NOW = datetime(2026, 9, 1, 12, 0, tzinfo=UTC)


def _to(state, *stages):
    for s in stages:
        change_stage(
            state, PF, s, actor="u", reason="r", gate_report={"target": s, "passed": True},
            clock=WHEN,
        )  # fmt: skip


def test_the_registry_says_which_algos_ibkr_paper_runs():
    assert get_algo("vwap").paper_simulated is False
    assert get_algo("twap").paper_simulated is True
    assert get_algo("adaptive").paper_simulated is True


def test_the_limits_name_auctions_algos_top_of_book_fills_and_stops():
    text = " ".join(PAPER_SIMULATOR_LIMITS).lower()
    for word in ("auction", "vwap", "top of book", "stop", "plumbing"):
        assert word in text


def test_the_report_into_broker_paper_lists_what_paper_does_not_model(state):
    _to(state, "gateway_readonly")
    report = gate_report(state, PF)
    assert report.target == "broker_paper"
    assert list(report.notes) == list(PAPER_SIMULATOR_LIMITS)
    assert report.as_dict()["notes"] == list(PAPER_SIMULATOR_LIMITS)


def test_the_report_out_of_broker_paper_lists_them_too(state):
    _to(state, "gateway_readonly", "broker_paper")
    assert gate_report(state, PF).notes[: len(PAPER_SIMULATOR_LIMITS)] == PAPER_SIMULATOR_LIMITS


def test_a_report_far_from_broker_paper_has_no_notes(state):
    assert gate_report(state, PF).notes == ()


def test_vwap_in_broker_paper_warns_and_the_report_says_it_was_not_exercised(state):
    set_setting(state, PF, "vwap", actor="u", now=NOW)
    set_setting(state, PF, "twap", strategy_id="s1", actor="u", now=NOW)
    assert unsupported_paper_algos(state, PF) == ["VWAP"]
    assert paper_algo_warnings(state, PF) == []  # not in broker_paper yet
    _to(state, "gateway_readonly", "broker_paper")
    (warning,) = paper_algo_warnings(state, PF)
    assert "VWAP" in warning and "paper" in warning
    report = gate_report(state, PF)
    check = next(c for c in report.checks if c.name == "algos_in_paper")
    assert check.passed is None  # shown, never blocking
    assert "VWAP" in check.detail and "not exercised" in check.detail
    assert report.passed is not None


def test_plain_or_supported_algos_raise_nothing(state):
    set_setting(state, PF, "twap", actor="u", now=NOW)
    _to(state, "gateway_readonly", "broker_paper")
    assert paper_algo_warnings(state, PF) == []
    assert all(c.name != "algos_in_paper" for c in gate_report(state, PF).checks)
