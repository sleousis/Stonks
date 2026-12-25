"""The benchmark command: data, engines in child processes, verdicts,
results file."""

from __future__ import annotations

import argparse
import json
import os
import platform
import subprocess
import sys
import tempfile
import time
from collections.abc import Sequence
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from tools.engine_bench.cases import CASES, SEED, Case, CostRule
from tools.engine_bench.compare import EngineResult, compare, trade_digest
from tools.engine_bench.data import write_bars
from tools.engine_bench.engines import engines

ROOT = Path(__file__).resolve().parents[2]
RESULTS = ROOT / "docs" / "benchmarks" / "results"
#: Every engine a published case is compared across.
REQUIRED = ("stonks", "nautilus", "lean")


def machine() -> dict[str, Any]:
    out: dict[str, Any] = {
        "platform": platform.platform(),
        "python": platform.python_version(),
        "processor": platform.processor(),
        "cpus": os.cpu_count(),
    }
    try:
        import psutil

        out["memory_gb"] = round(psutil.virtual_memory().total / 1e9, 1)
    except ImportError:  # pragma: no cover - psutil is a dependency
        pass
    return out


def _peak_memory_mb() -> float | None:
    try:
        import psutil

        info = psutil.Process().memory_info()
        peak = getattr(info, "peak_wset", None)
        if peak:
            return round(peak / 1e6, 1)
    except ImportError:  # pragma: no cover
        pass
    try:
        import resource  # Unix only

        kib = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        scale = 1 if sys.platform == "darwin" else 1024
        return round(kib * scale / 1e6, 1)
    except ImportError:
        return None


def _one_core() -> None:
    """Pin this process to one core, the unit REQ-LEAD-SPEED-4 counts."""
    for name in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS"):
        os.environ[name] = "1"
    try:
        import psutil

        psutil.Process().cpu_affinity([0])
    except (ImportError, AttributeError, OSError):
        pass


def child(engine_name: str, case: Case, work: Path, cost: CostRule) -> dict[str, Any]:
    """Run one engine on one case in this process and report it."""
    _one_core()
    engine = engines()[engine_name]
    started = time.perf_counter()
    runs = engine.run(case, work, cost)
    seconds = time.perf_counter() - started
    trades = [
        t if len(runs) == 1 else type(t)(t.timestamp, f"{i}:{t.ticker}", t.side, t.quantity)
        for i, run in enumerate(runs)
        for t in run.trades
    ]
    return {
        "seconds": seconds,
        "peak_memory_mb": _peak_memory_mb(),
        "final_values": [r.final_value for r in runs],
        "trade_count": len(trades),
        "trade_digest": trade_digest(trades),
    }


def _spawn(engine: str, case: Case, scale: float, work: Path, cost: CostRule) -> dict[str, Any]:
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    cmd = [
        sys.executable,
        "-m",
        "tools.engine_bench",
        "child",
        "--engine",
        engine,
        "--case",
        case.id,
        "--scale",
        str(scale),
        "--work",
        str(work),
        "--fee",
        str(cost.fee_per_order),
    ]
    out = subprocess.run(
        cmd, cwd=ROOT, capture_output=True, text=True, check=False, creationflags=flags
    )
    if out.returncode != 0:
        tail = (out.stderr or out.stdout).strip().splitlines()[-1:] or ["no output"]
        raise RuntimeError(f"{engine} failed: {tail[0]}")
    return json.loads(out.stdout.strip().splitlines()[-1])


def run_case(
    case: Case, names: Sequence[str], scale: float, cost: CostRule, root: Path
) -> dict[str, Any]:
    registry = engines()
    bars = write_bars(case, root / "bars")
    results: dict[str, EngineResult] = {}
    for name in names:
        engine = registry[name]
        reason = engine.missing()
        if reason is not None:
            results[name] = EngineResult(name, "not_run", reason=reason, version=engine.version())
            continue
        work = root / name / case.id
        try:
            engine.prepare(case, bars, work)
            measured = _spawn(name, case, scale, work, cost)
        except Exception as exc:
            results[name] = EngineResult(name, "not_run", reason=str(exc), version=engine.version())
            continue
        seconds = float(measured["seconds"])
        results[name] = EngineResult(
            name,
            "ran",
            version=engine.version(),
            seconds=round(seconds, 3),
            bars_per_second=round(case.total_bars * case.trials / seconds) if seconds else None,
            peak_memory_mb=measured["peak_memory_mb"],
            final_values=tuple(measured["final_values"]),
            trade_count=int(measured["trade_count"]),
            trade_digest=str(measured["trade_digest"]),
        )
    verdict = compare(results, REQUIRED)
    return {
        "id": case.id,
        "title": case.title,
        "interval": case.interval,
        "tickers": case.tickers,
        "bars": case.bars,
        "trials": case.trials,
        "verdict": "comparable" if verdict.comparable else "not comparable",
        "reason": verdict.reason,
        "engines": [asdict(results[n]) for n in names],
    }


def run(
    case_ids: Sequence[str],
    names: Sequence[str],
    scale: float,
    cost: CostRule,
    keep: Path | None = None,
) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="engine-bench-") as tmp:
        root = keep or Path(tmp)
        cases = [run_case(CASES[c].scaled(scale), names, scale, cost, root / c) for c in case_ids]
    return {
        "benchmark": "engines",
        "measured_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "seed": SEED,
        "scale": scale,
        "full": scale >= 1.0 and set(case_ids) == set(CASES) and set(REQUIRED) <= set(names),
        "cost_rule": asdict(cost),
        "machine": machine(),
        "cases": cases,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m tools.engine_bench")
    sub = parser.add_subparsers(dest="command", required=True)
    go = sub.add_parser("run", help="run the cases and write the results")
    go.add_argument("--cases", default=",".join(CASES))
    go.add_argument("--engines", default=",".join(REQUIRED))
    go.add_argument("--scale", type=float, default=1.0)
    go.add_argument("--fee", type=float, default=CostRule().fee_per_order)
    go.add_argument("--out", type=Path, default=None)
    go.add_argument("--keep", type=Path, default=None, help="keep the bars and work here")
    one = sub.add_parser("child", help=argparse.SUPPRESS)
    one.add_argument("--engine", required=True)
    one.add_argument("--case", required=True)
    one.add_argument("--scale", type=float, required=True)
    one.add_argument("--work", type=Path, required=True)
    one.add_argument("--fee", type=float, required=True)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    cost = CostRule(fee_per_order=args.fee)
    if args.command == "child":
        case = CASES[args.case].scaled(args.scale)
        print(json.dumps(child(args.engine, case, args.work, cost)))
        return 0
    case_ids = [c for c in args.cases.split(",") if c]
    names = [n for n in args.engines.split(",") if n]
    unknown = [c for c in case_ids if c not in CASES] + [n for n in names if n not in engines()]
    if unknown:
        print(f"unknown: {', '.join(unknown)}", file=sys.stderr)
        return 2
    result = run(case_ids, names, args.scale, cost, args.keep)
    out = args.out
    if out is None and result["full"]:
        out = RESULTS / f"engines-{result['measured_at'][:10]}.json"
    text = json.dumps(result, indent=2)
    if out is not None:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0
