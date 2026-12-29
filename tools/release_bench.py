"""The release benchmark on the owner's home PC (REQ-QUAL-PERF-8).

Run it on the home PC for each release, before the tag (CONTRIBUTING.md,
"Releases"). It runs ``python -m tools.benchmark all`` (storage, tick, lab
and API, about ten minutes), compares the budget figures with the stored
baseline of this machine, and warns about each one that is more than 20 %
worse. It never blocks the release: it always exits 0 (owner decision
QUAL11).

    uv run python -m tools.release_bench --report release-bench.md
    uv run python -m tools.release_bench --update        # store this PC's baseline
    uv run python -m tools.release_bench --input benchmark.json   # judge a stored run

Times are divided by the calibration work of ``tools.benchmark_gate`` run
just before, so a busy moment on the PC does not read as a slower Stonks.
Memory and bytes are compared as they are. A change smaller than the noise
floor of its unit is ignored. The baseline lives in
``tools/release_bench_baseline.json`` under ``local-<system>``.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from tools.benchmark_gate import calibrate, machine_key

REPO = Path(__file__).resolve().parents[1]
DEFAULT_BASELINE = Path(__file__).with_name("release_bench_baseline.json")
#: More than this many times the baseline warns (20 % worse).
LIMIT = 1.2
COMMAND = [sys.executable, "-m", "tools.benchmark", "all", "--out"]

#: The figures behind the budgets of docs/requirements/quality.md section 2,
#: all lower is better: the tick, lab runs, API latency and memory, and the
#: lake's size per ticker-year.
_TICK = ("tick_seconds_min",)
_STORAGE = ("duckdb_bytes_per_ticker_year", "parquet_bytes_per_ticker_year")
_API = ("api_rss_mb_start", "api_rss_mb_with_lab", "worker_rss_mb")
_LATENCY = ("p95_ms", "p99_ms")
_LOADS = ("idle", "lab_in_api", "lab_on_worker")

#: Smaller changes than these are noise, whatever the ratio.
NOISE = {"seconds": 0.05, "ms": 5.0, "mb": 15.0, "bytes": 0.0}

Level = Literal["ok", "warn", "new"]


@dataclass(frozen=True)
class Finding:
    name: str
    level: Level
    ratio: float | None
    message: str


def figures(report: Mapping[str, Any]) -> dict[str, float]:
    """The judged figures of one ``tools.benchmark all`` report, by name."""
    out: dict[str, float] = {}
    storage = report.get("storage") or {}
    for key in _STORAGE:
        if isinstance(storage.get(key), int | float):
            out[f"storage.{key}"] = float(storage[key])
    for run in report.get("tick") or []:
        label = f"s{run.get('strategies')}_p{run.get('portfolios')}"
        for key in _TICK:
            if isinstance(run.get(key), int | float):
                out[f"tick.{label}.{key}"] = float(run[key])
    for run in report.get("lab") or []:
        if isinstance(run.get("seconds"), int | float):
            out[f"lab.{run.get('preset')}.seconds"] = float(run["seconds"])
    api = report.get("api") or {}
    for key in _API:
        if isinstance(api.get(key), int | float):
            out[f"api.{key}"] = float(api[key])
    for load in _LOADS:
        for key in _LATENCY:
            value = (api.get(load) or {}).get(key)
            if isinstance(value, int | float):
                out[f"api.{load}.{key}"] = float(value)
    return out


def _unit(name: str) -> str:
    if name.endswith("_ms"):
        return "ms"
    if "_mb" in name:
        return "mb"
    if "bytes" in name:
        return "bytes"
    return "seconds"


def _timed(name: str) -> bool:
    return _unit(name) in ("seconds", "ms")


def compare(
    now: Mapping[str, float], calibration: float, baseline: Mapping[str, Any]
) -> list[Finding]:
    """One finding per figure of ``now`` against a machine's ``baseline``
    (``{"calibration": s, "figures": {name: value}}``)."""
    before: Mapping[str, float] = baseline.get("figures", {})
    base_cal = float(baseline.get("calibration") or calibration)
    findings = []
    for name, value in now.items():
        unit = _unit(name)
        if name not in before or before[name] <= 0:
            findings.append(
                Finding(name, "new", None, f"{name}: {value:g} {unit}, no baseline yet")
            )
            continue
        # The baseline as it would read on this machine at this moment.
        expected = before[name] * (calibration / base_cal if _timed(name) else 1.0)
        ratio = value / expected
        worse = ratio > LIMIT and value - expected > NOISE[unit]
        words = f"{ratio:.2f}x its baseline" + (f", over the {LIMIT:.1f}x limit" if worse else "")
        message = f"{name}: {value:g} {unit}, {words}"
        findings.append(Finding(name, "warn" if worse else "ok", ratio, message))
    return findings


def run_benchmark(out: Path) -> None:
    """``python -m tools.benchmark all --out OUT`` in this checkout."""
    subprocess.run([*COMMAND, str(out)], check=True, cwd=REPO, stdout=subprocess.DEVNULL)


def _load(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"machines": {}}
    return json.loads(path.read_text(encoding="utf-8"))


def _store(path: Path, machine: str, values: Mapping[str, float], calibration: float) -> None:
    data = _load(path)
    data.setdefault("machines", {})[machine] = {
        "calibration": round(calibration, 6),
        "figures": {k: round(v, 6) for k, v in sorted(values.items())},
        "measured_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _markdown(machine: str, findings: Sequence[Finding]) -> str:
    lines = [
        f"# Release benchmark on {machine}",
        "",
        f"Warns past {LIMIT:.1f} times the baseline. It never blocks the release.",
        "",
        "| Figure | Level | Against the baseline |",
        "|---|---|---|",
    ]
    for f in findings:
        ratio = "no baseline" if f.ratio is None else f"{f.ratio:.2f}x"
        lines.append(f"| {f.name} | {f.level} | {ratio} |")
    return "\n".join(lines) + "\n"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m tools.release_bench", description=__doc__)
    parser.add_argument("--baseline", type=Path, default=DEFAULT_BASELINE)
    parser.add_argument("--machine", default=None, help="baseline key (default: this machine)")
    parser.add_argument("--input", type=Path, default=None, help="judge this stored run")
    parser.add_argument("--update", action="store_true", help="store this run as the baseline")
    parser.add_argument("--report", type=Path, default=None, help="also write a Markdown table")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    machine = args.machine or machine_key()
    calibration = calibrate()
    if args.input is not None:
        report = json.loads(args.input.read_text(encoding="utf-8"))
    else:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "benchmark.json"
            run_benchmark(out)
            report = json.loads(out.read_text(encoding="utf-8"))
    now = figures(report)
    if args.update:
        _store(args.baseline, machine, now, calibration)
        print(f"stored the release baseline for {machine} in {args.baseline}")
        return 0
    baseline = _load(args.baseline).get("machines", {}).get(machine)
    if baseline is None:
        print(f"no release baseline for {machine}: nothing to compare. Store one with --update.")
        baseline = {"calibration": calibration, "figures": {}}
    findings = compare(now, calibration, baseline)
    for f in findings:
        print(f"{f.level.upper():5} {f.message}")
    slower = sum(f.level == "warn" for f in findings)
    noun = "figure" if slower == 1 else "figures"
    print(f"release benchmark: {slower} {noun} slower by more than 20 %, never blocking")
    if args.report is not None:
        args.report.write_text(_markdown(machine, findings), encoding="utf-8")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
