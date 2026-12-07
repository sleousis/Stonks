"""Refresh ``tools/test_durations.json`` from CI's junit reports.

Every CI shard (the Python suite in ``CI``, the browser journeys in
``E2E``) writes ``junit-<suite>-<shard>.xml`` and uploads it as the artifact
``junit-<suite>-<shard>``. This tool downloads those reports from the
latest successful run of each workflow on main, sums test time per file and
rewrites the durations file that ``tools/ci_shards.py`` balances by.

    uv run python -m tools.ci_durations refresh                # latest green main runs
    uv run python -m tools.ci_durations refresh --run 123 --run 456

Each Python test also adds ``PER_TEST_SECONDS["python"]``: a shard pays a
fixed cost per test (xdist hand-off, coverage tracing) that junit does not
time, so a module of many quick tests costs more wall time than its sum.

Files under ``tests/e2e`` take their time from the ``e2e`` suite only: the
Python shards collect and skip them. Files with no new number keep their old
one; files that no longer exist are dropped. Needs ``gh`` signed in.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path

from tools.ci_shards import DURATIONS_FILE, OPT_IN_DIRS, find_test_files, load_durations

#: The workflows whose shards upload junit reports.
WORKFLOWS = ("CI", "E2E")

#: Seconds added per test case, by suite, on top of its junit time. Fitted
#: on 2026-12-06 from six CI shards (4-core runners, ``-n auto``, coverage):
#: shard wall = 0.241 * summed junit seconds + 0.039 * test cases, so one
#: case costs about 0.16 junit-seconds that junit does not report. The e2e
#: journeys are long and few, so they need none.
PER_TEST_SECONDS: dict[str, float] = {"python": 0.16}


def module_file(classname: str, known: set[str]) -> str | None:
    """The test module a junit ``classname`` belongs to, or ``None``.

    ``tests.unit.test_a.TestK`` is ``tests/unit/test_a.py`` when that file
    is known: the longest dotted prefix that names a known file wins.
    """
    parts = classname.split(".")
    for end in range(len(parts), 0, -1):
        candidate = "/".join(parts[:end]) + ".py"
        if candidate in known:
            return candidate
    return None


def _suite(report: Path) -> str:
    """``python`` from ``junit-python-3.xml``."""
    stem = report.stem
    return stem.split("-")[1] if stem.count("-") >= 2 else stem


def _opt_in(name: str) -> bool:
    return any(name.startswith(folder + "/") for folder in OPT_IN_DIRS)


def file_seconds(
    reports: list[Path],
    known: set[str],
    overhead: dict[str, float] | None = None,
) -> dict[str, float]:
    """Seconds per test module summed over ``reports``.

    ``overhead`` adds seconds per test case, by suite (``python``, ``e2e``).
    Opt-in files (``tests/e2e``) count only from the ``e2e`` suite's reports.
    """
    per_case = overhead or {}
    totals: dict[str, float] = defaultdict(float)
    for report in reports:
        suite = _suite(report)
        from_e2e = suite == "e2e"
        extra = per_case.get(suite, 0.0)
        for case in ET.parse(report).getroot().iter("testcase"):
            name = module_file(case.get("classname", ""), known)
            if name is None or _opt_in(name) != from_e2e:
                continue
            totals[name] += float(case.get("time") or 0.0) + extra
    return dict(totals)


def merge(old: dict[str, float], new: dict[str, float], known: set[str]) -> dict[str, float]:
    """New numbers win, old ones stay for files without a new one, gone files drop."""
    merged = {k: v for k, v in old.items() if k in known}
    merged.update({k: v for k, v in new.items() if k in known})
    return merged


def write(path: Path, durations: dict[str, float]) -> None:
    data = {k: round(durations[k], 1) for k in sorted(durations)}
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def _gh(*args: str) -> str:
    return subprocess.run(["gh", *args], check=True, capture_output=True, text=True).stdout


def latest_main_runs() -> list[str]:
    """The newest successful push run on main of each workflow in WORKFLOWS."""
    ids: list[str] = []
    for workflow in WORKFLOWS:
        out = _gh(
            "run",
            "list",
            "--workflow",
            workflow,
            "--branch",
            "main",
            "--event",
            "push",
            "--status",
            "success",
            "--limit",
            "1",
            "--json",
            "databaseId",
        )
        ids += [str(run["databaseId"]) for run in json.loads(out)]
    return ids


def download_reports(run_ids: list[str], dest: Path) -> list[Path]:
    """Download every ``junit-*`` artifact of ``run_ids`` into ``dest``."""
    for run_id in run_ids:
        target = dest / run_id
        target.mkdir(parents=True, exist_ok=True)
        try:
            _gh("run", "download", run_id, "--pattern", "junit-*", "--dir", str(target))
        except subprocess.CalledProcessError as exc:
            print(f"run {run_id}: no junit artifacts ({exc.stderr.strip()})", file=sys.stderr)
    return sorted(dest.rglob("junit-*.xml"))


def refresh(root: Path, run_ids: list[str]) -> int:
    known = set(find_test_files(root / "tests", root))
    with tempfile.TemporaryDirectory() as tmp:
        reports = download_reports(run_ids, Path(tmp))
        if not reports:
            print(f"no junit reports in runs {', '.join(run_ids) or '(none)'}", file=sys.stderr)
            return 1
        new = file_seconds(reports, known, overhead=PER_TEST_SECONDS)
    merged = merge(load_durations(root), new, known)
    write(root / DURATIONS_FILE, merged)
    print(
        f"{len(new)} files measured from {len(reports)} reports, {len(merged)} in {DURATIONS_FILE.as_posix()}"
    )
    return 0


def main(argv: list[str] | None = None, root: Path | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m tools.ci_durations")
    sub = parser.add_subparsers(dest="command", required=True)
    cmd = sub.add_parser("refresh", help="rewrite tools/test_durations.json from CI junit reports")
    cmd.add_argument(
        "--run",
        action="append",
        default=[],
        help="a workflow run id (repeat); default: latest green main",
    )
    try:
        args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    except SystemExit as exc:
        return int(exc.code or 0)
    run_ids = args.run or latest_main_runs()
    return refresh(root if root is not None else Path("."), run_ids)


if __name__ == "__main__":
    raise SystemExit(main())
