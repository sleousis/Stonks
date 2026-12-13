"""Find write transactions that stay open across a network call or slow file
I/O (REQ-QUAL-RES-5).

A state or lake transaction holds the one write lock. A network call inside
it makes every other writer wait for a remote server: that is how one slow
vendor answer stalls the whole app. This check reads the source (it runs
nothing) and reports each ``with <x>.transaction():`` block whose body, or
anything that body calls inside ``stonks``, reaches:

- the network: ``requests``, ``httpx``, ``httpx2``, ``urllib``, ``socket``,
  ``smtplib``, ``pywebpush``, a broker or data source client
  (``broker.submit...``, ``source.fetch_...``),
- a wait: ``time.sleep``, ``subprocess``,
- slow file work: ``shutil`` copies and deletes, reading or writing a file.

Calls are followed by name through functions, ``self`` methods and imported
``stonks`` names. A call the check cannot resolve (a callback, a duck typed
object) is not followed, so a clean run is strong evidence and not a proof.

A function that runs ``BEGIN`` itself is checked from there to its last
``COMMIT``. A call that must stay says why, on its line or the line above::

    # transaction-io: one small local settings file, never the network
    config = ConnectionsConfig.load()

Run it with ``uv run python -m tools.transaction_check``. CI runs it as
``tests/unit/test_transaction_check.py``.
"""

from __future__ import annotations

import ast
import re
import sys
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"

ALLOW = re.compile(r"#\s*transaction-io:\s*(\S.*)")

#: Modules whose every call leaves the process.
NETWORK_MODULES = frozenset(
    {"requests", "httpx", "httpx2", "urllib.request", "socket", "smtplib", "pywebpush"}
)
#: ``module.function`` calls that wait or move whole files.
SLOW_CALLS = frozenset(
    {
        "time.sleep",
        "shutil.copy",
        "shutil.copy2",
        "shutil.copyfile",
        "shutil.copytree",
        "shutil.move",
        "shutil.rmtree",
    }
)
SLOW_MODULES = frozenset({"subprocess"})
#: Methods that read or write a file, on any object.
FILE_METHODS = frozenset({"read_text", "write_text", "read_bytes", "write_bytes"})
#: Methods that reach a vendor or a broker, on a name that looks like one.
REMOTE_METHOD = re.compile(
    r"^(fetch_\w+|submit\w*|cancel_order\w*|get_order_state\w*|get_market_clock|get_account\w*)$"
)
REMOTE_OWNER = re.compile(r"(^|_)(broker|source|vendor|gateway|client|session|connection)s?$")


@dataclass(frozen=True)
class Finding:
    path: str
    line: int
    #: What the block reaches, as the chain of calls that gets there.
    chain: tuple[str, ...]

    def __str__(self) -> str:
        return f"{self.path}:{self.line}: a write transaction reaches {' -> '.join(self.chain)}"


@dataclass
class _Function:
    module: _Module
    owner: str | None
    node: ast.FunctionDef | ast.AsyncFunctionDef


@dataclass
class _Module:
    name: str
    path: Path
    tree: ast.Module
    lines: list[str]
    #: Local name to the dotted thing it was imported as.
    imports: dict[str, str] = field(default_factory=dict)
    functions: dict[str, _Function] = field(default_factory=dict)


def _dotted(node: ast.expr) -> str | None:
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if not isinstance(node, ast.Name):
        return None
    return ".".join([node.id, *reversed(parts)])


def _load(path: Path, name: str) -> _Module:
    text = path.read_text(encoding="utf-8")
    module = _Module(name, path, ast.parse(text), text.splitlines())
    for node in ast.walk(module.tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                module.imports[alias.asname or alias.name.split(".")[0]] = (
                    alias.name if alias.asname else alias.name.split(".")[0]
                )
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            for alias in node.names:
                module.imports[alias.asname or alias.name] = f"{node.module}.{alias.name}"
    for node in module.tree.body:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            module.functions[node.name] = _Function(module, None, node)
        elif isinstance(node, ast.ClassDef):
            for item in node.body:
                if isinstance(item, ast.FunctionDef | ast.AsyncFunctionDef):
                    module.functions[f"{node.name}.{item.name}"] = _Function(
                        module, node.name, item
                    )
    return module


def _calls(nodes: list[ast.stmt]) -> Iterator[ast.Call]:
    """Every call made while ``nodes`` run. A nested function or lambda only
    runs when something calls it, so its body is left out."""
    stack: list[ast.AST] = list(reversed(nodes))
    while stack:
        node = stack.pop()
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda | ast.ClassDef):
            continue
        if isinstance(node, ast.Call):
            yield node
        stack.extend(reversed(list(ast.iter_child_nodes(node))))


def _scopes(node: ast.AST, owner: str | None) -> Iterator[tuple[str | None, ast.AST]]:
    """Every node below ``node`` with the class it sits in."""
    for child in ast.iter_child_nodes(node):
        yield owner, child
        yield from _scopes(child, child.name if isinstance(child, ast.ClassDef) else owner)


def _opens_transaction(node: ast.With) -> bool:
    return any(
        isinstance(i.context_expr, ast.Call)
        and isinstance(i.context_expr.func, ast.Attribute)
        and i.context_expr.func.attr == "transaction"
        for i in node.items
    )


def _runs_sql(call: ast.Call, word: str) -> bool:
    first = call.args[0] if call.args else None
    return (
        isinstance(call.func, ast.Attribute)
        and call.func.attr == "execute"
        and isinstance(first, ast.Constant)
        and isinstance(first.value, str)
        and first.value.upper().startswith(word)
    )


class Checker:
    def __init__(self, src: Path) -> None:
        self._src = src
        self.modules: dict[str, _Module] = {}
        for path in sorted(src.rglob("*.py")):
            parts = path.relative_to(src).with_suffix("").parts
            if parts[-1] == "__init__":
                parts = parts[:-1]
            name = ".".join(parts)
            self.modules[name] = _load(path, name)

    def blocks(self) -> Iterator[tuple[_Module, str | None, int, list[ast.Call]]]:
        """Every write transaction: its module, class, line and calls."""
        for module in self.modules.values():
            for owner, node in _scopes(module.tree, None):
                if isinstance(node, ast.With) and _opens_transaction(node):
                    yield module, owner, node.lineno, list(_calls(node.body))
                elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                    calls = list(_calls(node.body))
                    begin = [c.lineno for c in calls if _runs_sql(c, "BEGIN")]
                    commit = [c.lineno for c in calls if _runs_sql(c, "COMMIT")]
                    if begin and commit:
                        inside = [c for c in calls if min(begin) < c.lineno < max(commit)]
                        yield module, owner, min(begin), inside

    def findings(self) -> list[Finding]:
        out: list[Finding] = []
        for module, owner, line, calls in self.blocks():
            chain = self._reaches(module, owner, calls, set())
            if chain is not None:
                path = module.path.relative_to(self._src.parent).as_posix()
                out.append(Finding(path, line, chain))
        return out

    # ---- internals -------------------------------------------------------------

    @staticmethod
    def _allowed(module: _Module, line: int) -> bool:
        return any(ALLOW.search(text) for text in module.lines[max(0, line - 2) : line])

    def _reaches(
        self, module: _Module, owner: str | None, calls: Iterable[ast.Call], seen: set[int]
    ) -> tuple[str, ...] | None:
        """The first chain from ``calls`` to slow work. ``seen``
        holds the functions this block already looked into."""
        for call in calls:
            if self._allowed(module, call.lineno):
                continue
            direct = self._slow(module, call)
            if direct is not None:
                return (direct,)
            target = self._resolve(module, owner, call)
            if target is None or id(target) in seen:
                continue
            seen.add(id(target))
            chain = self._reaches(target.module, target.owner, _calls(target.node.body), seen)
            if chain is not None:
                return (target.node.name, *chain)
        return None

    def _slow(self, module: _Module, call: ast.Call) -> str | None:
        """The name of a call that leaves the process, waits or moves files."""
        name = _dotted(call.func)
        if name is not None:
            head, _, rest = name.partition(".")
            full = module.imports.get(head, head) + (f".{rest}" if rest else "")
            imported = head in module.imports
            if imported and (
                full in SLOW_CALLS or full.rpartition(".")[0] in NETWORK_MODULES | SLOW_MODULES
            ):
                return full
            if name == "open" and not imported:
                return "open"
        if isinstance(call.func, ast.Attribute):
            method = call.func.attr
            if method in FILE_METHODS:
                return method
            holder = call.func.value
            owner = (
                holder.attr
                if isinstance(holder, ast.Attribute)
                else holder.id
                if isinstance(holder, ast.Name)
                else ""
            )
            if REMOTE_METHOD.match(method) and REMOTE_OWNER.search(owner):
                return f"{owner}.{method}"
        return None

    def _resolve(self, module: _Module, owner: str | None, call: ast.Call) -> _Function | None:
        name = _dotted(call.func)
        if name is None:
            return None
        head, _, rest = name.partition(".")
        if head == "self":
            return module.functions.get(f"{owner}.{rest}") if owner else None
        if not rest and head in module.functions:
            return module.functions[head]
        full = module.imports.get(head)
        if full is None:
            return module.functions.get(name)
        return self._lookup(f"{full}.{rest}" if rest else full)

    def _lookup(self, dotted: str, depth: int = 0) -> _Function | None:
        """The function ``dotted`` names, through one or two re-exports."""
        parts = dotted.split(".")
        for cut in range(len(parts) - 1, 0, -1):
            module = self.modules.get(".".join(parts[:cut]))
            if module is None:
                continue
            rest = parts[cut:]
            found = module.functions.get(".".join(rest)) or module.functions.get(
                f"{rest[0]}.__init__" if len(rest) == 1 else ""
            )
            if found is not None:
                return found
            again = module.imports.get(rest[0])
            if again is not None and depth < 3:
                return self._lookup(".".join([again, *rest[1:]]), depth + 1)
            return None
        return None


def check(src: Path = SRC) -> list[Finding]:
    return Checker(src).findings()


def main() -> int:
    found = check()
    for item in found:
        print(item)
    if found:
        print(
            f"\n{len(found)} write transaction(s) wait on the network or a file. Do that work"
            " before or after the block, or say why it is safe with '# transaction-io: ...'."
        )
        return 1
    print("No write transaction reaches the network or slow file work.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
