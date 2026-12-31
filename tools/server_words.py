"""Every sentence the server says to people has a text in every language
(REQ-QUAL-I18N-9).

Reads the code under ``src/stonks`` and finds three kinds of text: what an
error of the ``AppError`` family is raised with, the title and body of every
``Event(...)`` and ``Notification(...)``, and every account email. A text built in the same
function, or by a helper of the same module, is followed. Each one must be
known to the language's catalogue in ``src/stonks/i18n``, whole or sentence by
sentence, with ``{0}``, ``{1}`` where its variable parts come.

    uv run python -m tools.server_words           # exit 1 when a text is missing
    uv run python -m tools.server_words --unread  # texts built elsewhere, by module
"""

from __future__ import annotations

import ast
import json
import re
import sys
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path

from stonks.i18n import Catalogue, Part, catalogue_path, holes, languages

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src" / "stonks"

#: One word is a code or a name, not a sentence.
_WORDS = re.compile(r"[A-Za-z]{2,}\S*\s(?:.*\s)?\S*[A-Za-z]{2,}", re.DOTALL)
_DEPTH = 4


@dataclass
class Found:
    #: Template to the first module that says it.
    texts: dict[str, str] = field(default_factory=dict)
    #: Module to how many texts could not be read there.
    unread: Counter[str] = field(default_factory=Counter)

    def add(self, module: str, said: list[str] | None) -> None:
        if said is None:
            self.unread[module] += 1
            return
        for text in said:
            template = numbered(text)
            if _WORDS.search(re.sub(r"\{\d+\}", "", template)):
                self.texts.setdefault(template, module)


def numbered(text: str) -> str:
    """``\\0`` marks a variable part while a text is put together."""
    count = iter(range(1000))
    return re.sub("\0", lambda _: f"{{{next(count)}}}", text).strip()


def _module(path: Path) -> str:
    return path.relative_to(SRC).as_posix()


@cache
def _trees() -> dict[Path, ast.Module]:
    return {p: ast.parse(p.read_text(encoding="utf-8")) for p in sorted(SRC.rglob("*.py"))}


def error_classes() -> set[str]:
    bases: dict[str, set[str]] = {}
    for tree in _trees().values():
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                bases.setdefault(node.name, set()).update(
                    ast.unparse(b).split(".")[-1] for b in node.bases
                )
    family = {"AppError"}
    while True:
        more = {c for c, b in bases.items() if c not in family and b & family}
        if not more:
            return family
        family |= more


class _Reader:
    """The texts an expression can be, within one module."""

    def __init__(self, tree: ast.Module) -> None:
        self.functions = {
            n.name: n
            for n in ast.walk(tree)
            if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef)
        }
        self.constants = _assigned(tree.body)

    def texts(
        self, node: ast.expr | None, scope: ast.AST | None, depth: int = 0
    ) -> list[str] | None:
        if node is None or depth > _DEPTH:
            return None
        go = depth + 1
        if isinstance(node, ast.Constant):
            return [node.value] if isinstance(node.value, str) else None
        if isinstance(node, ast.JoinedStr):
            return [
                "".join(str(v.value) if isinstance(v, ast.Constant) else "\0" for v in node.values)
            ]
        if isinstance(node, ast.IfExp):
            return _both(self.texts(node.body, scope, go), self.texts(node.orelse, scope, go))
        if isinstance(node, ast.BoolOp):
            sides = [self.texts(v, scope, go) for v in node.values]
            known = [s for s in sides if s is not None]
            return [t for s in known for t in s] if known else None
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            left, right = self.texts(node.left, scope, go), self.texts(node.right, scope, go)
            if left is None and right is None:
                return None
            return [a + b for a in left or ["\0"] for b in right or ["\0"]]
        if isinstance(node, ast.Name):
            return self._name(node.id, scope, go)
        if isinstance(node, ast.Subscript):
            return self._table(node.value, scope, go)
        if isinstance(node, ast.Call):
            return self._call(node, scope, go)
        return None

    def _name(self, name: str, scope: ast.AST | None, depth: int) -> list[str] | None:
        values: list[ast.expr] = []
        if isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef):
            values = _assigned(scope.body).get(name, [])
        values = values or self.constants.get(name, [])
        out: list[str] = []
        for value in values:
            said = self.texts(value, scope, depth)
            if said is None:
                return None
            out += said
        return out or None

    def _table(self, node: ast.expr, scope: ast.AST | None, depth: int) -> list[str] | None:
        if isinstance(node, ast.Name):
            for value in self.constants.get(node.id, []):
                if isinstance(value, ast.Dict):
                    said = [self.texts(v, scope, depth) for v in value.values]
                    if all(s is not None for s in said):
                        return [t for s in said for t in s or []]
        return None

    def _call(self, node: ast.Call, scope: ast.AST | None, depth: int) -> list[str] | None:
        called = node.func
        if isinstance(called, ast.Attribute):
            if called.attr == "format":
                said = self.texts(called.value, scope, depth)
                return [re.sub(r"\{\w*(?::[^{}]*)?\}", "\0", t) for t in said] if said else None
            if called.attr in ("strip", "rstrip", "lstrip"):
                return self.texts(called.value, scope, depth)
            return None
        if isinstance(called, ast.Name):
            if called.id == "clean_text" and node.args:
                return self.texts(node.args[0], scope, depth)
            helper = self.functions.get(called.id)
            if helper is not None:
                out: list[str] = []
                for inner in ast.walk(helper):
                    if isinstance(inner, ast.Return):
                        said = self.texts(inner.value, helper, depth)
                        if said is None:
                            return None
                        out += said
                return out or None
        return None


def _both(a: list[str] | None, b: list[str] | None) -> list[str] | None:
    return None if a is None or b is None else a + b


def _assigned(body: list[ast.stmt]) -> dict[str, list[ast.expr]]:
    out: dict[str, list[ast.expr]] = {}
    for statement in body:
        for node in ast.walk(statement):
            if isinstance(node, ast.Assign):
                targets: list[ast.expr] = node.targets
                value: ast.expr | None = node.value
            elif isinstance(node, ast.AnnAssign | ast.AugAssign):
                targets, value = [node.target], node.value
            else:
                continue
            for target in targets:
                if isinstance(target, ast.Name) and value is not None:
                    out.setdefault(target.id, []).append(value)
                elif isinstance(target, ast.Tuple) and isinstance(value, ast.Tuple):
                    for name, part in zip(target.elts, value.elts, strict=False):
                        if isinstance(name, ast.Name):
                            out.setdefault(name.id, []).append(part)
    return out


def _calls(tree: ast.Module) -> Iterator[tuple[ast.Call, ast.AST | None]]:
    """Every call with the innermost function around it."""

    def walk(node: ast.AST, scope: ast.AST | None) -> Iterator[tuple[ast.Call, ast.AST | None]]:
        if isinstance(node, ast.Call):
            yield node, scope
        inside = node if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) else scope
        for child in ast.iter_child_nodes(node):
            yield from walk(child, inside)

    yield from walk(tree, None)


def error_texts() -> Found:
    found = Found()
    family = error_classes()
    for path, tree in _trees().items():
        reader = _Reader(tree)
        for call, scope in _calls(tree):
            name = ast.unparse(call.func).split(".")[-1]
            # A SaidError is raised with its text in every language.
            if name == "SaidError" or name not in family or not call.args:
                continue
            said = [self_said for a in call.args if (self_said := reader.texts(a, scope))]
            found.add(_module(path), [t for s in said for t in s] if said else None)
    return found


def notification_texts() -> Found:
    found = Found()
    for path, tree in _trees().items():
        reader = _Reader(tree)
        for call, scope in _calls(tree):
            if ast.unparse(call.func).split(".")[-1] not in ("Event", "Notification"):
                continue
            given = {k.arg: k.value for k in call.keywords}
            for name in ("title", "body", "message"):
                if name in given:
                    found.add(_module(path), reader.texts(given[name], scope))
    return found


_LONE = re.compile(r"(?:^|(?<=[.!?:]))\s*(?:\{\d+\}\s*)+(?=$|[A-Z])")


def _known(words: Catalogue, template: str) -> bool:
    """The catalogue has the template, or its words without the parts that
    stand alone: those are sentences of their own, or nothing."""
    alone = _LONE.sub(" ", template).strip()
    return words.text(template) is not None or words.text(alone) is not None


def email_texts() -> Found:
    """The subject and body of every ``AccountEmail(purpose, subject, body)``."""
    found = Found()
    for path, tree in _trees().items():
        reader = _Reader(tree)
        for call, scope in _calls(tree):
            if ast.unparse(call.func).split(".")[-1] == "AccountEmail":
                for written in call.args[1:]:
                    found.add(_module(path), reader.texts(written, scope))
    return found


def every_text() -> list[tuple[Part, Found]]:
    return [
        ("errors", error_texts()),
        ("notifications", notification_texts()),
        ("emails", email_texts()),
    ]


def problems(part: Part, found: Found) -> list[str]:
    out: list[str] = []
    for language in languages():
        path = catalogue_path(part, language)
        texts: dict[str, str] = json.loads(path.read_text(encoding="utf-8"))
        words = Catalogue(texts)
        out += [
            f"{path.name}: no text for {template!r} ({module})"
            for template, module in found.texts.items()
            if not _known(words, template)
        ]
        out += [
            f"{path.name}: other parts than {source!r}"
            for source, target in texts.items()
            if not holes(target) <= holes(source)
        ]
    return out


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    parts = every_text()
    if "--unread" in sys.argv:
        for part, found in parts:
            print(f"{part}: {sum(found.unread.values())} texts are built elsewhere")
            for module, count in found.unread.most_common():
                print(f"  {count:3} {module}")
        return 0
    lines = [p for part, found in parts for p in problems(part, found)]
    print("\n".join(lines) or "every server text has its words in every language")
    return 1 if lines else 0


if __name__ == "__main__":
    raise SystemExit(main())
