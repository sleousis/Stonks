"""Check the threat model (REQ-QUAL-THR-1, -2, -3, -5).

``docs/threat-model.md`` has one section per threat: what it could reach, the
controls with the test that proves each, and the risk that is left. This
check fails when a required threat has no section, when a control names a test
that is gone, or when a harm has neither a tested control nor a row under
Open gaps. Only the owner accepts a gap, with a reason and a review date. CI
runs it (lint).

It also fails when the page's ``Last review`` is more than a year old, and,
with ``--changed BASE``, when the change since ``BASE`` adds an open route,
an outside data source, a secret or a way to place an order without changing
the page too (REQ-QUAL-THR-5). CI runs that on each pull request.

    uv run python -m tools.threat_check            # is the page whole?
    uv run python -m tools.threat_check --write    # refresh the coverage table
    uv run python -m tools.threat_check --strict   # also fail while a harm has only an open gap
    uv run python -m tools.threat_check --changed origin/main   # does this change need the page?
"""

from __future__ import annotations

import argparse
import re
import subprocess
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PAGE = REPO / "docs" / "threat-model.md"
START = "<!-- threat-coverage:start -->"
END = "<!-- threat-coverage:end -->"

#: What a threat can reach: place a real-money order, loosen a limit, reveal
#: a secret, read or change personal data.
HARMS = ("order", "limit", "secret", "data")

#: REQ-QUAL-THR-2 names these twelve.
REQUIRED = (
    "Stolen unlocked phone",
    "Stolen PC",
    "Malware on the PC",
    "Leaked API token",
    "Taken-over family account",
    "Hostile registered person",
    "Another device on the tailnet",
    "Stolen backup",
    "Hostile dependency",
    "Taken-over GitHub account",
    "False vendor data",
    "Hostile text reaching the assistant",
)

_HEADING = re.compile(r"^### (T\d+)\. (.+?)\s*$", re.M)
_REACH = re.compile(r"^\*\*Could reach:\*\*[ \t]*(.*)$", re.M)
_RISK = re.compile(r"^\*\*Risk left:\*\*[ \t]*(\S.*)$", re.M)
_TEST = re.compile(r"`([^`\s]+\.py)::(test_\w+)`")
_GAP_ID = re.compile(r"G\d+")
_ACCEPTED = re.compile(
    r"accepted by the owner on (\d{4}-\d{2}-\d{2}), review by (\d{4}-\d{2}-\d{2}): \S.*"
)


@dataclass(frozen=True)
class Control:
    name: str
    stops: tuple[str, ...]
    tests: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class Threat:
    id: str
    title: str
    reach: tuple[str, ...]
    controls: tuple[Control, ...]
    risk: str | None


@dataclass(frozen=True)
class Gap:
    id: str
    threats: tuple[str, ...]
    harms: tuple[str, ...]
    state: str

    def accepted_until(self) -> date | None:
        """The review date of a well-formed acceptance by the owner."""
        match = _ACCEPTED.fullmatch(self.state)
        if match is None:
            return None
        try:
            given, review = (date.fromisoformat(d) for d in match.groups())
        except ValueError:
            return None
        return review if review > given else None


@dataclass(frozen=True)
class Model:
    threats: tuple[Threat, ...]
    gaps: tuple[Gap, ...]


def _words(cell: str) -> tuple[str, ...]:
    return tuple(w.strip() for w in cell.split(",") if w.strip())


def _rows(text: str, columns: int) -> Iterable[list[str]]:
    """The body rows of the tables in ``text`` with this many columns."""
    for line in text.splitlines():
        if not line.startswith("|") or set(line) <= set("|-: "):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) == columns:
            yield cells


def model(text: str) -> Model:
    threats: list[Threat] = []
    for match in _HEADING.finditer(text):
        # A section ends at the next heading of its level or above.
        after = re.search(r"^#{1,3} ", text[match.end() :], re.M)
        body = text[match.end() : match.end() + after.start()] if after else text[match.end() :]
        reach, risk = _REACH.search(body), _RISK.search(body)
        controls = tuple(
            Control(name, _words(stops), tuple((m[1], m[2]) for m in _TEST.finditer(tests)))
            for name, stops, tests in _rows(body, 3)
            if name != "Control"
        )
        threats.append(
            Threat(
                match[1],
                match[2],
                _words(reach[1]) if reach else (),
                controls,
                risk[1] if risk else None,
            )
        )
    gaps = tuple(
        Gap(cells[0], _words(cells[1]), _words(cells[2]), cells[5])
        for cells in _rows(text, 6)
        if _GAP_ID.fullmatch(cells[0])
    )
    return Model(tuple(threats), gaps)


def _tested(threat: Threat, harm: str) -> bool:
    return any(harm in c.stops and c.tests for c in threat.controls)


def _gaps(m: Model, threat: Threat, harm: str) -> list[Gap]:
    return [g for g in m.gaps if threat.id in g.threats and harm in g.harms]


def _accepted(gap: Gap, today: date) -> bool:
    until = gap.accepted_until()
    return until is not None and until >= today


def uncovered(m: Model, today: date) -> list[tuple[str, str]]:
    """Harms with no tested control and no gap the owner accepted."""
    return [
        (t.id, harm)
        for t in m.threats
        for harm in t.reach
        if not _tested(t, harm) and not any(_accepted(g, today) for g in _gaps(m, t, harm))
    ]


def coverage(m: Model) -> str:
    """The table at the top of the page: ``tested``, ``gap``, both, or ``-``."""

    def cell(threat: Threat, harm: str) -> str:
        if harm not in threat.reach:
            return "-"
        words = ["tested"] if _tested(threat, harm) else []
        words += ["gap"] if _gaps(m, threat, harm) else []
        return ", ".join(words) or "nothing"

    lines = ["| Threat | " + " | ".join(h.capitalize() for h in HARMS) + " |"]
    lines.append("|---|" + "---|" * len(HARMS))
    for t in m.threats:
        lines.append(f"| {t.id}. {t.title} | " + " | ".join(cell(t, h) for h in HARMS) + " |")
    return "\n".join(lines)


def with_coverage(text: str) -> str:
    """``text`` with a fresh coverage table between its markers."""
    start, end = text.find(START), text.find(END)
    if start < 0 or end < start:
        return text
    return f"{text[: start + len(START)]}\n{coverage(model(text))}\n{text[end:]}"


def _threat_problems(m: Model, threat: Threat, root: Path) -> Iterable[str]:
    unknown = [h for h in threat.reach if h not in HARMS]
    if not threat.reach or unknown:
        yield f"{threat.id}: could reach {', '.join(unknown) or 'nothing'}, use {', '.join(HARMS)}"
    if threat.risk is None:
        yield f"{threat.id}: does not say which risk is left"
    for control in threat.controls:
        extra = [h for h in control.stops if h not in threat.reach]
        if not control.stops or extra:
            yield (
                f"{threat.id}: {control.name!r} stops {', '.join(extra) or 'nothing'}, "
                "which the threat cannot reach"
            )
        if not control.tests:
            yield f"{threat.id}: {control.name!r} names no test (`path.py::test_name`)"
        for path, name in control.tests:
            file = root / path
            if not file.is_file():
                yield f"{threat.id}: no such file: {path}"
            elif not re.search(rf"^(?:async )?def {name}\(", file.read_text("utf-8"), re.M):
                yield f"{threat.id}: {path} has no test {name}"
    for harm in threat.reach:
        if harm in HARMS and not _tested(threat, harm) and not _gaps(m, threat, harm):
            yield f"{threat.id}: nothing covers {harm}, add a tested control or list the gap"


def _twice(ids: Iterable[str]) -> Iterable[str]:
    seen: set[str] = set()
    for item in ids:
        if item in seen:
            yield f"{item}: listed twice"
        seen.add(item)


def check(text: str, root: Path) -> list[str]:
    """What is wrong with the threat model, one sentence each."""
    m = model(text)
    titles = {t.title for t in m.threats}
    problems = [f"{title!r} has no section" for title in REQUIRED if title not in titles]
    problems += _twice(t.id for t in m.threats)
    for threat in m.threats:
        problems += _threat_problems(m, threat, root)
    ids = {t.id for t in m.threats}
    problems += _twice(g.id for g in m.gaps)
    for gap in m.gaps:
        bad = [t for t in gap.threats if t not in ids] + [h for h in gap.harms if h not in HARMS]
        if bad or not gap.threats or not gap.harms:
            problems.append(f"{gap.id}: names {', '.join(bad) or 'no threat or harm'}")
        if gap.state != "open" and gap.accepted_until() is None:
            problems.append(
                f"{gap.id}: the state is 'open' or 'accepted by the owner on DATE, "
                "review by DATE: reason'"
            )
    if START not in text or with_coverage(text) != text:
        problems.append("the coverage table is stale, run python -m tools.threat_check --write")
    return problems


# ---- keeping it current (REQ-QUAL-THR-5) ---------------------------------------------

#: The whole page is read again at least this often.
REVIEW_EVERY = timedelta(days=365)
_LAST_REVIEW = re.compile(r"^Last review: (\d{4}-\d{2}-\d{2})\.?\s*$", re.M)
PAGE_PATH = "docs/threat-model.md"

#: One change in a diff: git's status letter, the path, and the added lines.
Change = tuple[str, str, tuple[str, ...]]

#: A new file here is an outside data source, or a way to place an order.
_NEW_SOURCE_DIRS = ("src/stonks/ingest/sources/", "src/stonks/streaming/sources/")
_NEW_ORDER_DIRS = ("src/stonks/execution/brokers/", "src/stonks/connections/providers/")
#: An added line with one of these in the API declares an open route, or a
#: route that places or approves orders.
_OPEN_ROUTE = re.compile(r"Permission\.PUBLIC\b")
_ORDER_ROUTE = re.compile(
    r"Permission\.(ORDER_LIVE|ORDER_APPROVE|PORTFOLIO_TRADE|AUTO_ENABLE|CONNECTION_MANAGE)\b"
)
#: Templates of the environment, where a new secret first shows.
_ENV_FILES = re.compile(r"(^|/)(\.env\.example|[\w.-]*env[\w.-]*\.example)$")
_ENV_VAR = re.compile(r"^#?\s*[A-Z][A-Z0-9_]*(KEY|TOKEN|SECRET|PASSWORD|PASS)[A-Z0-9_]*=")


def review_problems(text: str, today: date) -> list[str]:
    """The page names its last review, and it is less than a year old."""
    match = _LAST_REVIEW.search(text)
    if match is None:
        return ["the page has no 'Last review: YYYY-MM-DD.' line"]
    last = date.fromisoformat(match[1])
    if today - last > REVIEW_EVERY:
        return [
            f"the last review is from {last}, more than a year ago: read the whole page "
            "again and set 'Last review'"
        ]
    return []


def _reasons(change: Change) -> list[str]:
    status, path, added = change
    if status == "D":
        return []
    reasons = []
    is_new = status == "A"
    if path.startswith("src/stonks/api/") and any(_OPEN_ROUTE.search(a) for a in added):
        reasons.append("an open route")
    if is_new and path.startswith(_NEW_SOURCE_DIRS) and not path.endswith("__init__.py"):
        reasons.append("an outside data source")
    if _ENV_FILES.search(path) and any(_ENV_VAR.match(a.strip()) for a in added):
        reasons.append("a secret")
    new_order_path = is_new and path.startswith(_NEW_ORDER_DIRS)
    order_route = path.startswith("src/stonks/api/") and any(_ORDER_ROUTE.search(a) for a in added)
    if (new_order_path and not path.endswith("__init__.py")) or order_route:
        reasons.append("a way to place an order")
    return reasons


def changed_problems(diff: Iterable[Change]) -> list[str]:
    """What in ``diff`` asks for the threat model to change with it, when the
    page itself is not in ``diff``."""
    diff = list(diff)
    if any(path == PAGE_PATH for _, path, _ in diff):
        return []
    return [
        f"{path} adds {' and '.join(reasons)}: update {PAGE_PATH} in the same change"
        for change in diff
        for path in [change[1]]
        if (reasons := _reasons(change))
    ]


def _git(root: Path, *args: str) -> str:
    out = subprocess.run(
        ["git", *args], cwd=root, capture_output=True, text=True, encoding="utf-8", check=True
    )
    return out.stdout


def changes(base: str, *, root: Path = REPO) -> list[Change]:
    """Each file changed on ``HEAD`` since it left ``base``, with its added
    lines. What ``base`` gained since then is not part of the change."""
    span = f"{base}...HEAD"
    statuses: dict[str, str] = {}
    for line in _git(root, "diff", "--no-renames", "--name-status", span).splitlines():
        status, _, path = line.partition("\t")
        if path:
            statuses[path] = status[:1]
    added: dict[str, list[str]] = {path: [] for path in statuses}
    current = None
    for line in _git(root, "diff", "--no-renames", "-U0", span).splitlines():
        if line.startswith("+++ "):
            current = line[6:] if line.startswith("+++ b/") else None
        elif current is not None and line.startswith("+"):
            added.setdefault(current, []).append(line[1:])
    return [(status, path, tuple(added.get(path, ()))) for path, status in statuses.items()]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0] if __doc__ else None)
    parser.add_argument("--write", action="store_true", help="refresh the coverage table")
    parser.add_argument(
        "--strict", action="store_true", help="also fail while a harm has only an open gap"
    )
    parser.add_argument(
        "--changed",
        metavar="BASE",
        help="also fail when the change since BASE needs the page and does not change it",
    )
    args = parser.parse_args(argv)
    if not PAGE.is_file():
        print(f"{PAGE.name} is missing")
        return 1
    text = PAGE.read_text(encoding="utf-8")
    if args.write:
        text = with_coverage(text)
        PAGE.write_text(text, encoding="utf-8", newline="\n")
    today = datetime.now(UTC).date()
    problems = check(text, REPO) + review_problems(text, today)
    if args.changed:
        problems += changed_problems(changes(args.changed))
    for problem in problems:
        print(problem)
    m = model(text)
    bare = uncovered(m, today)
    for threat, harm in bare:
        print(f"open: {threat} could reach {harm} and no tested control stops it")
    waiting = sum(not _accepted(g, today) for g in m.gaps)
    print(f"threat check: {len(m.threats)} threats, {waiting} open gaps, {len(problems)} problems")
    return 1 if problems or (args.strict and bare) else 0


if __name__ == "__main__":
    raise SystemExit(main())
