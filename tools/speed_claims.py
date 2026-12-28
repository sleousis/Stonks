"""No speed claim without a fresh result (REQ-LEAD-SPEED-3).

    uv run python -m tools.speed_claims

Reads every text file git tracks under ``docs/``, ``web/src/`` and the
top-level Markdown, and fails on a line that says Stonks is faster than a
named engine (or that one is slower than Stonks) unless the same line links
a result of ``tools.engine_bench`` under ``docs/benchmarks/results/`` that
exists, is a full run and is less than 180 days old. A line that denies a
claim ("we will not claim", "never faster") is not a claim. The unit test
``tests/unit/test_speed_claims.py`` runs it in CI.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MAX_AGE_DAYS = 180

_ENGINES = (
    r"NautilusTrader|Nautilus|LEAN|QuantConnect|Freqtrade|Backtrader|vectorbt|Zipline"
    r"|Composer|Portfolio123"
)
_CLAIM = re.compile(
    rf"\bfaster than\b[^.\n]{{0,80}}\b(?:{_ENGINES})\b"
    rf"|\b(?:{_ENGINES})\b[^.\n]{{0,60}}\bslower than\b",
    re.IGNORECASE,
)
_DENIAL = re.compile(r"\b(?:not|never|no|nor|without|won't|cannot)\b", re.IGNORECASE)
_RESULT = re.compile(r"(?:docs/benchmarks/)?results/engines-(\d{4}-\d{2}-\d{2})\.json")
_SUFFIXES = (".md", ".html", ".json", ".ts")


@dataclass(frozen=True)
class Finding:
    path: str
    line: int
    text: str
    why: str

    def __str__(self) -> str:
        return f"{self.path}:{self.line}: {self.why}: {self.text.strip()[:120]}"


def _result_ok(day: str, today: date, root: Path) -> str | None:
    """Why the linked result does not back a claim, or ``None``."""
    path = root / "docs" / "benchmarks" / "results" / f"engines-{day}.json"
    if not path.exists():
        return f"the linked result {path.name} does not exist"
    if (today - date.fromisoformat(day)).days >= MAX_AGE_DAYS:
        return f"the linked result {path.name} is {MAX_AGE_DAYS} days old or more"
    try:
        full = json.loads(path.read_text(encoding="utf-8")).get("full")
    except (OSError, ValueError):
        return f"the linked result {path.name} cannot be read"
    if full is not True:
        return f"the linked result {path.name} is not a full run"
    return None


def check_text(path: str, text: str, today: date, root: Path = ROOT) -> list[Finding]:
    out: list[Finding] = []
    for number, line in enumerate(text.splitlines(), start=1):
        claim = _CLAIM.search(line)
        if claim is None or _DENIAL.search(line[: claim.start()] + claim.group(0)):
            continue
        links = _RESULT.findall(line)
        if not links:
            out.append(Finding(path, number, line, "a speed claim without a benchmark result"))
            continue
        reasons = [_result_ok(day, today, root) for day in links]
        if all(reasons):
            out.append(Finding(path, number, line, str(reasons[0])))
    return out


def tracked_files(root: Path = ROOT) -> list[Path]:
    out = subprocess.run(
        ["git", "ls-files", "docs", "web/src", "*.md"],
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return [root / p for p in out.splitlines() if p.endswith(_SUFFIXES)]


def check(paths: Iterable[Path], today: date, root: Path = ROOT) -> list[Finding]:
    findings: list[Finding] = []
    for path in paths:
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        findings += check_text(path.relative_to(root).as_posix(), text, today, root)
    return findings


def main(argv: Sequence[str] | None = None) -> int:
    del argv
    findings = check(tracked_files(), datetime.now(UTC).date())
    for finding in findings:
        print(finding)
    if findings:
        print(f"{len(findings)} speed claim(s) without a fresh full result", file=sys.stderr)
        return 1
    print("no unbacked speed claims")
    return 0


if __name__ == "__main__":
    sys.exit(main())
