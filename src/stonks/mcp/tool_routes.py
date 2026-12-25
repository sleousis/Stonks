"""Which REST routes each MCP tool calls, read from the tool's own code.

Every tool is a thin client of the REST API (``t.get("/api/...")``), so its
permission is the permission of the routes it calls. This module reads the
tool modules' source and lists those calls, through helper functions and
path variables. Nothing is listed by hand, so a new tool needs no entry
(REQ-API-OPS-4). :mod:`stonks.inventory` matches the calls to the routes.
"""

from __future__ import annotations

import ast
import inspect
import re
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from types import FunctionType, ModuleType

from stonks.mcp.tools import MODULES
from stonks.mcp.tools.common import ALIASES, RouteRead

#: One call: the HTTP method and the path, with ``{}`` for each part the
#: tool fills in at run time.
RouteCall = tuple[str, str]

#: What each method of the tool context calls: the HTTP verb and which
#: arguments are paths. ``post_or_job`` falls back to a job route.
_CALLS: dict[str, tuple[str, tuple[int, ...]]] = {
    **{verb: (verb.upper(), (0,)) for verb in ("get", "post", "put", "patch", "delete")},
    "post_or_job": ("POST", (0, 2)),
}
_FunctionNode = ast.FunctionDef | ast.AsyncFunctionDef
#: The texts each name may hold inside one function.
_Names = Mapping[str, tuple[str, ...]]


def tool_route_calls(modules: Iterable[ModuleType] = MODULES) -> dict[str, tuple[RouteCall, ...]]:
    """``{tool name: its REST calls}`` for every tool of ``modules``, old
    tool names included."""
    out: dict[str, tuple[RouteCall, ...]] = {}
    read: dict[str, _Source] = {}
    for module in modules:
        for value in vars(module).values():
            if isinstance(value, tuple):
                out.update({r.name: (("GET", r.path),) for r in value if isinstance(r, RouteRead)})
        source = _Source.read(module, read)
        for node in source.functions.values():
            if _is_tool(node):
                out[node.name] = tuple(dict.fromkeys(source.calls(node, {}, frozenset())))
    out.update({old: out[new] for old, new in ALIASES.items() if new in out})
    return out


def _is_tool(node: _FunctionNode) -> bool:
    """Registered with ``@<server>.tool(...)``: the tool is named after it."""
    targets = (d.func if isinstance(d, ast.Call) else d for d in node.decorator_list)
    return any(isinstance(t, ast.Attribute) and t.attr == "tool" for t in targets)


def _is_api(receiver: ast.expr) -> bool:
    """The tool context (``t``) or the API client itself (``api``)."""
    if isinstance(receiver, ast.Attribute):
        return receiver.attr == "api"
    return isinstance(receiver, ast.Name) and receiver.id in ("t", "api")


@dataclass(frozen=True)
class _Source:
    """One tool module: its functions, nested ones included, by name.

    ``shared`` holds every module one scan has read, by name. The first chat
    message after a start waits for that scan, so no module is parsed twice."""

    module: ModuleType
    functions: Mapping[str, _FunctionNode]
    shared: dict[str, _Source] = field(repr=False, compare=False)

    @classmethod
    def read(cls, module: ModuleType, shared: dict[str, _Source]) -> _Source:
        found = shared.get(module.__name__)
        if found is None:
            tree = ast.parse(inspect.getsource(module))
            functions = {n.name: n for n in ast.walk(tree) if isinstance(n, _FunctionNode)}
            found = shared[module.__name__] = cls(module, functions, shared)
        return found

    def calls(self, fn: _FunctionNode, given: _Names, seen: frozenset[str]) -> Iterator[RouteCall]:
        """The REST calls ``fn`` and its helpers make."""
        names = self._assigned(fn, given)
        for node in ast.walk(fn):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if isinstance(func, ast.Attribute) and func.attr in _CALLS:
                verb, places = _CALLS[func.attr]
                for arg in (node.args[i] for i in places if i < len(node.args)):
                    paths = self._texts(arg, names)
                    if not paths and _is_api(func.value):
                        where = f"{self.module.__name__}:{node.lineno}"
                        raise ValueError(f"cannot read which route {where} calls")
                    for path in paths:
                        if path.startswith("/api/"):
                            yield verb, path
            elif isinstance(func, ast.Name) and func.id not in seen:
                home = self._home(func.id)
                if home is not None:
                    target = home.functions[func.id]
                    bound = self._bound(node, target, names)
                    yield from home.calls(target, bound, seen | {func.id})

    def _home(self, name: str) -> _Source | None:
        """The tool module that defines the function ``name``, if one does."""
        if name in self.functions:
            return self
        value = getattr(self.module, name, None)
        if not isinstance(value, FunctionType) or not value.__module__.startswith("stonks.mcp"):
            return None
        module = inspect.getmodule(value)
        home = _Source.read(module, self.shared) if module else None
        return home if home and name in home.functions else None

    def _bound(self, call: ast.Call, target: _FunctionNode, names: _Names) -> _Names:
        """The texts ``target``'s parameters hold in this call."""
        args = target.args
        params = [a.arg for a in (*args.posonlyargs, *args.args)]
        values: dict[str, ast.expr] = {}
        if args.defaults:
            values.update(zip(params[-len(args.defaults) :], args.defaults, strict=True))
        bound = {k: texts for k, v in values.items() if (texts := self._texts(v, {}))}
        given = dict(zip(params, call.args, strict=False))
        given.update({kw.arg: kw.value for kw in call.keywords if kw.arg})
        for name, value in given.items():
            bound.pop(name, None)
            if texts := self._texts(value, names):
                bound[name] = texts
        return bound

    def _assigned(self, fn: _FunctionNode, given: _Names) -> _Names:
        names = dict(given)
        for node in ast.walk(fn):
            target = node.targets[0] if isinstance(node, ast.Assign) else None
            if isinstance(node, ast.Assign) and isinstance(target, ast.Name):
                names[target.id] = names.get(target.id, ()) + self._texts(node.value, names)
        return {name: texts for name, texts in names.items() if texts}

    def _texts(self, node: ast.expr, names: _Names) -> tuple[str, ...]:
        """The texts an expression may be, ``{}`` for a part known at run time."""
        if isinstance(node, ast.Constant):
            return (node.value,) if isinstance(node.value, str) else ()
        if isinstance(node, ast.Name):
            if node.id in names:
                return names[node.id]
            value = getattr(self.module, node.id, None)
            return (value,) if isinstance(value, str) else ()
        if isinstance(node, ast.IfExp):
            test = self._texts(node.test, names)
            yes = self._texts(node.body, names) if not test or any(test) else ()
            no = self._texts(node.orelse, names) if not all(test) or not test else ()
            return yes + no
        if isinstance(node, ast.JoinedStr):
            out = ("",)
            for part in node.values:
                inner = part.value if isinstance(part, ast.FormattedValue) else part
                texts = self._texts(inner, names) or ("{}",)
                out = tuple(a + b for a in out for b in texts)
            return out
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            return self._returned(node, node.func.id, names)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr == "format":
                found = self._texts(node.func.value, names)
                return tuple(re.sub(r"\{\w+\}", "{}", text) for text in found)
            if node.func.attr == "get" and isinstance(node.func.value, ast.Name):
                # A table of routes by name (RESULT_ROUTES): any of them.
                table = getattr(self.module, node.func.value.id, None)
                if isinstance(table, dict):
                    return tuple(v for v in table.values() if isinstance(v, str))
        return ()

    def _returned(self, call: ast.Call, name: str, names: _Names) -> tuple[str, ...]:
        """The texts a path helper of this module returns."""
        target = self.functions.get(name)
        if target is None:
            return ()
        inside = self._assigned(target, self._bound(call, target, names))
        returns = (n.value for n in ast.walk(target) if isinstance(n, ast.Return) and n.value)
        return tuple(text for value in returns for text in self._texts(value, inside))
