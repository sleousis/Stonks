"""The four DORA numbers per month, from the deploy history (REQ-OPS-CI-13).

Reads ``history.jsonl`` in the deploy home (the file the deployer writes,
readable while the app is down) and prints one row per month: releases,
lead time from merge to running, the share of releases that failed
(rolled back, failed down or hot-fixed) and the time to restore. The rules
are in :func:`stonks.app.deploys.dora_by_month`, the same module the
console's Deploys view uses for its 30-day figures.

    uv run python -m tools.dora_report                 # the default deploy home
    uv run python -m tools.dora_report --home DIR --months 6
    uv run python -m tools.dora_report --json

Read only: it never writes to the deploy home.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from stonks.app.deploys import DeployHome, DoraMonth, dora_by_month
from stonks.autodeploy.settings import default_home

HEADER = (
    "| Month | Releases | Lead time (median) | Failed | Change failure rate "
    "| Time to restore (median) |"
)


def _duration(seconds: float | None) -> str:
    if seconds is None:
        return "-"
    if seconds < 3600:
        return f"{seconds / 60:.0f} min"
    if seconds < 3 * 86400:
        return f"{seconds / 3600:.1f} h"
    return f"{seconds / 86400:.1f} days"


def _share(rate: float | None) -> str:
    return "-" if rate is None else f"{rate * 100:.0f}%"


def table(months: Sequence[DoraMonth]) -> str:
    lines = [HEADER, "|---|---:|---:|---:|---:|---:|"]
    for m in months:
        lines.append(
            f"| {m.month} | {m.releases} | {_duration(m.lead_time_median_s)} "
            f"| {m.failed_releases} | {_share(m.change_failure_rate)} "
            f"| {_duration(m.time_to_restore_median_s)} |"
        )
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m tools.dora_report", description="DORA numbers per month."
    )
    parser.add_argument("--home", type=Path, default=None, help="deploy home (default: the PC's)")
    parser.add_argument("--months", type=int, default=12, help="newest months to show (12)")
    parser.add_argument("--json", action="store_true", help="print JSON instead of a table")
    args = parser.parse_args(argv)
    home = args.home or default_home()
    # A skipped torn line logs a warning: keep it off stdout, so --json
    # prints JSON only.
    with contextlib.redirect_stdout(sys.stderr):
        records = DeployHome(home).records()
    months = dora_by_month(records, months=args.months)
    if args.json:
        print(json.dumps([m.model_dump(mode="json") for m in months], indent=2))
        return 0
    if not months:
        print(f"No deploys in {home / 'history.jsonl'} yet.")
        return 0
    print(table(months))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
