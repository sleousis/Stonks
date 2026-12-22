"""Mutation testing of the money paths with cosmic-ray (TT-04).

Each target is one module and the tests that guard it. For every target
the runner copies ``src/``, ``tests/``, ``tools/`` and ``pyproject.toml`` into a temp
folder, points ``PYTHONPATH`` at the copy, and lets cosmic-ray mutate the
copy. The working tree is never touched, so it is safe to run while you
work. It prints one line per target and writes a JSON summary.

    uv run --with cosmic-ray python -m tools.mutation                  # all targets
    uv run --with cosmic-ray python -m tools.mutation --only pnl,fills
    uv run --with cosmic-ray python -m tools.mutation --summary out.json
    uv run --with cosmic-ray python -m tools.mutation --jobs 4 --max-minutes 320

The gate (docs/roadmap.md, Phase 18) is a surviving-mutant rate under 10
percent. Runs are slow (every mutant runs the target's tests), so CI runs
this weekly and on demand (.github/workflows/mutation.yml), not per PR.

``--max-minutes`` ends the run in time: targets run ``--jobs`` at a time and
each gets an equal share. cosmic-ray tests mutants in random order, so a
target that runs out of time has tested a fair sample, and another one next
week. The summary says how many mutants were not run.
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]

#: The gate: surviving mutants per killed-or-survived mutant, in percent.
GATE_PERCENT = 10.0


@dataclass(frozen=True)
class Target:
    name: str
    module: str
    tests: tuple[str, ...]
    #: The money path it guards. A survivor in P&L, sizing, halts or order
    #: building opens an issue (tools/mutation_issue.py, REQ-QUAL-TEST-6).
    area: str
    timeout: float = 120.0


#: Money paths: orders, sizing, fills, risk rules, halts, the ledger sync,
#: drift and P&L.
TARGETS: tuple[Target, ...] = (
    Target("pnl", "src/stonks/production/pnl.py", ("tests/unit/test_pnl.py",), "P&L"),
    Target(
        "client_ids",
        "src/stonks/execution/orders.py",
        ("tests/unit/test_execution_orders.py",),
        "order building",
    ),
    Target(
        "orders",
        "src/stonks/portfolio/orders.py",
        ("tests/unit/test_portfolio_orders.py",),
        "order building",
    ),
    Target(
        "sizing",
        "src/stonks/portfolio/lots.py",
        ("tests/unit/test_lots.py", "tests/unit/test_pipeline_lots.py"),
        "sizing",
    ),
    Target(
        "fills",
        "src/stonks/backtest/fills.py",
        ("tests/unit/test_fills.py", "tests/unit/test_simulated_broker_fills.py"),
        "fills",
    ),
    Target("risk", "src/stonks/production/risk.py", ("tests/unit/test_risk.py",), "risk"),
    Target(
        "rules",
        "src/stonks/production/rules",
        (
            "tests/unit/test_risk_rules.py",
            "tests/unit/test_rules_book.py",
            "tests/unit/test_rules_circuit_breaker.py",
            "tests/unit/test_rules_position.py",
        ),
        "risk",
    ),
    Target(
        "halts",
        "src/stonks/production/halts.py",
        (
            "tests/integration/test_risk_halts.py",
            "tests/integration/test_risk_halts_edges.py",
            "tests/unit/test_production_halts_reason.py",
        ),
        "halts",
    ),
    Target(
        "ledger_sync",
        "src/stonks/execution/reconcile.py",
        ("tests/integration/test_reconcile.py",),
        "ledger",
    ),
    Target(
        "drift",
        "src/stonks/execution/drift.py",
        ("tests/unit/test_drift.py", "tests/unit/test_drift_cash.py"),
        "ledger",
    ),
    Target(
        "ibkr_orders",
        "src/stonks/execution/brokers/ibkr/orders.py",
        ("tests/unit/test_ibkr_orders.py",),
        "order building",
    ),
)


def config_text(target: Target, python: str = sys.executable) -> str:
    """The cosmic-ray config for one target."""
    tests = " ".join(target.tests)
    command = f'"{python}" -m pytest -x -q -p no:cacheprovider -p no:xdist {tests}'
    return (
        "[cosmic-ray]\n"
        f"module-path = {json.dumps(target.module)}\n"
        f"timeout = {target.timeout}\n"
        "excluded-modules = []\n"
        f"test-command = {json.dumps(command)}\n"
        "\n[cosmic-ray.distributor]\n"
        'name = "local"\n'
    )


def surviving_rate(outcomes: list[str]) -> float | None:
    """Survived over killed plus survived, in percent. Incompetent mutants
    (code that no longer imports or runs) do not count either way."""
    killed = outcomes.count("killed")
    survived = outcomes.count("survived")
    if killed + survived == 0:
        return None
    return 100.0 * survived / (killed + survived)


def outcome_name(outcome: Any) -> str:
    """``"killed"``, ``"survived"`` or ``"incompetent"``. cosmic-ray's enum
    prints as ``TestOutcome.KILLED``, so read its value."""
    return str(getattr(outcome, "value", outcome)).lower()


Span = tuple[tuple[int, int], tuple[int, int]]


def annotation_spans(source: str) -> list[Span]:
    """``((line, col), (end_line, end_col))`` of every type annotation.
    With ``from __future__ import annotations`` they are never evaluated,
    so a mutant inside one (``str | None`` to ``str + None``) is equivalent
    and only adds noise."""
    spans: list[Span] = []
    for node in ast.walk(ast.parse(source)):
        found: list[ast.expr | None] = []
        if isinstance(node, ast.arg):
            found.append(node.annotation)
        elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            found.append(node.returns)
        elif isinstance(node, ast.AnnAssign):
            found.append(node.annotation)
        for ann in found:
            if ann is not None and ann.end_lineno is not None and ann.end_col_offset is not None:
                spans.append(((ann.lineno, ann.col_offset), (ann.end_lineno, ann.end_col_offset)))
    return spans


def in_spans(pos: tuple[int, int], spans: list[Span]) -> bool:
    return any(start <= tuple(pos) < end for start, end in spans)


def _skip_annotation_mutants(session: Path, cwd: Path) -> int:
    """Mark mutants inside type annotations as skipped; returns how many."""
    from cosmic_ray.work_db import WorkDB, use_db
    from cosmic_ray.work_item import WorkerOutcome, WorkResult

    spans: dict[Path, list[Span]] = {}
    skipped = 0
    with use_db(str(session), WorkDB.Mode.open) as db:
        for item in list(db.work_items):
            for m in item.mutations:
                path = (cwd / m.module_path).resolve()
                if path not in spans:
                    spans[path] = annotation_spans(path.read_text(encoding="utf-8"))
                if in_spans(tuple(m.start_pos), spans[path]):
                    db.set_result(
                        item.job_id,
                        WorkResult(worker_outcome=WorkerOutcome.SKIPPED),
                    )
                    skipped += 1
                    break
    return skipped


def _outcomes(session: Path) -> tuple[list[str], list[dict[str, Any]], int]:
    """The outcomes, the survivors, and how many mutants were not run."""
    from cosmic_ray.work_db import WorkDB, use_db

    outcomes: list[str] = []
    survivors: list[dict[str, Any]] = []
    with use_db(str(session), WorkDB.Mode.open) as db:
        not_run = db.num_work_items - db.num_results
        for item, result in db.completed_work_items:
            outcome = outcome_name(result.test_outcome)
            outcomes.append(outcome)
            if outcome == "survived":
                for m in item.mutations:
                    survivors.append(
                        {
                            "file": Path(m.module_path).as_posix(),
                            "line": m.start_pos[0],
                            "operator": m.operator_name,
                        }
                    )
    return outcomes, survivors, not_run


def share_seconds(targets: int, jobs: int, max_minutes: float | None) -> float | None:
    """Seconds each target may take so that all of them, ``jobs`` at a time,
    end within ``max_minutes``. ``None`` means no limit."""
    if max_minutes is None:
        return None
    rounds = max(1, -(-targets // jobs))
    return max_minutes * 60 / rounds


def run_for(
    command: list[str],
    seconds: float | None,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
) -> bool:
    """Run ``command`` for at most ``seconds``. ``False`` when it was stopped
    on time, and ``CalledProcessError`` when it failed."""
    proc = subprocess.Popen(command, cwd=cwd, env=env)
    try:
        code = proc.wait(timeout=seconds)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()
        return False
    if code != 0:
        raise subprocess.CalledProcessError(code, command)
    return True


def run_target(target: Target, workdir: Path, seconds: float | None = None) -> dict[str, Any]:
    """Mutate one target for at most ``seconds`` and count the outcomes."""
    started = time.monotonic()
    copy = workdir / target.name
    # tests/conftest.py reads tools/quarantine.py, so tools/ comes too.
    for name in ("src", "tests", "tools"):
        shutil.copytree(ROOT / name, copy / name, ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy2(ROOT / "pyproject.toml", copy / "pyproject.toml")
    config = copy / "cosmic-ray.toml"
    config.write_text(config_text(target))
    session = copy / "session.sqlite"
    env = {**os.environ, "PYTHONPATH": str(copy / "src")}

    def cosmic_ray(*args: str) -> None:
        subprocess.run(
            [sys.executable, "-m", "cosmic_ray.cli", *args],
            cwd=copy,
            env=env,
            check=True,
        )

    # The target's tests must pass on the unmutated copy first: otherwise
    # every mutant would count as killed.
    cosmic_ray("baseline", str(config))
    cosmic_ray("init", str(config), str(session))
    skipped = _skip_annotation_mutants(session, copy)
    left = None if seconds is None else max(1.0, seconds - (time.monotonic() - started))
    # Each outcome is stored as it lands, so a stopped run keeps its results.
    run_for(
        [sys.executable, "-m", "cosmic_ray.cli", "exec", str(config), str(session)],
        left,
        cwd=copy,
        env=env,
    )
    outcomes, survivors, not_run = _outcomes(session)
    return {
        "target": target.name,
        "module": target.module,
        "area": target.area,
        "mutants": sum(o in {"killed", "survived", "incompetent"} for o in outcomes),
        "not_run": not_run,
        "skipped_in_annotations": skipped,
        "killed": outcomes.count("killed"),
        "survived": outcomes.count("survived"),
        "incompetent": outcomes.count("incompetent"),
        "surviving_percent": surviving_rate(outcomes),
        "survivors": survivors,
    }


def _line(result: dict[str, Any]) -> str:
    """One target's result, for the log."""
    if "error" in result:
        return f"{result['target']:<12} FAILED: {result['error']}"
    rate = result["surviving_percent"]
    shown = "n/a" if rate is None else f"{rate:.1f}%"
    return (
        f"{result['target']:<12} {result['mutants']:>5} mutants  "
        f"{result['survived']:>4} survived  {shown} surviving  {result['not_run']} not run"
    )


def run_all(
    targets: list[Target],
    workdir: Path,
    jobs: int,
    seconds: float | None,
    run: Callable[[Target, Path, float | None], dict[str, Any]],
) -> list[dict[str, Any]]:
    """Run the targets ``jobs`` at a time. A target whose own run breaks is
    reported with an ``error`` and does not lose the others."""

    def one(target: Target) -> dict[str, Any]:
        try:
            result = run(target, workdir, seconds)
        except (subprocess.CalledProcessError, OSError) as exc:
            result = {
                "target": target.name,
                "module": target.module,
                "area": target.area,
                "error": str(exc),
                "mutants": 0,
                "not_run": 0,
                "killed": 0,
                "survived": 0,
                "incompetent": 0,
                "surviving_percent": None,
                "survivors": [],
            }
        print(_line(result), flush=True)
        return result

    with ThreadPoolExecutor(max_workers=jobs) as pool:
        return list(pool.map(one, targets))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--only", help="comma-separated target names")
    parser.add_argument("--summary", type=Path, default=Path("mutation-summary.json"))
    parser.add_argument("--jobs", type=int, default=1, help="targets to run at once")
    parser.add_argument(
        "--max-minutes", type=float, help="stop on time and report what was tested so far"
    )
    args = parser.parse_args(argv)
    if args.jobs < 1:
        parser.error("--jobs must be 1 or more")
    wanted = {name.strip() for name in args.only.split(",") if name.strip()} if args.only else None
    unknown = sorted((wanted or set()) - {t.name for t in TARGETS})
    if unknown:
        # A typo would otherwise drop that target and still pass the gate.
        parser.error(f"unknown target(s): {', '.join(unknown)}")
    targets = [t for t in TARGETS if wanted is None or t.name in wanted]
    seconds = share_seconds(len(targets), args.jobs, args.max_minutes)
    # A stopped run can leave one test process behind for a moment, which may
    # still hold a file in the copy.
    with tempfile.TemporaryDirectory(prefix="stonks-mutation-", ignore_cleanup_errors=True) as tmp:
        results = run_all(targets, Path(tmp), args.jobs, seconds, run_target)
    outcomes = [
        outcome
        for r in results
        for outcome in ["killed"] * r["killed"] + ["survived"] * r["survived"]
    ]
    total = surviving_rate(outcomes)
    summary = {"gate_percent": GATE_PERCENT, "surviving_percent": total, "targets": results}
    args.summary.write_text(json.dumps(summary, indent=2))
    shown = "n/a" if total is None else f"{total:.1f}%"
    print(f"total surviving: {shown} (gate {GATE_PERCENT:.0f}%)")
    broken = any("error" in r for r in results)
    return 0 if total is not None and total < GATE_PERCENT and not broken else 1


if __name__ == "__main__":
    raise SystemExit(main())
