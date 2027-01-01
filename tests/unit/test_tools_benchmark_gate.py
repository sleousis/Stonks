"""The CI slowdown gate (REQ-OPS-PERF-7, REQ-DATA-STORE-16): the tick and the
daily ingest fail CI past their limit, the other throughput cases only warn
(owner decision EXEC11)."""

from __future__ import annotations

import json
import math
import platform

import pytest

from tools import benchmark_gate as gate
from tools.api_load import summarize
from tools.load_jobs import JobsReport


def _case(name: str, limit: float, blocks: bool, budget: float | None = None) -> gate.Case:
    return gate.Case(name=name, limit=limit, blocks=blocks, budget=budget, measure=lambda: 1.0)


def _jobs_report(jobs: tuple[str, ...]) -> JobsReport:
    return JobsReport(
        one_person=summarize([40.0], 0, 1.0),
        during_one_job=summarize([50.0], 0, 1.0),
        during_two_jobs=summarize([48.0], 0, 1.0),
        jobs=jobs,
    )


CASES = (_case("tick", 1.25, True), _case("risk", 1.5, False, budget=1.0))


def test_the_limits_match_the_requirements():
    by_name = {c.name: c for c in gate.CASES}
    assert by_name["tick"].limit == 1.25 and by_name["tick"].blocks  # REQ-OPS-PERF-7
    assert by_name["ingest"].limit == 1.5 and by_name["ingest"].blocks  # REQ-DATA-STORE-16
    # REQ-UNIV-SCR-12: every screen metric on 5,000 tickers, under 2 s, and
    # a regression past 1.5 times its baseline fails the gate.
    screener = by_name["screener"]
    assert screener.limit == 1.5 and screener.budget == 2.0 and screener.blocks
    # performance plan row 9: the Parquet store and a whole-history write
    for name in ("ingest_parquet", "ingest_history"):
        assert by_name[name].limit == 1.5 and by_name[name].blocks
    for name in ("risk", "construction", "tickets", "registry", "preview_paper", "preview_live"):
        # EXEC11: warn, never block
        assert not by_name[name].blocks
    assert by_name["risk"].budget == 1.0  # REQ-PORT-RULE-23
    assert by_name["construction"].budget == 2.0  # REQ-PORT-CON-20
    assert by_name["tickets"].budget == 2.0  # REQ-EXEC-TKT-17
    assert by_name["registry"].budget == 1.0  # REQ-STRAT-LIM-10
    assert by_name["preview_paper"].budget == 2.0  # REQ-EXEC-MAN-19
    assert by_name["preview_live"].budget == 5.0
    assert by_name["reads_lab"].budget == 0.1  # REQ-OPS-PERF-3
    assert by_name["reads_people"].budget == 1.5  # REQ-API-OPS-7
    assert not by_name["reads_lab"].blocks and not by_name["reads_people"].blocks
    # REQ-ADV-OPTPRICE-10, owner decision ADV12: warns on the home PC, never blocks.
    pricing = by_name["option_pricing"]
    assert pricing.budget == 2.0 and not pricing.blocks and pricing.home_budget


def test_the_swing_ratio_is_a_case(monkeypatch):
    """REQ-STRAT-CAT-20: the playbook takes at most 1.5 times the classic time."""
    from tools import benchmark

    case = {c.name: c for c in gate.CASES}["swing_ratio"]
    assert case.budget == 1.5 and not case.blocks and case.unit == "x"
    out = {"ratio": 1.4, "classic_fills": 3, "playbook_fills": 0}
    monkeypatch.setattr(benchmark, "bench_swing", lambda *a, **k: out)
    with pytest.raises(RuntimeError, match="traded nothing"):
        case.measure()
    out["playbook_fills"] = 2
    assert case.measure() == 1.4


def test_the_latency_and_tick_targets_are_cases():
    by_name = {c.name: c for c in gate.CASES}
    for name in ("tick_20_strategies", "tick_20_portfolios"):  # REQ-OPS-PERF-2
        assert by_name[name].blocks and by_name[name].limit == 1.25
        assert by_name[name].budget == 5.0
    budgets = {
        "tick_full": 300.0,  # REQ-QUAL-PERF-5
        "reads_p95": 0.15,  # REQ-QUAL-PERF-1
        "reads_p99": 0.5,
        "kill_switch": 1.0,  # REQ-QUAL-PERF-2
        "ticket_approval": 2.0,
        "preview_paper_http": 2.0,
        "preview_live_http": 5.0,
    }
    for name, budget in budgets.items():  # QUAL11: warn, never block
        assert by_name[name].budget == budget and not by_name[name].blocks


def test_the_api_cases_read_one_shared_run(monkeypatch):
    by_name = {c.name: c for c in gate.CASES}
    monkeypatch.setattr(gate, "_reads", lambda: {"p95_ms": 120.0, "p99_ms": 400.0})
    monkeypatch.setattr(gate, "_actions", lambda: {"kill_switch": {"p95_seconds": 0.02}})
    assert by_name["reads_p95"].measure() == pytest.approx(0.12)
    assert by_name["reads_p99"].measure() == pytest.approx(0.4)
    assert by_name["kill_switch"].measure() == 0.02


def test_the_two_load_cases_share_one_run_and_need_a_clean_one(monkeypatch):
    calls = []

    def fake(seconds: float) -> JobsReport:
        calls.append(seconds)
        return _jobs_report(("running", "running"))

    monkeypatch.setattr(gate, "bench_load_jobs", fake)
    by_name = {c.name: c for c in gate.CASES}
    gate._load_jobs.cache_clear()
    try:
        assert by_name["reads_lab"].measure() == pytest.approx(0.05)
        assert by_name["reads_people"].measure() == pytest.approx(1.2)
        assert len(calls) == 1
        gate._load_jobs.cache_clear()
        monkeypatch.setattr(gate, "bench_load_jobs", lambda s: _jobs_report(("failed", "running")))
        with pytest.raises(RuntimeError, match="did not run clean"):
            by_name["reads_lab"].measure()
    finally:
        gate._load_jobs.cache_clear()


def test_a_ratio_is_judged_by_its_budget_only():
    case = gate.Case("r", math.inf, blocks=False, budget=1.5, measure=lambda: 1.0, unit="x")
    base = {"calibration": 1.0, "units": {"r": 0.1}}
    [ok] = gate.compare([case], gate.Run(1.0, {"r": 1.4}), base)
    [over] = gate.compare([case], gate.Run(1.0, {"r": 1.6}), base)
    assert (ok.level, over.level) == ("ok", "warn")
    assert "over its 1.50 x budget" in over.message


def test_a_home_budget_is_not_judged_in_ci():
    case = gate.Case(
        "r", math.inf, blocks=False, budget=1.5, measure=lambda: 1.0, unit="x", home_budget=True
    )
    run = gate.Run(1.0, {"r": 6.0})
    [ci] = gate.compare([case], run, {}, home=False)
    [pc] = gate.compare([case], run, {}, home=True)
    assert (ci.level, pc.level) == ("ok", "warn")


def test_a_blocking_case_over_its_limit_fails():
    run = gate.Run(calibration=1.0, seconds={"tick": 1.3, "risk": 0.5})
    base = {"calibration": 1.0, "units": {"tick": 1.0, "risk": 0.5}}
    [tick, risk] = gate.compare(CASES, run, base)
    assert tick.level == "fail" and tick.ratio == pytest.approx(1.3)
    assert risk.level == "ok"


def test_the_ratio_is_taken_on_calibrated_units():
    # Twice the seconds on a machine twice as slow is no slowdown.
    run = gate.Run(calibration=2.0, seconds={"tick": 2.0, "risk": 1.0})
    base = {"calibration": 1.0, "units": {"tick": 1.0, "risk": 0.5}}
    assert [f.level for f in gate.compare(CASES, run, base)] == ["ok", "ok"]


def test_a_warning_case_over_its_limit_or_budget_only_warns():
    run = gate.Run(calibration=1.0, seconds={"tick": 1.0, "risk": 1.2})
    base = {"calibration": 1.0, "units": {"tick": 1.0, "risk": 0.5}}
    [_, risk] = gate.compare(CASES, run, base)
    assert risk.level == "warn"
    assert "2.40x" in risk.message
    assert "over its 1.00 s budget" in risk.message


def test_a_slowdown_inside_the_noise_floor_is_ignored():
    run = gate.Run(calibration=1.0, seconds={"tick": 0.004, "risk": 0.004})
    base = {"calibration": 1.0, "units": {"tick": 0.001, "risk": 0.001}}
    assert [f.level for f in gate.compare(CASES, run, base)] == ["ok", "ok"]


def test_a_case_without_a_baseline_is_new():
    run = gate.Run(calibration=1.0, seconds={"tick": 1.0, "risk": 0.5})
    [tick, _] = gate.compare(CASES, run, {"calibration": 1.0, "units": {"risk": 0.5}})
    assert tick.level == "new"


def _patch(monkeypatch, seconds: list[dict[str, float]]) -> list[str]:
    """Each measure() call returns the next run's seconds for its case."""
    calls: list[str] = []
    runs = iter(seconds)
    current: dict[str, float] = {}

    def calibrate() -> float:
        current.clear()
        current.update(next(runs))
        return 1.0

    def case(name: str, limit: float, blocks: bool) -> gate.Case:
        def measure() -> float:
            calls.append(name)
            return current[name]

        return gate.Case(name=name, limit=limit, blocks=blocks, budget=None, measure=measure)

    monkeypatch.setattr(gate, "calibrate", calibrate)
    monkeypatch.setattr(gate, "CASES", (case("tick", 1.25, True), case("risk", 1.5, False)))
    return calls


def _write(path, machine: str, units: dict[str, float]) -> None:
    path.write_text(json.dumps({"machines": {machine: {"calibration": 1.0, "units": units}}}))


def test_main_passes_when_nothing_slowed(tmp_path, monkeypatch, capsys):
    base = tmp_path / "baseline.json"
    _write(base, "m", {"tick": 1.0, "risk": 1.0})
    _patch(monkeypatch, [{"tick": 1.1, "risk": 1.0}])
    assert gate.main(["--baseline", str(base), "--machine", "m"]) == 0
    assert "tick" in capsys.readouterr().out


def test_main_measures_a_failing_case_again_before_it_fails(tmp_path, monkeypatch):
    base = tmp_path / "baseline.json"
    _write(base, "m", {"tick": 1.0, "risk": 1.0})
    calls = _patch(monkeypatch, [{"tick": 2.0, "risk": 1.0}, {"tick": 1.1, "risk": 1.0}])
    assert gate.main(["--baseline", str(base), "--machine", "m"]) == 0
    assert calls == ["tick", "risk", "tick"]


def test_main_fails_when_the_slowdown_holds(tmp_path, monkeypatch, capsys):
    base = tmp_path / "baseline.json"
    _write(base, "m", {"tick": 1.0, "risk": 1.0})
    _patch(monkeypatch, [{"tick": 2.0, "risk": 1.0}, {"tick": 1.9, "risk": 1.0}])
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    assert gate.main(["--baseline", str(base), "--machine", "m"]) == 1
    assert "::error::" in capsys.readouterr().out


def test_main_without_a_baseline_for_the_machine_passes_with_a_notice(
    tmp_path, monkeypatch, capsys
):
    base = tmp_path / "baseline.json"
    _write(base, "other", {"tick": 1.0})
    _patch(monkeypatch, [{"tick": 9.0, "risk": 9.0}])
    assert gate.main(["--baseline", str(base), "--machine", "m"]) == 0
    assert "no baseline for m" in capsys.readouterr().out


def test_update_stores_the_machine_and_keeps_the_others(tmp_path, monkeypatch):
    base = tmp_path / "baseline.json"
    _write(base, "other", {"tick": 1.0})
    _patch(monkeypatch, [{"tick": 0.5, "risk": 0.25}])
    assert gate.main(["--baseline", str(base), "--machine", "m", "--update"]) == 0
    stored = json.loads(base.read_text())["machines"]
    assert stored["other"]["units"] == {"tick": 1.0}
    assert stored["m"]["units"] == {"tick": 0.5, "risk": 0.25}
    assert stored["m"]["calibration"] == 1.0


def test_the_machine_key_names_ci_apart_from_a_pc(monkeypatch):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    assert gate.machine_key() == f"ci-{platform.system().lower()}"
    monkeypatch.delenv("GITHUB_ACTIONS")
    assert gate.machine_key() == f"local-{platform.system().lower()}"


def test_calibration_takes_a_positive_time():
    assert gate.calibrate(repeats=1) > 0


def test_the_stored_baseline_names_every_blocking_case():
    stored = json.loads(gate.DEFAULT_BASELINE.read_text())["machines"]
    names = {c.name for c in gate.CASES}
    blocking = {c.name for c in gate.CASES if c.blocks}
    for machine in stored.values():
        # A new case that only warns is measured by CI first and stored after.
        assert blocking <= set(machine["units"]) <= names


def test_out_writes_an_entry_ready_for_the_baseline(tmp_path, monkeypatch):
    base = tmp_path / "baseline.json"
    _write(base, "m", {"tick": 1.0, "risk": 1.0})
    _patch(monkeypatch, [{"tick": 1.0, "risk": 0.5}])
    out = tmp_path / "out.json"
    assert gate.main(["--baseline", str(base), "--machine", "m", "--out", str(out)]) == 0
    written = json.loads(out.read_text())
    assert written["m"]["units"] == {"tick": 1.0, "risk": 0.5}


# ---- lab time, memory and the load target (REQ-QUAL-PERF-6, -9, REQ-OPS-PERF-11) -----------


def test_the_capacity_cases_carry_the_written_budgets_and_only_warn():
    by_name = {c.name: c for c in gate.CASES}
    assert by_name["lab"].budget == 120.0  # REQ-QUAL-PERF-6
    assert (by_name["api_idle"].budget, by_name["api_idle"].unit) == (400.0, "MB")
    assert by_name["api_lab"].budget == 450.0  # 400 idle plus 50 per running job
    assert by_name["sign_in"].budget == 2.0
    assert by_name["today"].budget == 0.15
    assert by_name["tick_load"].budget == 5.0
    for name in ("lab", "api_idle", "api_lab", "sign_in", "today", "tick_load"):
        assert not by_name[name].blocks  # QUAL11: warn, never block


def test_the_lab_speed_targets_warn_and_never_block():
    """REQ-LAB-PERF-2 (owner LAB7): a quick run with budget 20 on 10 tickers
    and 2 years of bars under 2 minutes, a promotion run on the same basket
    under 30 minutes, measured on the owner's PC."""
    by_name = {c.name: c for c in gate.CASES}
    quick, promotion = by_name["lab_quick"], by_name["lab"]
    assert quick.budget == 120.0 and promotion.budget is not None and promotion.budget <= 1800.0
    assert gate.QUICK_LAB_DAYS >= 2 * 250
    for case in (quick, promotion):
        assert not case.blocks and case.home_budget and case.limit == 1.5


def test_memory_is_compared_without_the_calibration():
    case = gate.Case("api_idle", 1.2, False, 400.0, lambda: 1.0, unit="MB")
    base = {"calibration": 1.0, "units": {"api_idle": 250.0}}
    # A machine twice as slow holds the same memory.
    run = gate.Run(calibration=2.0, seconds={"api_idle": 255.0}, plain={"api_idle"})
    [ok] = gate.compare([case], run, base)
    assert ok.level == "ok" and ok.ratio == pytest.approx(1.02)
    run.seconds["api_idle"] = 420.0
    [over] = gate.compare([case], run, base)
    assert over.level == "warn"
    assert "over the 1.20x limit" in over.message and "over its 400.00 MB budget" in over.message


def test_a_home_pc_budget_is_not_judged_on_a_ci_runner():
    case = gate.Case("lab", 1.5, False, 120.0, lambda: 1.0, home_budget=True)
    run = gate.Run(calibration=1.0, seconds={"lab": 300.0})
    base = {"calibration": 1.0, "units": {"lab": 290.0}}
    assert gate.compare([case], run, base, home=False)[0].level == "ok"
    assert gate.compare([case], run, base, home=True)[0].level == "warn"


def test_a_warning_case_that_cannot_run_is_told_and_never_blocks(monkeypatch):
    def broken() -> float:
        raise RuntimeError("no server")

    monkeypatch.setattr(gate, "calibrate", lambda: 1.0)
    warns = gate.Case("today", 1.5, False, 0.15, broken)
    run = gate.measure([warns])
    [finding] = gate.compare([warns], run, {})
    assert finding.level == "warn" and "no server" in finding.message
    with pytest.raises(RuntimeError):
        gate.measure([gate.Case("tick", 1.25, True, None, broken)])
