"""The default suite's time budget on the CI shards (REQ-QUAL-PERF-10).

A full run of the Python suite takes ``CI_SHARDS`` parallel shards
(``.github/workflows/ci.yml``), so the suite takes as long as its slowest
shard. Each shard of a full run times its pytest step and calls this tool,
which fails the shard when it took ``BUDGET_SECONDS`` (15 min) or more and
adds a line to the job summary either way::

    python3 -m tools.suite_time_budget --started "$started" --label "shard 2 of 4"

``--warn-only`` prints a warning instead of failing. CI uses it while the
suite is over the budget (18 to 24 min a shard on 4 shards on 2026-12-15),
so the gate reports without blocking every merge. Drop the flag once the
shards fit.

``projected_shard_seconds`` gives the same numbers before CI runs: the
measured seconds in ``tools/test_durations.json``, split the way
``tools/ci_shards.py`` splits them, times the wall factor below. The
factor was fitted on 2026-12-06 and now reads low (it projects about 9 min
a shard where CI measured 18 to 24), so trust the measured shard times.

Standard library only, so CI can run it with ``python3``.
"""

from __future__ import annotations

import argparse
import time
from pathlib import Path

from tools.ci_shards import find_test_files, load_durations, shard, weights

#: The budget per shard of a full run, in seconds.
BUDGET_SECONDS = 15 * 60

#: Wall seconds of a 4-core shard (``-n auto``, coverage) per stored second
#: in ``tools/test_durations.json``. The stored seconds are junit time plus
#: the per-test cost ``tools/ci_durations.py`` adds; fitted on 2026-12-06
#: from six CI shards (shard wall = 0.241 times the summed junit seconds
#: plus 0.039 s a test case).
WALL_PER_STORED_SECOND = 0.241


def _minutes(seconds: float) -> str:
    whole = round(seconds)
    return f"{whole // 60} min {whole % 60} s"


def verdict(
    seconds: float, budget_seconds: float = BUDGET_SECONDS, label: str = "the suite"
) -> tuple[bool, str]:
    """Whether ``seconds`` is under the budget, and a sentence that says so."""
    limit = f"{round(budget_seconds) // 60} min"
    if seconds < budget_seconds:
        return True, f"{label} took {_minutes(seconds)}, under the {limit} budget."
    over = _minutes(seconds - budget_seconds)
    return False, f"{label} took {_minutes(seconds)}, {over} over the {limit} budget."


def projected_shard_seconds(
    root: Path, shards: int, durations: dict[str, float] | None = None
) -> list[float]:
    """Expected wall seconds of each shard of a full run, from the stored
    durations (``tools/test_durations.json`` under ``root`` by default)."""
    if durations is None:
        durations = load_durations(root)
    tests = root / "tests"
    cost = weights(find_test_files(tests, root), root, durations, tests=tests)
    return [
        sum(cost[name] for name in shard(tests, root, index, shards, durations=durations))
        * WALL_PER_STORED_SECOND
        for index in range(1, shards + 1)
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--started", type=float, required=True, help="start, in epoch seconds")
    parser.add_argument("--now", type=float, help="end, in epoch seconds (default: now)")
    parser.add_argument("--label", default="the suite")
    parser.add_argument("--budget-minutes", type=float, default=BUDGET_SECONDS / 60)
    parser.add_argument("--summary", type=Path, help="a Markdown file to append the line to")
    parser.add_argument(
        "--warn-only", action="store_true", help="warn past the budget instead of failing"
    )
    args = parser.parse_args(argv)
    end = time.time() if args.now is None else args.now
    ok, message = verdict(end - args.started, args.budget_minutes * 60, args.label)
    level = "warning" if args.warn_only else "error"
    print(message if ok else f"::{level}::{message} (REQ-QUAL-PERF-10)")
    if args.summary is not None:
        with args.summary.open("a", encoding="utf-8") as out:
            out.write(f"- Test time: {message}\n")
    return 0 if ok or args.warn_only else 1


if __name__ == "__main__":
    raise SystemExit(main())
