"""The build check of the built-in ideas (REQ-LEAD-IDEA-2).

Fails when a stored result hides a failed test, did not run the whole
robustness preset, ran at zero costs, ran other settings than its idea, or
belongs to no idea. With ``--strict`` a missing result fails it too.

Run ``uv run python -m tools.ideas_check [--strict]``.
"""

from __future__ import annotations

import argparse
import sys

from stonks.ideas import builtin_ideas, check_ideas, load_results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--strict", action="store_true", help="a missing result is an error")
    args = parser.parse_args(argv)
    ideas = builtin_ideas()
    report = check_ideas(ideas, load_results(), strict=args.strict)
    for issue in report.warnings:
        print(f"warning [{issue.code}] {issue.message}")
    for issue in report.errors:
        print(f"error [{issue.code}] {issue.message}", file=sys.stderr)
    print(f"{len(ideas)} ideas, {len(report.errors)} errors, {len(report.warnings)} warnings")
    return 1 if report.errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
