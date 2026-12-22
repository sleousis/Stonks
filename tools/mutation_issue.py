"""The issue a surviving mutant in a money path opens (REQ-QUAL-TEST-6).

The weekly mutation run (``.github/workflows/mutation.yml``) writes
``mutation-summary.json``. This tool reads it and writes the body of an issue
when a mutant survived in P&L, sizing, halts or order building, and nothing
when none did. The workflow then opens the issue, or comments on the open
one with the same title, so a week of survivors is never lost in a log::

    python3 -m tools.mutation_issue mutation-summary.json --out issue.md

Standard library only, so CI can run it with ``python3``.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from tools.mutation import TARGETS

#: The money paths whose survivors open an issue. The other targets (fills,
#: risk, the ledger) are held by the surviving-rate gate alone.
ISSUE_AREAS: tuple[str, ...] = ("P&L", "sizing", "halts", "order building")

#: The issue's title. The workflow looks for an open issue with it first.
TITLE = "Surviving mutants in the money paths"

#: Survivors listed per target. GitHub refuses a body past 65,536 characters.
MAX_LISTED = 75

_AREA_BY_TARGET = {t.name: t.area for t in TARGETS}


def issue_body(summary: dict[str, Any]) -> str | None:
    """The issue text for the survivors in ``ISSUE_AREAS``, or ``None``."""
    lines: list[str] = []
    for result in summary.get("targets", []):
        area = result.get("area") or _AREA_BY_TARGET.get(str(result.get("target")), "")
        survivors = result.get("survivors") or []
        if area not in ISSUE_AREAS or not survivors:
            continue
        lines.append(f"### {area}: `{result.get('target')}` ({len(survivors)} survived)")
        lines.append("")
        not_run = int(result.get("not_run") or 0)
        if not_run:
            tested = int(result.get("mutants") or 0)
            lines.append(f"{tested} of {tested + not_run} mutants tested this week.")
            lines.append("")
        found = sorted(survivors, key=lambda s: (str(s.get("file")), int(s.get("line") or 0)))
        for s in found[:MAX_LISTED]:
            lines.append(f"- `{s.get('file')}:{s.get('line')}` {s.get('operator')}")
        if len(found) > MAX_LISTED:
            more = len(found) - MAX_LISTED
            lines.append(f"- and {more} more in the run's mutation-summary file")
        lines.append("")
    if not lines:
        return None
    head = [
        "The weekly mutation run found mutants that the tests did not kill in a money path "
        "(REQ-QUAL-TEST-6, P48). Each line is a change to the code that every test still "
        "passed. Add a test that fails on it, or note why the mutant is equivalent.",
        "",
        "Rerun one target: `uv run --with cosmic-ray python -m tools.mutation --only NAME`.",
        "",
    ]
    return "\n".join(head + lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("summary", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    if not args.summary.is_file():
        print(f"no {args.summary}: the mutation run wrote no summary, no issue")
        return 0
    body = issue_body(json.loads(args.summary.read_text(encoding="utf-8")))
    if body is None:
        print("no surviving mutant in P&L, sizing, halts or order building")
        return 0
    args.out.write_text(body, encoding="utf-8")
    print(body)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
