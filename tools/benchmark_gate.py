"""The CI slowdown gate over the throughput benchmarks (docs/capacity.md).

    uv run python -m tools.benchmark_gate            # compare with the stored baseline
    uv run python -m tools.benchmark_gate --update   # store this machine's numbers

Each case runs a small, seeded version of a ``tools.benchmark`` section and
takes its best time. The times are divided by a calibration run of fixed
Python, numpy, pandas and SQLite work on the same machine, so a slower
runner does not read as a slower Stonks. The baseline
(``tools/benchmark_baseline.json``) holds those calibrated units per
machine: ``ci-linux`` for the GitHub runner, ``local-<system>`` for a PC.

- ``tick`` fails the gate past 1.25 times its baseline (REQ-OPS-PERF-7).
- ``tick_20_strategies`` and ``tick_20_portfolios`` fail it past 1.25 times
  and warn past 5 seconds (REQ-OPS-PERF-2).
- ``ingest`` fails it past 1.5 times (REQ-DATA-STORE-16), and so do
  ``ingest_parquet`` (the same ingest on the Parquet store) and
  ``ingest_history`` (a ticker's whole history on the Parquet store).
- ``screener`` (every screen metric on 5,000 synthetic tickers,
  ``tools/screener_bench.py``) fails it past 1.5 times its baseline and
  warns past 2 seconds (REQ-UNIV-SCR-12). Its CI baseline (about 36 s)
  is from before the ``setup_*`` metrics shared one read, which took a home
  PC from 27 s to 4.6 s: take the next CI figure as the new baseline.
- ``risk``, ``tickets``, ``registry`` and the two ``preview`` cases only
  warn, past 1.5 times or past their own budget (REQ-PORT-RULE-23,
  REQ-EXEC-TKT-17, REQ-STRAT-LIM-10, REQ-EXEC-MAN-19, owner decision
  EXEC11: a benchmark warns and never blocks a release).
- ``tick_full`` (REQ-QUAL-PERF-5), ``reads_p95`` and ``reads_p99``
  (REQ-QUAL-PERF-1), ``kill_switch``, ``ticket_approval``, ``preview_paper_http``
  and ``preview_live_http`` (REQ-QUAL-PERF-2) only warn too (owner decision
  QUAL11). The API cases share one server run each, and the live preview's
  broker answers at once, so the case times Stonks and not the broker.
- ``reads_lab`` and ``reads_people`` (``tools/load_jobs.py``) only warn too:
  read times while lab runs work in the API (REQ-OPS-PERF-3, REQ-API-OPS-7).
- ``lab_quick``: a ``quick`` lab run with budget 20 on 10 tickers and 2
  years of daily bars warns past 2 minutes, and ``lab`` (a ``promotion``
  run on the same basket) warns past 120 s, well inside the 30 minutes the
  owner set (REQ-LAB-PERF-2, owner LAB7). Both only warn.
- ``lab``, ``api_idle`` and ``api_lab`` (memory), ``sign_in``, ``today`` and
  ``tick_load`` (the load target of ``tools/load_target.py``) only warn too
  (REQ-QUAL-PERF-6, REQ-QUAL-PERF-9, REQ-OPS-PERF-11, owner decision QUAL11).
  Their time budgets are the owner's home PC's, so a GitHub runner compares
  them with its own baseline only. Memory is never calibrated.
- ``swing_ratio``: one year of ``investments_swing`` with the playbook
  defaults against the classic rules warns past 1.5 times
  (REQ-STRAT-CAT-20).
- ``option_pricing``: p95 seconds to solve one expiry's IV and Greeks
  (REQ-ADV-OPTPRICE-10) only warns too, past 2 seconds on the home PC
  (owner decision ADV12).

A case over its limit is measured once more, calibration included, and
keeps its better time, so one noisy moment on a shared runner does not fail
the build. A slowdown smaller than :data:`NOISE_FLOOR_SECONDS` is ignored.
A machine with no baseline passes with a notice.
"""

from __future__ import annotations

import argparse
import functools
import json
import math
import os
import platform
import sqlite3
import subprocess
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import numpy as np
import pandas as pd

from tools.benchmark import SWING_RATIO_BUDGET
from tools.load_jobs import LAB_P95_MS, PEOPLE_RATIO, JobsReport, bench_load_jobs
from tools.load_target import TARGET, LoadReport

DEFAULT_BASELINE = Path(__file__).with_name("benchmark_baseline.json")

#: Slowdowns smaller than this many seconds are noise, whatever the ratio.
NOISE_FLOOR_SECONDS = 0.005

#: Growth of resident memory smaller than this is noise.
NOISE_FLOOR_MB = 15.0

#: Two years of daily bars, for the ``lab_quick`` case (REQ-LAB-PERF-2).
QUICK_LAB_DAYS = 504

#: Names of the ``swing_ratio`` case, enough to trade and quick on a runner.
SWING_TICKERS = 60

Level = Literal["ok", "warn", "fail", "new"]
Unit = Literal["s", "MB", "x"]


@dataclass(frozen=True)
class Case:
    name: str
    #: Allowed ratio of the calibrated time to the baseline.
    limit: float
    #: Over the limit fails the gate (else it warns).
    blocks: bool
    #: What the case should stay under, in ``unit`` (warns), or None.
    budget: float | None
    #: One measurement in ``unit`` (the section's best time).
    measure: Callable[[], float]
    #: ``MB`` is compared as it is, seconds by the machine's speed. ``x`` is a
    #: plain ratio, judged by its budget only.
    unit: Unit = "s"
    #: The budget is written for the owner's PC: CI does not judge it.
    home_budget: bool = False


def _tick() -> float:
    from tools.benchmark import bench_tick_once

    return bench_tick_once(5, 1, n_tickers=30, ticks=5)["tick_seconds_min"]


def _tick_20_strategies() -> float:
    from tools.benchmark import bench_tick_once

    return bench_tick_once(20, 1, n_tickers=30, ticks=4)["tick_seconds_min"]


def _tick_20_portfolios() -> float:
    from tools.benchmark import bench_tick_once

    return bench_tick_once(5, 20, n_tickers=30, ticks=4)["tick_seconds_min"]


def _tick_full() -> float:
    from tools.benchmark import bench_tick_full

    return bench_tick_full()["tick_seconds_min"]


@functools.cache
def _reads() -> dict[str, Any]:
    from tools.bench_api import bench_reads

    return bench_reads(20, seconds=20.0)


@functools.cache
def _actions() -> dict[str, Any]:
    from tools.bench_api import bench_actions

    return bench_actions(20, batch=50)


def _ingest() -> float:
    from tools.benchmark import bench_ingest

    return bench_ingest(300, history_days=260, runs=3)["seconds"]


def _screener() -> float:
    from tools.screener_bench import metrics_seconds

    return metrics_seconds(5000, 300, repeat=3)


def _ingest_parquet() -> float:
    """The daily ingest on the Parquet store the owner's lake runs on
    (performance plan row 9)."""
    from tools.benchmark import bench_ingest

    return bench_ingest(100, history_days=260, runs=3, backend="parquet")["seconds"]


def _ingest_history() -> float:
    """A backfill's whole-history write of new tickers on the Parquet store."""
    from tools.benchmark import bench_ingest_history

    return bench_ingest_history(5, years=27, runs=2, backend="parquet")["seconds"]


def _risk() -> float:
    from tools.benchmark import bench_risk

    return bench_risk(100, repeats=5)["seconds"]


def _construction() -> float:
    from tools.benchmark import bench_construction

    return bench_construction(500, 10)["seconds"]


def _tickets() -> float:
    from tools.benchmark import bench_tickets

    return bench_tickets(50, batches=20, backlog=2000)["p95_seconds"]


def _registry() -> float:
    from tools.benchmark import bench_registry

    return bench_registry(2000, 20, samples=20)["seconds"]


def _preview_paper() -> float:
    return _preview()["paper_p95_seconds"]


def _preview_live() -> float:
    return _preview()["live_p95_seconds"]


@functools.cache
def _preview() -> dict[str, Any]:
    """One run serves both cases: they only warn, so none is measured again."""
    from tools.benchmark import bench_preview

    return bench_preview(50, samples=20, broker_delay=0.1)


@functools.cache
def _load_jobs() -> JobsReport:
    """One server run feeds both cases. A round that did not run clean is no
    measurement."""
    report = bench_load_jobs(15.0)
    rounds = (report.one_person, report.during_one_job, report.during_two_jobs)
    if any(r.errors for r in rounds) or set(report.jobs) != {"running"}:
        raise RuntimeError(f"the load test did not run clean: {report}")
    return report


def _option_pricing() -> float:
    from tools.benchmark import bench_option_pricing

    return bench_option_pricing(200, samples=20)["p95_seconds"]


def _lab() -> float:
    from tools.benchmark import bench_lab

    return bench_lab(("promotion",), workers=4)[0]["seconds"]


def _lab_quick() -> float:
    """A ``quick`` run with budget 20 on 10 tickers and 2 years of daily
    bars (REQ-LAB-PERF-2, owner LAB7)."""
    from tools.benchmark import bench_lab

    return bench_lab(("quick",), days=QUICK_LAB_DAYS, budget=20)[0]["seconds"]


def _swing_ratio() -> float:
    """The playbook defaults of ``investments_swing`` against its classic
    rules, on the same bars and the same machine (REQ-STRAT-CAT-20)."""
    from tools.benchmark import bench_swing

    out = bench_swing(SWING_TICKERS, repeats=2)
    if not out["classic_fills"] or not out["playbook_fills"]:
        raise RuntimeError(f"the swing benchmark traded nothing: {out}")
    return out["ratio"]


@functools.cache
def _memory() -> dict[str, float]:
    from tools.benchmark import bench_memory

    out = bench_memory()
    if out["idle_mb"] is None or out["with_lab_mb"] is None:
        raise RuntimeError(f"the API's memory could not be read: {out}")
    return out


@functools.cache
def _load() -> LoadReport:
    from tools.load_target import bench_load

    return bench_load()


def _today_seconds() -> float:
    report = _load()
    if report.today.errors or report.today_during_tick.errors or report.tick_status != "succeeded":
        raise RuntimeError(f"the load test did not run clean: {report}")
    return max(report.today.p95_ms, report.today_during_tick.p95_ms) / 1000


CASES: tuple[Case, ...] = (
    Case("tick", 1.25, blocks=True, budget=None, measure=_tick),
    Case("tick_20_strategies", 1.25, blocks=True, budget=5.0, measure=_tick_20_strategies),
    Case("tick_20_portfolios", 1.25, blocks=True, budget=5.0, measure=_tick_20_portfolios),
    Case("tick_full", 1.5, blocks=False, budget=300.0, measure=_tick_full),
    Case("ingest", 1.5, blocks=True, budget=None, measure=_ingest),
    Case("ingest_parquet", 1.5, blocks=True, budget=None, measure=_ingest_parquet),
    Case("ingest_history", 1.5, blocks=True, budget=None, measure=_ingest_history),
    Case("screener", 1.5, blocks=True, budget=2.0, measure=_screener),  # REQ-UNIV-SCR-12
    Case("risk", 1.5, blocks=False, budget=1.0, measure=_risk),
    Case("construction", 1.5, blocks=False, budget=2.0, measure=_construction),
    Case("tickets", 1.5, blocks=False, budget=2.0, measure=_tickets),
    Case("registry", 1.5, blocks=False, budget=1.0, measure=_registry),
    Case("preview_paper", 1.5, blocks=False, budget=2.0, measure=_preview_paper),
    Case("preview_live", 1.5, blocks=False, budget=5.0, measure=_preview_live),
    Case("reads_p95", 1.5, False, 0.15, lambda: _reads()["p95_ms"] / 1000),
    # The slowest 1 in 100 swings more from run to run.
    Case("reads_p99", 2.0, False, 0.5, lambda: _reads()["p99_ms"] / 1000),
    Case("kill_switch", 1.5, False, 1.0, lambda: _actions()["kill_switch"]["p95_seconds"]),
    Case("ticket_approval", 1.5, False, 2.0, lambda: _actions()["ticket_approval"]["p95_seconds"]),
    Case("preview_paper_http", 1.5, False, 2.0, lambda: _actions()["preview_paper"]["p95_seconds"]),
    Case("preview_live_http", 1.5, False, 5.0, lambda: _actions()["preview_live"]["p95_seconds"]),
    Case(
        "reads_lab",
        1.5,
        blocks=False,
        budget=LAB_P95_MS / 1000,
        measure=lambda: _load_jobs().during_one_job.p95_ms / 1000,
    ),
    Case(
        "reads_people",
        math.inf,
        blocks=False,
        budget=PEOPLE_RATIO,
        measure=lambda: _load_jobs().people_ratio,
        unit="x",
        # A shared runner has too few cores for two jobs, a server and ten people.
        home_budget=True,
    ),
    Case("lab", 1.5, blocks=False, budget=120.0, measure=_lab, home_budget=True),
    Case("lab_quick", 1.5, blocks=False, budget=120.0, measure=_lab_quick, home_budget=True),
    # A ratio of two runs on one machine: no baseline, no calibration.
    Case(
        "swing_ratio",
        math.inf,
        blocks=False,
        budget=SWING_RATIO_BUDGET,
        measure=_swing_ratio,
        unit="x",
    ),
    Case(
        "option_pricing",
        1.5,
        blocks=False,
        budget=2.0,
        measure=_option_pricing,
        home_budget=True,
    ),
    Case("api_idle", 1.2, False, 400.0, lambda: _memory()["idle_mb"], unit="MB"),
    Case("api_lab", 1.2, False, 450.0, lambda: _memory()["with_lab_mb"], unit="MB"),
    Case(
        "sign_in",
        1.5,
        False,
        TARGET.sign_in_p95_ms / 1000,
        lambda: _load().sign_in_p95_ms / 1000,
        home_budget=True,
    ),
    Case("today", 1.5, False, TARGET.today_p95_ms / 1000, _today_seconds, home_budget=True),
    Case(
        "tick_load",
        1.5,
        False,
        TARGET.tick_seconds,
        lambda: _load().tick_seconds,
        home_budget=True,
    ),
)


@dataclass
class Run:
    calibration: float
    #: Each case's measurement, in seconds (or MB for a memory case).
    seconds: dict[str, float] = field(default_factory=dict)
    #: The memory cases: never divided by the calibration.
    plain: set[str] = field(default_factory=set)
    #: Warning cases that could not be measured, and why.
    broken: dict[str, str] = field(default_factory=dict)

    def scale(self, name: str) -> float:
        return 1.0 if name in self.plain else self.calibration

    def units(self, name: str) -> float:
        return self.seconds[name] / self.scale(name)


@dataclass(frozen=True)
class Finding:
    name: str
    level: Level
    seconds: float
    ratio: float | None
    message: str


# ---- calibration ----------------------------------------------------------------------


def _calibration_work() -> None:
    """Fixed work in the mix the cases spend their time on."""
    total = 0
    for i in range(200_000):
        total += i * i % 7
    rng = np.random.default_rng(1)
    matrix = rng.normal(size=(200, 200))
    _ = matrix @ matrix
    frame = pd.DataFrame({"k": np.arange(100_000) % 100, "v": rng.normal(size=100_000)})
    _ = frame.groupby("k")["v"].sum()
    con = sqlite3.connect(":memory:")
    try:
        con.execute("CREATE TABLE t (a INTEGER PRIMARY KEY, b TEXT)")
        con.executemany("INSERT INTO t VALUES (?, ?)", ((i, str(i)) for i in range(30_000)))
        con.execute("SELECT count(*), sum(a) FROM t WHERE b LIKE '1%'").fetchone()
    finally:
        con.close()


def calibrate(repeats: int = 5) -> float:
    """Best seconds of the calibration work over ``repeats`` runs."""
    best = float("inf")
    for _ in range(max(1, repeats)):
        started = time.perf_counter()
        _calibration_work()
        best = min(best, time.perf_counter() - started)
    return best


# ---- measuring and comparing ----------------------------------------------------------


def measure(cases: Sequence[Case]) -> Run:
    run = Run(calibration=calibrate())
    for case in cases:
        if case.unit != "s":
            run.plain.add(case.name)
        try:
            run.seconds[case.name] = case.measure()
        except Exception as exc:
            if case.blocks:
                raise
            # A warning case that cannot run is told, and never blocks.
            run.broken[case.name] = f"{type(exc).__name__}: {exc}"
    return run


def compare(
    cases: Sequence[Case], run: Run, baseline: Mapping[str, Any], *, home: bool = True
) -> list[Finding]:
    """One finding per case of ``run`` against a machine's ``baseline``
    (``{"calibration": s, "units": {case: units}}``). Off the owner's PC
    (``home`` false) a ``home_budget`` is not judged."""
    units: Mapping[str, float] = baseline.get("units", {})
    findings = []
    for case in cases:
        if case.name in run.broken:
            why = run.broken[case.name]
            message = f"{case.name}: not measured, {why}"
            findings.append(Finding(case.name, "warn", 0.0, None, message))
            continue
        seconds = run.seconds[case.name]
        floor = NOISE_FLOOR_MB if case.unit == "MB" else NOISE_FLOOR_SECONDS
        notes: list[str] = []
        level: Level = "ok"
        ratio = None
        if case.unit == "x":
            notes.append("a ratio, no baseline")
        elif case.name not in units:
            level = "new"
            notes.append("no baseline yet")
        else:
            ratio = run.units(case.name) / units[case.name]
            # The baseline's time scaled to this machine's speed.
            expected = units[case.name] * run.scale(case.name)
            if ratio > case.limit and seconds - expected > floor:
                level = "fail" if case.blocks else "warn"
                notes.append(f"{ratio:.2f}x its baseline, over the {case.limit:.2f}x limit")
            else:
                notes.append(f"{ratio:.2f}x its baseline")
        judged = case.budget is not None and (home or not case.home_budget)
        if judged and case.budget is not None and seconds > case.budget:
            notes.append(f"over its {case.budget:.2f} {case.unit} budget")
            if level in ("ok", "new"):
                level = "warn"
        message = f"{case.name}: {seconds:.4f} {case.unit}, " + ", ".join(notes)
        findings.append(Finding(case.name, level, seconds, ratio, message))
    return findings


# ---- baseline file --------------------------------------------------------------------


def machine_key() -> str:
    """``ci-<system>`` on GitHub Actions, else ``local-<system>``."""
    where = "ci" if os.environ.get("GITHUB_ACTIONS") == "true" else "local"
    return f"{where}-{platform.system().lower()}"


def load_baseline(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"machines": {}}
    return json.loads(path.read_text(encoding="utf-8"))


def store(path: Path, machine: str, run: Run) -> None:
    data = load_baseline(path)
    data.setdefault("machines", {})[machine] = entry(run)
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def entry(run: Run) -> dict[str, Any]:
    """The baseline entry for ``run``, as stored under its machine key."""
    return {
        "calibration": round(run.calibration, 6),
        "units": {name: round(run.units(name), 6) for name in run.seconds},
        "seconds": {name: round(s, 6) for name, s in run.seconds.items()},
        "platform": platform.platform(),
        "python": platform.python_version(),
        "commit": _commit(),
        "measured_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }


def _commit() -> str | None:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, check=False
        )
    except OSError:
        return None
    return out.stdout.strip() or None


# ---- entry point ----------------------------------------------------------------------


def _report(findings: Sequence[Finding]) -> None:
    annotate = os.environ.get("GITHUB_ACTIONS") == "true"
    for f in findings:
        print(f"{f.level.upper():5} {f.message}")
        if annotate and f.level == "fail":
            print(f"::error::benchmark {f.message}")
        elif annotate and f.level == "warn":
            print(f"::warning::benchmark {f.message}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m tools.benchmark_gate", description=__doc__)
    parser.add_argument("--baseline", type=Path, default=DEFAULT_BASELINE)
    parser.add_argument("--machine", default=None, help="baseline key (default: this machine)")
    parser.add_argument("--update", action="store_true", help="store this run as the baseline")
    parser.add_argument("--out", type=Path, default=None, help="also write the run as JSON")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    from stonks.logging import configure_logging

    args = build_parser().parse_args(argv)
    configure_logging(level="ERROR")
    machine = args.machine or machine_key()
    home = not machine.startswith("ci-")
    cases = CASES
    run = measure(cases)
    if args.out is not None:
        # Ready to paste into the baseline under "machines".
        out = {machine: entry(run)}
        args.out.write_text(json.dumps(out, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if args.update:
        store(args.baseline, machine, run)
        print(f"stored the baseline for {machine} in {args.baseline}")
        _report(compare(cases, run, {}, home=home))
        return 0
    baseline = load_baseline(args.baseline).get("machines", {}).get(machine)
    if baseline is None:
        print(f"no baseline for {machine}: the gate passes. Store one with --update.")
        _report(compare(cases, run, {}, home=home))
        return 0
    findings = compare(cases, run, baseline, home=home)
    over = [c for c, f in zip(cases, findings, strict=True) if f.level == "fail"]
    if over:
        # Once more, calibration included; each case keeps its better time.
        again = Run(calibration=calibrate())
        for case in over:
            again.seconds[case.name] = case.measure()
        for case in over:
            if again.units(case.name) < run.units(case.name):
                run.seconds[case.name] = again.units(case.name) * run.calibration
        findings = compare(cases, run, baseline, home=home)
    _report(findings)
    return 1 if any(f.level == "fail" for f in findings) else 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
