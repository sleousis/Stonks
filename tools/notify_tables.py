"""The notification tables in ``docs/notifications.md``, made from code
(REQ-NOTIF-ROUTE-13, REQ-NOTIF-ROUTE-16).

Two tables sit between markers in the page:

- the categories: default urgency, how long a message is worth sending,
  and the channels each one uses by default
  (:data:`stonks.notify.events.DEFAULT_URGENCY`,
  :data:`stonks.notify.events.TTL_SECONDS`, the channel registry);
- the producers: every place that publishes a notification, from
  :data:`stonks.notify.producers.PRODUCERS`.

The producer list is checked against the code: :func:`scan` reads every
module under ``src/stonks`` and finds each ``Event(...)`` it builds. A
producer that is not in the list, or publishes a category, level, urgency
or audience its row does not name, fails :func:`problems`.

    uv run python -m tools.notify_tables           # rewrite the tables
    uv run python -m tools.notify_tables --check   # exit 1 when they are stale
"""

from __future__ import annotations

import ast
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src" / "stonks"
DOC = ROOT / "docs" / "notifications.md"

CATEGORY_BEGIN = "<!-- BEGIN generated: notification categories -->"
CATEGORY_END = "<!-- END generated: notification categories -->"
PRODUCER_BEGIN = "<!-- BEGIN generated: notification producers -->"
PRODUCER_END = "<!-- END generated: notification producers -->"

#: What an ``Audience`` factory call names.
_AUDIENCE_CALLS = {
    "users": "users",
    "owner_of": "owner",
    "admins": "admins",
    "subscribers": "subscribers",
}


@dataclass(frozen=True)
class Site:
    """One ``Event(...)`` in the code. ``None``: not a literal there."""

    module: str
    line: int
    category: str | None
    level: str | None
    urgency: str | None
    audience: str | None


def _literal(node: ast.expr | None, absent: str | None) -> str | None:
    if node is None:
        return absent
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _audience(node: ast.expr | None) -> str | None:
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "Audience"
    ):
        return _AUDIENCE_CALLS.get(node.func.attr)
    return None


def _event_names(tree: ast.Module) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module in (
            "stonks.notify.events",
            "stonks.notify",
        ):
            names |= {a.asname or a.name for a in node.names if a.name == "Event"}
    return names


def _dicts(scope: ast.AST) -> dict[str, dict[str, ast.expr]]:
    """``name = {...}`` dict literals with string keys in ``scope``, for
    ``Event(**name)``."""
    out: dict[str, dict[str, ast.expr]] = {}
    for node in ast.walk(scope):
        target: ast.expr | None = None
        value: ast.expr | None = None
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target, value = node.targets[0], node.value
        elif isinstance(node, ast.AnnAssign):
            target, value = node.target, node.value
        if isinstance(target, ast.Name) and isinstance(value, ast.Dict):
            out[target.id] = {
                k.value: v
                for k, v in zip(value.keys, value.values, strict=True)
                if isinstance(k, ast.Constant) and isinstance(k.value, str)
            }
    return out


def scan_source(module: str, source: str) -> list[Site]:
    tree = ast.parse(source)
    names = _event_names(tree)
    if not names:
        return []
    parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    scopes: dict[ast.AST, dict[str, dict[str, ast.expr]]] = {}
    sites: list[Site] = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)):
            continue
        if node.func.id not in names:
            continue
        scope: ast.AST = node
        while scope in parents and not isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef):
            scope = parents[scope]
        if scope not in scopes:
            scopes[scope] = _dicts(scope)
        shared = scopes[scope]
        kw: dict[str, ast.expr] = {}
        for k in node.keywords:
            if k.arg is None and isinstance(k.value, ast.Name):
                kw.update(shared.get(k.value.id, {}))
            elif k.arg is not None:
                kw[k.arg] = k.value
        sites.append(
            Site(
                module=module,
                line=node.lineno,
                category=_literal(kw.get("category"), None),
                level=_literal(kw.get("level"), "info"),
                urgency=_literal(kw.get("urgency"), "default"),
                audience=_audience(kw.get("audience")),
            )
        )
    return sorted(sites, key=lambda s: s.line)


def scan(root: Path = SRC) -> list[Site]:
    """Every ``Event(...)`` built under ``root``."""
    sites: list[Site] = []
    for path in sorted(root.rglob("*.py")):
        source = path.read_text(encoding="utf-8")
        if "Event" in source:
            sites += scan_source(path.relative_to(root).as_posix(), source)
    return sites


def problems(sites: Iterable[Site]) -> list[str]:
    """Where the code and the producer list disagree. Empty: they agree."""
    from stonks.notify.producers import PRODUCERS

    by_module: dict[str, list] = {}
    for p in PRODUCERS:
        by_module.setdefault(p.module, []).append(p)
    out: list[str] = []
    seen: set[str] = set()
    for site in sites:
        where = f"src/stonks/{site.module}:{site.line}"
        rows = by_module.get(site.module)
        if not rows:
            out.append(f"{where}: publishes, but src/stonks/notify/producers.py has no row for it")
            continue
        seen.add(site.module)
        if site.category is not None:
            rows = [p for p in rows if site.category in p.categories]
            if not rows:
                out.append(f"{where}: category {site.category!r} is not in its producer row")
                continue
        for field, attr, value in (
            ("level", "levels", site.level),
            ("urgency", "urgencies", site.urgency),
            ("audience", "audiences", site.audience),
        ):
            allowed = {v for p in rows for v in getattr(p, attr)}
            if value is not None and value not in allowed:
                out.append(f"{where}: {field} {value!r} is not in its producer row")
    for module in sorted(set(by_module) - seen):
        out.append(f"src/stonks/notify/producers.py: {module} no longer publishes")
    return out


# ---- the tables ---------------------------------------------------------------------


def _hours(seconds: int) -> str:
    return f"{seconds // 3600} h"


def category_table() -> str:
    from stonks.notify.channels import channel_defaults
    from stonks.notify.events import CATEGORIES, DEFAULT_URGENCY, TTL_SECONDS

    defaults = channel_defaults()
    on = ", ".join(n for n, (enabled, _) in sorted(defaults.items()) if enabled) or "none"
    fallback = ", ".join(n for n, (_, back) in sorted(defaults.items()) if back) or "none"
    lines = [
        "| Category | Default urgency | Worth sending for | Channels on by default"
        " | Fallback when urgent and no push device |",
        "| --- | --- | --- | --- | --- |",
    ]
    for category in CATEGORIES:
        lines.append(
            f"| `{category}` | {DEFAULT_URGENCY[category]} | {_hours(TTL_SECONDS[category])}"
            f" | {on} | {fallback} |"
        )
    return "\n".join(lines)


def producer_table() -> str:
    from stonks.notify.producers import PRODUCERS

    lines = [
        "| Producer | What | Category | Level | Urgency | Audience | Dedupe key |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for p in sorted(PRODUCERS, key=lambda p: (p.module, p.categories)):
        lines.append(
            f"| `{p.module}` | {p.what} | {', '.join(p.categories)} | {', '.join(p.levels)}"
            f" | {', '.join(p.urgencies)} | {', '.join(p.audiences)} | {p.dedupe} |"
        )
    return "\n".join(lines)


def _replace(text: str, begin: str, end: str, body: str) -> str:
    head, mark, rest = text.partition(begin)
    if not mark:
        raise ValueError(f"{DOC.name} has no {begin}")
    _, mark, tail = rest.partition(end)
    if not mark:
        raise ValueError(f"{DOC.name} has no {end}")
    return f"{head}{begin}\n{body}\n{end}{tail}"


def render(text: str) -> str:
    text = _replace(text, CATEGORY_BEGIN, CATEGORY_END, category_table())
    return _replace(text, PRODUCER_BEGIN, PRODUCER_END, producer_table())


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    found = problems(scan())
    for line in found:
        print(line)
    current = DOC.read_text(encoding="utf-8")
    wanted = render(current)
    if "--check" in args:
        if wanted != current:
            print(f"{DOC.relative_to(ROOT).as_posix()} is stale: run python -m tools.notify_tables")
            return 1
        return 1 if found else 0
    if wanted != current:
        DOC.write_text(wanted, encoding="utf-8", newline="\n")
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(main())
