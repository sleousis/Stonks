"""Runs the Pine scripts Stonks writes, so tests can compare their numbers
and trades with our own.

This is a small reader of the part of Pine version 6 the export uses, not
TradingView's. It parses the script text (nothing is copied by hand into a
test), runs it candle by candle with history per call, and fills market
orders at the next open. The ``ta.`` functions follow the formulas in the Pine
reference manual. It is strict where Pine is loose: an unknown name, a
division by zero or a ``ta.`` call that does not run on every candle is an
error here. A person still has to paste one export into TradingView, because
only TradingView can say that its compiler takes it.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import pandas as pd

NA = math.nan

_TOKEN = re.compile(
    r"\s*(?:(?P<num>\d+\.?\d*(?:e-?\d+)?|\.\d+(?:e-?\d+)?)"
    r'|(?P<str>"(?:[^"\\]|\\.)*")'
    r"|(?P<name>[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*)"
    r"|(?P<op>:=|\+=|\*=|=>|<=|>=|==|!=|[-+*/%<>=?:()\[\],]))"
)
_TYPES = {"float", "int", "bool", "string"}


class PineError(Exception):
    """The script does something this reader (or Pine) does not take."""


# ---- reading ------------------------------------------------------------------


def _strip_comment(line: str) -> str:
    out, quoted, i = [], False, 0
    while i < len(line):
        c = line[i]
        if quoted and c == "\\":
            out.append(line[i : i + 2])
            i += 2
            continue
        if c == '"':
            quoted = not quoted
        if not quoted and line.startswith("//", i):
            break
        out.append(c)
        i += 1
    if quoted:
        raise PineError(f"a string runs over the end of the line: {line!r}")
    return "".join(out).rstrip()


def _depth(line: str) -> int:
    bare = re.sub(r'"(?:[^"\\]|\\.)*"', "", line)
    return sum(bare.count(c) for c in "([") - sum(bare.count(c) for c in ")]")


def logical_lines(script: str) -> list[tuple[int, str]]:
    """``(indent, code)``, with lines wrapped inside brackets joined."""
    out: list[tuple[int, str]] = []
    open_, held, indent = 0, "", 0
    # splitlines() also cuts at \x0b, \x0c, \x85, \u2028 and \u2029
    for raw in script.splitlines():
        code = _strip_comment(raw)
        if not code.strip():
            continue
        if open_ == 0:
            indent, held = len(code) - len(code.lstrip(" ")), code.strip()
        else:
            held += " " + code.strip()
        open_ += _depth(code)
        if open_ < 0:
            raise PineError(f"a bracket too many: {raw!r}")
        if open_ == 0:
            if indent % 4:
                raise PineError(f"indent of {indent}: {raw!r}")
            out.append((indent // 4, held))
    if open_:
        raise PineError("a bracket is never closed")
    return out


def _tokens(code: str) -> list[tuple[str, str]]:
    out, at = [], 0
    while at < len(code):
        m = _TOKEN.match(code, at)
        if m is None or m.end() == at:
            raise PineError(f"cannot read {code[at:]!r} in {code!r}")
        kind = str(m.lastgroup)
        out.append((kind, m.group(kind)))
        at = m.end()
    return out


@dataclass
class Node:
    kind: str
    value: Any = None
    args: list[Any] = field(default_factory=list)
    named: dict[str, Any] = field(default_factory=dict)


class _Expr:
    """Expressions, by Pine's operator order."""

    def __init__(self, tokens: list[tuple[str, str]]) -> None:
        self.tokens, self.at = tokens, 0

    def peek(self) -> str | None:
        return self.tokens[self.at][1] if self.at < len(self.tokens) else None

    def take(self, want: str | None = None) -> tuple[str, str]:
        if self.at >= len(self.tokens):
            raise PineError("the line ends too early")
        token = self.tokens[self.at]
        if want is not None and token[1] != want:
            raise PineError(f"expected {want!r}, found {token[1]!r}")
        self.at += 1
        return token

    def whole(self) -> Node:
        node = self.ternary()
        if self.peek() is not None:
            raise PineError(f"{self.peek()!r} left over")
        return node

    def ternary(self) -> Node:
        test = self.binary(0)
        if self.peek() != "?":
            return test
        self.take("?")
        yes = self.ternary()
        self.take(":")
        return Node("pick", args=[test, yes, self.ternary()])

    LEVELS = (("or",), ("and",), ("==", "!="), ("<", "<=", ">", ">="), ("+", "-"), ("*", "/", "%"))

    def binary(self, level: int) -> Node:
        if level == len(self.LEVELS):
            return self.unary()
        left = self.binary(level + 1)
        while self.peek() in self.LEVELS[level]:
            op = self.take()[1]
            left = Node("op", op, [left, self.binary(level + 1)])
        return left

    def unary(self) -> Node:
        if self.peek() in ("not", "-"):
            return Node("unary", self.take()[1], [self.unary()])
        return self.postfix()

    def postfix(self) -> Node:
        kind, value = self.take()
        if value == "(":
            node = self.ternary()
            self.take(")")
        elif value == "[":
            items = [self.ternary()]
            while self.peek() == ",":
                self.take()
                items.append(self.ternary())
            self.take("]")
            return Node("tuple", args=items)
        elif kind == "num":
            node = Node("value", float(value) if re.search(r"[.e]", value) else int(value))
        elif kind == "str":
            node = Node("value", re.sub(r"\\(.)", r"\1", value[1:-1]))
        elif kind == "name":
            node = self.call(value) if self.peek() == "(" else Node("name", value)
        else:
            raise PineError(f"unexpected {value!r}")
        while self.peek() == "[":
            self.take()
            node = Node("past", args=[node, self.ternary()])
            self.take("]")
        return node

    def call(self, name: str) -> Node:
        node = Node("call", name)
        self.take("(")
        while self.peek() != ")":
            following = self.tokens[self.at + 1][1] if self.at + 1 < len(self.tokens) else None
            if self.tokens[self.at][0] == "name" and following == "=":
                key = self.take()[1]
                self.take("=")
                node.named[key] = self.ternary()
            else:
                node.args.append(self.ternary())
            if self.peek() == ",":
                self.take()
        self.take(")")
        return node


@dataclass
class Line:
    kind: str
    names: tuple[str, ...] = ()
    expr: Node | None = None
    other: Node | None = None
    body: list[Line] = field(default_factory=list)
    orelse: list[Line] = field(default_factory=list)


def _block(lines: list[tuple[int, str]], at: int, indent: int) -> tuple[list[Line], int]:
    out: list[Line] = []
    while at < len(lines) and lines[at][0] >= indent:
        if lines[at][0] > indent:
            raise PineError(f"unexpected indent: {lines[at][1]!r}")
        code = lines[at][1]
        at += 1
        if code.startswith(("if ", "else if ")):
            chained = code.startswith("else ")
            test = _Expr(_tokens(code.split("if ", 1)[1])).whole()
            body, at = _block(lines, at, indent + 1)
            line = Line("if", expr=test, body=body)
            if chained:
                last = out[-1]
                while last.orelse:
                    last = last.orelse[0]
                last.orelse = [line]
            else:
                out.append(line)
            continue
        if m := re.fullmatch(r"for (\w+) = (.+) to (.+)", code):
            body, at = _block(lines, at, indent + 1)
            low, high = (_Expr(_tokens(m[i])).whole() for i in (2, 3))
            out.append(Line("for", (m[1],), low, high, body))
            continue
        if m := re.fullmatch(r"(\w+)\((.*)\) =>", code):
            params = tuple(p.split()[-1] for p in m[2].split(","))
            body, at = _block(lines, at, indent + 1)
            out.append(Line("def", (m[1], *params), body=body))
            continue
        out.append(_statement(code))
    if not out:
        raise PineError("an empty block")
    return out, at


def _statement(code: str) -> Line:
    if m := re.fullmatch(r"\[([\w, ]+)\] = (.+)", code):
        names = tuple(n.strip() for n in m[1].split(","))
        return Line("unpack", names, _Expr(_tokens(m[2])).whole())
    if m := re.fullmatch(r"(var )?(float|int|bool) (\w+) = (.+)", code):
        return Line("var" if m[1] else "let", (m[3],), _Expr(_tokens(m[4])).whole())
    if m := re.fullmatch(r"(\w+) (:=|\+=|\*=) (.+)", code):
        return Line(m[2], (m[1],), _Expr(_tokens(m[3])).whole())
    return Line("expr", expr=_Expr(_tokens(code)).whole())


# ---- running ------------------------------------------------------------------


@dataclass
class Trade:
    """Candle numbers of the fills, and the prices paid and got."""

    bought: int
    price: float
    sold: int | None = None
    got: float | None = None


class _Frame:
    """One call of a function (or the script): its own names and history."""

    def __init__(self) -> None:
        self.now: dict[str, Any] = {}
        self.past: list[dict[str, Any]] = []
        self.sites: dict[int, Any] = {}


def _isna(value: Any) -> bool:
    return isinstance(value, float) and math.isnan(value)


@dataclass
class Chart:
    """What the script asks of the chart."""

    unit: str = "isdaily"
    multiplier: int = 1
    standard: bool = True
    symbol_type: str = "stock"


class PineRun:
    """One run over ``bars``. ``series`` holds the script's own values at the
    close of every candle and ``trades`` what the test bought and sold."""

    def __init__(self, script: str, bars: pd.DataFrame, chart: Chart | None = None) -> None:
        if not script.startswith("//@version=6\n"):
            raise PineError("the first line is not //@version=6")
        self.lines, _ = _block(logical_lines(script), 0, 0)
        self.functions = {x.names[0]: x for x in self.lines if x.kind == "def"}
        self.data = {c: bars[c].to_numpy(dtype=float).tolist() for c in _PRICES if c in bars}
        self.n = len(bars)
        self.chart = chart or Chart()
        self.settings: dict[str, Any] = {}
        self.plots: dict[str, list[Any]] = {}
        self.trades: list[Trade] = []
        self.sizes: list[float] = []
        self.pending: str | None = None
        self.i = 0
        self.main = _Frame()
        for i in range(self.n):
            self.i = i
            self._fill()
            self.sizes.append(1.0 if self._open() else 0.0)
            self._body(self.lines, self.main)
            self.main.past.append(dict(self.main.now))

    def series(self, name: str) -> list[Any]:
        return [row[name] for row in self.main.past]

    # ---- the test account ------------------------------------------------------

    def _open(self) -> Trade | None:
        return self.trades[-1] if self.trades and self.trades[-1].sold is None else None

    def _fill(self) -> None:
        held, price = self._open(), self.data["open"][self.i]
        if self.pending == "buy" and held is None:
            self.trades.append(Trade(self.i, price))
        if self.pending == "sell" and held is not None:
            held.sold, held.got = self.i, price
        self.pending = None

    # ---- statements --------------------------------------------------------------

    def _body(self, lines: Sequence[Line], frame: _Frame) -> Any:
        result: Any = None
        for line in lines:
            result = self._line(line, frame)
        return result

    def _line(self, line: Line, frame: _Frame) -> Any:
        kind, now = line.kind, frame.now
        if kind == "def":
            return None
        if kind == "if":
            if self._truth(line.expr, frame):
                self._body(line.body, frame)
            elif line.orelse:
                self._line(line.orelse[0], frame)
            return None
        if kind == "for":
            low, high = self._eval(line.expr, frame), self._eval(line.other, frame)
            step = 1 if high >= low else -1  # Pine counts down when the end is lower
            for k in range(int(low), int(high) + step, step):
                now[line.names[0]] = k
                self._body(line.body, frame)
            return None
        if kind == "var":
            if not frame.past:
                now[line.names[0]] = self._eval(line.expr, frame)
            return None
        value = self._eval(line.expr, frame)
        if kind == "unpack":
            if not isinstance(value, list) or len(value) != len(line.names):
                raise PineError(f"{line.names} does not match what the call gives")
            now.update(zip(line.names, value, strict=True))
        elif kind == "let":
            now[line.names[0]] = value
        elif kind != "expr":
            name = line.names[0]
            if name not in now:
                raise PineError(f"{name} is set before it is declared")
            if kind == "+=":
                value = now[name] + value
            elif kind == "*=":
                value = now[name] * value
            now[name] = value
        return value

    # ---- expressions ---------------------------------------------------------------

    def _truth(self, node: Any, frame: _Frame) -> bool:
        value = self._eval(node, frame)
        if not isinstance(value, bool):
            raise PineError(f"a test that is not true or false: {value!r}")
        return value

    def _eval(self, node: Any, frame: _Frame) -> Any:
        kind = node.kind
        if kind == "value":
            return node.value
        if kind == "name":
            return self._name(node.value, frame)
        if kind == "tuple":
            return [self._eval(a, frame) for a in node.args]
        if kind == "pick":
            return self._eval(node.args[1 if self._truth(node.args[0], frame) else 2], frame)
        if kind == "unary":
            if node.value == "not":
                return not self._truth(node.args[0], frame)
            return -self._eval(node.args[0], frame)
        if kind == "op":
            return self._operate(node, frame)
        if kind == "past":
            return self._history(node, frame)
        return self._call(node, frame)

    def _operate(self, node: Node, frame: _Frame) -> Any:
        op, (left, right) = node.value, node.args
        if op == "and":
            return self._truth(left, frame) and self._truth(right, frame)
        if op == "or":
            return self._truth(left, frame) or self._truth(right, frame)
        a, b = self._eval(left, frame), self._eval(right, frame)
        if isinstance(a, bool) or isinstance(b, bool):
            raise PineError(f"{op} on a true or false")
        if op in ("<", "<=", ">", ">=", "==", "!="):
            if _isna(a) or _isna(b):
                return False
            return {
                "<": a < b,
                "<=": a <= b,
                ">": a > b,
                ">=": a >= b,
                "==": a == b,
                "!=": a != b,
            }[op]
        if op == "/":
            return a / b  # a zero raises: the scripts never divide by one
        return {"+": a + b, "-": a - b, "*": a * b}[op]

    def _name(self, name: str, frame: _Frame) -> Any:
        if name in frame.now:
            return frame.now[name]
        if name in self.main.now:
            return self.main.now[name]
        if name in self.data:
            return self.data[name][self.i]
        held = self._open()
        known: dict[str, Any] = {
            "na": NA,
            "true": True,
            "false": False,
            "bar_index": self.i,
            "barstate.isfirst": self.i == 0,
            "barstate.islast": self.i == self.n - 1,
            "chart.is_standard": self.chart.standard,
            "timeframe.multiplier": self.chart.multiplier,
            "syminfo.type": self.chart.symbol_type,
            "strategy.position_size": 1.0 if held else 0.0,
            "strategy.position_avg_price": held.price if held else NA,
        }
        if name in known:
            return known[name]
        if name.startswith("timeframe.is"):
            return name == f"timeframe.{self.chart.unit}"
        if name.startswith(("color.", "display.", "plot.style_", "strategy.")):
            return name
        raise PineError(f"unknown name {name!r}")

    def _history(self, node: Node, frame: _Frame) -> Any:
        source, back = node.args[0], int(self._eval(node.args[1], frame))
        if not 0 <= back <= 5000:
            raise PineError(f"looks back {back} candles")
        if source.kind == "name" and source.value in self.data:
            return self.data[source.value][self.i - back] if back <= self.i else NA
        if source.kind == "name" and source.value == "strategy.position_size":
            return self.sizes[self.i - back] if back <= self.i else NA
        if source.kind == "name":
            owner = frame if source.value in frame.now or frame.past else self.main
            if back == 0:
                return self._name(source.value, frame)
            return owner.past[-back].get(source.value, NA) if back <= len(owner.past) else NA
        kept = frame.sites.setdefault(id(node), [])
        kept.append(self._eval(source, frame))
        self._every_candle(kept, "a value with history")
        return kept[-1 - back] if back < len(kept) else NA

    def _every_candle(self, kept: Sequence[Any], what: str) -> None:
        if len(kept) != self.i + 1:
            raise PineError(f"{what} does not run on every candle")

    # ---- calls -----------------------------------------------------------------------

    def _call(self, node: Node, frame: _Frame) -> Any:
        name = node.value
        args = [self._eval(a, frame) for a in node.args]
        if name in self.functions:
            line = self.functions[name]
            inner = frame.sites.setdefault(id(node), _Frame())
            inner.now.update(zip(line.names[1:], args, strict=True))
            result = self._body(line.body, inner)
            inner.past.append(dict(inner.now))
            self._every_candle(inner.past, name)
            return result
        if name.startswith("ta.") or name == "math.sum":
            kept = frame.sites.setdefault(id(node), [])
            kept.append(args[0])
            self._every_candle(kept, name)
            return self._study(name, kept, args)
        if name in _PLAIN:
            return _PLAIN[name](*args)
        named = {k: self._eval(v, frame) for k, v in node.named.items()}
        return self._command(name, args, named)

    def _command(self, name: str, args: list[Any], named: dict[str, Any]) -> None:
        if name == "strategy":
            self.settings = named
        elif name == "runtime.error":
            raise PineError(args[0])
        elif name == "plot":
            self.plots.setdefault(args[1], []).append(args[0])
        elif name == "strategy.entry":
            self.pending = "buy"
        elif name == "strategy.close":
            self.pending = "sell"
        else:
            raise PineError(f"unknown function {name!r}")

    def _study(self, name: str, kept: list[Any], args: list[Any]) -> Any:
        if name == "ta.tr":
            high, low = self.data["high"][self.i], self.data["low"][self.i]
            if self.i == 0:
                return high - low if args[0] else NA
            before = self.data["close"][self.i - 1]
            return max(high - low, abs(high - before), abs(low - before))
        if name == "ta.barssince":
            for back, hit in enumerate(reversed(kept)):
                if hit:
                    return back
            return NA
        if name == "ta.cum":
            return math.fsum(kept)
        window = [v for v in kept[-args[1] :] if not _isna(v)]
        if len(window) < args[1]:
            return NA
        if name == "ta.sma":
            return math.fsum(window) / args[1]
        if name == "math.sum":
            return math.fsum(window)
        if name == "ta.highest":
            return max(window)
        if name == "ta.lowest":
            return min(window)
        raise PineError(f"unknown function {name!r}")


_PRICES = ("open", "high", "low", "close", "volume")


def _over_na(f: Callable[..., Any]) -> Callable[..., Any]:
    return lambda *a: NA if any(_isna(v) for v in a) else f(*a)


_PLAIN: Mapping[str, Callable[..., Any]] = {
    "na": _isna,
    "nz": lambda value, other=0: other if _isna(value) else value,
    "math.abs": _over_na(abs),
    "math.max": _over_na(max),
    "math.min": _over_na(min),
    "math.pow": _over_na(math.pow),
    "math.sqrt": _over_na(math.sqrt),
    "math.log": _over_na(math.log),
}
