"""Keep new code on the Clock seam (REQ-QUAL-I18N-5).

Ruff already refuses a naive or local now (the ``DTZ`` rules). This gate
covers the rest of the row: code under ``src/`` asks the ``Clock`` seam for
the time (``SYSTEM_CLOCK.now()``, ``iso_now()``, ``today()`` in
``stonks.core.clock``) instead of reading ``datetime.now(UTC)`` itself.

The direct reads that existed when the gate was added are counted per file
in ``tools/clock-baseline.json``. A run fails when a file has more of them
than the baseline allows, so the count only shrinks. Moving older reads to
the seam happens file by file, outside busy pull requests.

    uv run python -m tools.clock_gate            # compare with the baseline
    uv run python -m tools.clock_gate --update   # accept the current counts

Run ``--update`` after moving reads to the seam so the baseline shrinks.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASELINE = ROOT / "tools" / "clock-baseline.json"
_READ = re.compile(r"\bdatetime\.now\(")
# The seam itself is the one place that reads the system clock.
_SEAM = "src/stonks/core/clock.py"


def direct_reads(root: Path = ROOT) -> dict[str, int]:
    """Direct ``datetime.now(...)`` reads per repo-relative file under ``src/``."""
    counts: dict[str, int] = {}
    for path in sorted((root / "src").rglob("*.py")):
        rel = path.relative_to(root).as_posix()
        if rel == _SEAM:
            continue
        found = 0
        for line in path.read_text(encoding="utf-8").splitlines():
            code = line.split("#", 1)[0]
            found += len(_READ.findall(code))
        if found:
            counts[rel] = found
    return counts


def compare(current: dict[str, int], baseline: dict[str, int]) -> list[str]:
    """One plain sentence per file that reads the clock more than allowed."""
    problems = []
    for rel, n in sorted(current.items()):
        allowed = baseline.get(rel, 0)
        if n > allowed:
            problems.append(
                f"{rel} reads datetime.now() {n} times, the baseline allows {allowed}. "
                "Ask the Clock seam instead: SYSTEM_CLOCK.now(), iso_now() or today() "
                "from stonks.core.clock."
            )
    return problems


def main(argv: list[str] | None = None, *, root: Path = ROOT, baseline: Path = BASELINE) -> int:
    parser = argparse.ArgumentParser(prog="python -m tools.clock_gate", description=__doc__)
    parser.add_argument("--update", action="store_true", help="accept the current counts")
    args = parser.parse_args(argv)
    current = direct_reads(root)
    if args.update:
        baseline.write_text(json.dumps(current, indent=2) + "\n", encoding="utf-8")
        print(f"clock baseline: {sum(current.values())} reads in {len(current)} files")
        return 0
    allowed = json.loads(baseline.read_text(encoding="utf-8")) if baseline.exists() else {}
    problems = compare(current, allowed)
    for problem in problems:
        print(problem)
    if not problems:
        print(f"clock gate: {sum(current.values())} direct reads, none new")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
