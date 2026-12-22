"""Check the platform requirements in docs/requirements and print their counts.

Every area file holds Markdown tables whose first column is ``ID``. The check
reads every such row and fails when:

- an ID is malformed (``REQ-<AREA>-<SUB>-<n>`` or ``CHAT-<SUB>-<n>``), belongs
  to another area than its file, or appears twice;
- a priority is not must, should, could (``goal`` marks a retired row);
- a status does not start with existing, partial or new;
- an ``existing`` row cites no path that exists in the repo;
- the index table in README.md is stale.

Run ``uv run python -m tools.requirements_check`` to check and print counts,
and add ``--write-index`` to refresh the README index after changing rows.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

PRIORITIES = ("must", "should", "could")
RETIRED = "goal"
STATUSES = ("existing", "partial", "new")
NO_STATUS = "n/a"

INDEX_START = "<!-- requirements-index:start -->"
INDEX_END = "<!-- requirements-index:end -->"

# File stem -> area key used in its IDs. Unknown stems use their upper case name.
AREAS = {
    "data": "DATA",
    "univ": "UNIV",
    "lab": "LAB",
    "strat": "STRAT",
    "flow": "FLOW",
    "port": "PORT",
    "exec": "EXEC",
    "acct": "ACCT",
    "notif": "NOTIF",
    "books": "BOOKS",
    "adv": "ADV",
    "ux": "UX",
    "ops": "OPS",
    "api": "API",
    "quality": "QUAL",
    "lead": "LEAD",
    "assistant-chat": "CHAT",
}
SKIP_FILES = {"README.md", "open-questions.md", "decisions.md"}

ID_RE = re.compile(r"^(?:REQ-(?P<area>[A-Z]+)-[A-Z0-9]+|(?P<chat>CHAT)-[A-Z0-9]+)-[1-9]\d*$")
FIRST_WORD = re.compile(r"^\s*([a-z/]+)", re.IGNORECASE)
CODE = re.compile(r"`([^`]+)`")
LEGEND = re.compile(r"`([\w-]+/?)`\s*(?:=|is|means)\s*`([^`]+)`")
BARE_PATH = re.compile(
    r"(?<![\w/.`-])((?:[\w.-]+/)+[\w.-]+\.(?:py|ts|html|md|toml|ya?ml|sql|json|s?css|mjs|js|sh|tf)|[A-Z][A-Z_-]+\.md)(?![\w`])"
)
FILE_EXT = re.compile(r"\.(py|ts|html|md|toml|ya?ml|sql|json|s?css|mjs|js|sh|tf|ps1|txt|cfg|ini)$")
SKIP_DIRS = {".git", "node_modules", ".venv", "dist", ".angular", "__pycache__", ".claude"}
SKIP_ROOT_DIRS = {"data"}


@dataclass(frozen=True)
class Row:
    file: str
    line: int
    req_id: str
    priority: str
    status: str | None
    text: str
    columns: int
    expected_columns: int


@dataclass
class Counts:
    total: int = 0
    priority: dict[str, int] = field(default_factory=lambda: dict.fromkeys(PRIORITIES, 0))
    status: dict[str, int] = field(default_factory=lambda: dict.fromkeys((*STATUSES, NO_STATUS), 0))

    def add(self, row: Row) -> None:
        if row.priority not in PRIORITIES:
            return
        self.total += 1
        self.priority[row.priority] += 1
        status = row.status if row.status in STATUSES else NO_STATUS
        self.status[status] += 1


@dataclass
class Report:
    counts: dict[str, Counts] = field(default_factory=dict)
    titles: dict[str, str] = field(default_factory=dict)
    total: Counts = field(default_factory=Counts)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def split_row(line: str) -> list[str]:
    """Cells of one Markdown table row; ``\\|`` stays inside its cell."""
    body = line.strip()
    body = body.removeprefix("|")
    if body.endswith("|") and not body.endswith("\\|"):
        body = body[:-1]
    return [cell.strip() for cell in re.split(r"(?<!\\)\|", body)]


def _first_word(cell: str | None) -> str | None:
    if cell is None:
        return None
    match = FIRST_WORD.match(cell)
    return match.group(1).lower() if match else cell.strip().lower()


def parse_file(path: Path) -> list[Row]:
    rows: list[Row] = []
    header: list[str] | None = None
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.lstrip().startswith("|"):
            header = None
            continue
        cells = split_row(line)
        if cells and cells[0] == "ID":
            header = [c.lower() for c in cells]
            continue
        if header is None or set(cells[0]) <= set("-: "):
            continue
        named = dict(zip(header, cells, strict=False))
        priority = named.get("priority", named.get("pri"))
        status_cell = named.get("status") if "status" in header else None
        rows.append(
            Row(
                file=path.name,
                line=number,
                req_id=cells[0],
                priority=_first_word(priority) or "",
                status=_first_word(status_cell) if "status" in header else None,
                text=line,
                columns=len(cells),
                expected_columns=len(header),
            )
        )
    return rows


class PathIndex:
    """Resolves cited paths against the repo.

    A cited path may be relative to the repo root or shortened to its tail
    (``shared/ui/states.ts`` for ``web/src/app/shared/ui/states.ts``); a bare
    file name matches a file of that name anywhere.
    """

    def __init__(self, root: Path) -> None:
        self.root = root
        self._tails: set[str] | None = None

    def tails(self) -> set[str]:
        if self._tails is None:
            tails: set[str] = set()
            for here, dirs, files in os.walk(self.root):
                skip = SKIP_DIRS | (SKIP_ROOT_DIRS if Path(here) == self.root else set())
                dirs[:] = [d for d in dirs if d not in skip]
                rel = Path(here).relative_to(self.root).parts
                for name in [*files, *dirs]:
                    parts = (*rel, name)
                    tails.update("/".join(parts[i:]) for i in range(len(parts)))
            self._tails = tails
        return self._tails

    def exists(self, cited: str) -> bool:
        cited = cited.strip().removeprefix("./").rstrip("/")
        if not cited:
            return False
        candidates = [cited]
        if "/" in cited and not FILE_EXT.search(cited) and "." in cited.rsplit("/", 1)[1]:
            candidates.append(cited.rsplit(".", 1)[0] + ".py")  # module.attribute
        if cited.startswith("src/") and not cited.startswith("src/stonks/"):
            candidates.append(f"src/stonks/{cited[4:]}")
        for candidate in candidates:
            if "*" in candidate:
                if any(self.root.glob(candidate)):
                    return True
            elif (self.root / candidate).exists() or candidate in self.tails():
                return True
        return False


def cited_paths(text: str, legend: dict[str, str]) -> list[str]:
    """Paths a row cites: code spans, bare file paths and legend abbreviations.

    A legend maps a name (`` `svc` = `src/stonks/auth/service.py` ``) or a
    folder prefix (`` `tu/` is `tests/unit/` ``) to its full form.
    """
    names = {k: v for k, v in legend.items() if not k.endswith("/")}
    prefixes = {k: v for k, v in legend.items() if k.endswith("/")}

    def expand(head: str) -> str:
        for short, full in prefixes.items():
            if head.startswith(short):
                return full.rstrip("/") + "/" + head[len(short) :]
        return head

    paths: list[str] = []
    for span in CODE.findall(text):
        head = re.split(r"::|:|\s|\(|#", span.strip(), maxsplit=1)[0]
        if head.startswith("/") or "{" in head:
            continue  # a URL route or a brace pattern, not a repo path
        if head in names:
            paths.append(names[head])
        elif "/" in head or FILE_EXT.search(head):
            paths.append(expand(head))
    plain = CODE.sub(" ", text)
    paths.extend(expand(m) for m in BARE_PATH.findall(plain))
    for name, full in names.items():
        if re.search(rf"(?<![\w-]){re.escape(name)}(?![\w-])", plain):
            paths.append(full)
    return paths


def _area_of(path: Path) -> str:
    return AREAS.get(path.stem, path.stem.upper())


def _title_of(path: Path) -> str:
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("# "):
            title = line[2:].strip()
            title = re.sub(
                r":\s*(cross-cutting )?requirements(\s*\([A-Z]+\))?$",
                "",
                title,
                flags=re.IGNORECASE,
            )
            title = re.sub(r"\s*\([A-Z]+\)$", "", title)
            title = re.sub(r"^Stonks\s+", "", title)
            return title[:1].upper() + title[1:]
    return path.stem


def area_files(folder: Path) -> list[Path]:
    order = list(AREAS)
    files = [p for p in folder.glob("*.md") if p.name not in SKIP_FILES]
    return sorted(
        files, key=lambda p: (order.index(p.stem) if p.stem in order else len(order), p.name)
    )


def check(folder: Path, root: Path) -> Report:
    report = Report()
    index = PathIndex(root)
    seen: dict[str, str] = {}
    for path in area_files(folder):
        legend = dict(LEGEND.findall(path.read_text(encoding="utf-8")))
        area = _area_of(path)
        counts = Counts()
        report.titles[path.name] = _title_of(path)
        for row in parse_file(path):
            where = f"{row.file}:{row.line}"
            _check_row(row, where, area, seen, report)
            if row.status == "existing":
                paths = cited_paths(row.text, legend)
                found = [p for p in paths if index.exists(p)]
                if not found:
                    shown = ", ".join(paths) if paths else "none"
                    report.errors.append(
                        f"{where} {row.req_id} is existing but cites no path that exists (cited: {shown})"
                    )
                for missing in sorted(set(paths) - set(found)):
                    report.warnings.append(
                        f"{where} {row.req_id} cites a path that does not exist: {missing}"
                    )
            counts.add(row)
            report.total.add(row)
        report.counts[path.name] = counts
    _check_readme(folder, report)
    return report


def _check_row(row: Row, where: str, area: str, seen: dict[str, str], report: Report) -> None:
    if row.columns != row.expected_columns:
        report.errors.append(
            f"{where} {row.req_id} has {row.columns} columns, the header has {row.expected_columns}"
        )
    match = ID_RE.match(row.req_id)
    if not match:
        report.errors.append(f"{where} bad ID {row.req_id}")
    else:
        id_area = match.group("area") or match.group("chat")
        if id_area != area:
            report.errors.append(f"{where} {row.req_id} belongs to area {id_area}, not {area}")
    if row.req_id in seen:
        report.errors.append(f"{where} duplicate ID {row.req_id} (first at {seen[row.req_id]})")
    else:
        seen[row.req_id] = where
    if row.priority not in (*PRIORITIES, RETIRED):
        report.errors.append(f"{where} {row.req_id} bad priority '{row.priority}'")
    if row.status is not None and row.status not in STATUSES:
        report.errors.append(f"{where} {row.req_id} bad status '{row.status}'")


def _counts_cells(c: Counts) -> Iterable[str]:
    yield str(c.total)
    yield from (str(c.priority[p]) for p in PRIORITIES)
    yield from (str(c.status[s]) for s in (*STATUSES, NO_STATUS))


def index_table(report: Report) -> str:
    lines = [
        "| Area | Covers | Total | Must | Should | Could | Existing | Partial | New | No status |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for name, counts in report.counts.items():
        stem = name.removesuffix(".md")
        key = AREAS.get(stem, stem.upper())
        lines.append(
            f"| [{key}]({name}) | {report.titles[name]} | "
            + " | ".join(_counts_cells(counts))
            + " |"
        )
    lines.append(
        "| **Total** | | " + " | ".join(f"**{v}**" for v in _counts_cells(report.total)) + " |"
    )
    return "\n".join(lines)


def _readme_block(text: str) -> str | None:
    if INDEX_START not in text or INDEX_END not in text:
        return None
    return text.split(INDEX_START, 1)[1].split(INDEX_END, 1)[0].strip()


def _check_readme(folder: Path, report: Report) -> None:
    readme = folder / "README.md"
    if not readme.exists():
        return
    block = _readme_block(readme.read_text(encoding="utf-8"))
    if block is None:
        report.errors.append(f"README.md has no index markers {INDEX_START} ... {INDEX_END}")
    elif block != index_table(report):
        report.errors.append(
            "README index is stale: run python -m tools.requirements_check --write-index"
        )


def write_index(folder: Path, report: Report) -> None:
    readme = folder / "README.md"
    text = readme.read_text(encoding="utf-8")
    before, rest = text.split(INDEX_START, 1)
    after = rest.split(INDEX_END, 1)[1]
    readme.write_text(
        f"{before}{INDEX_START}\n{index_table(report)}\n{INDEX_END}{after}", encoding="utf-8"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument(
        "--write-index", action="store_true", help="refresh the index table in README.md"
    )
    parser.add_argument(
        "--warnings", action="store_true", help="also list cited paths that do not exist"
    )
    args = parser.parse_args(argv)
    folder = args.root / "docs" / "requirements"
    report = check(folder, args.root)
    if args.write_index:
        write_index(folder, report)
        report = check(folder, args.root)
    print(index_table(report))
    if args.warnings:
        for warning in report.warnings:
            print(f"warning: {warning}")
    print(
        f"\n{report.total.total} requirements, {len(report.errors)} errors, {len(report.warnings)} warnings"
    )
    for error in report.errors:
        print(f"error: {error}", file=sys.stderr)
    return 1 if report.errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
