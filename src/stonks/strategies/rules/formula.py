"""A typed formula worked out on bar windows (REQ-FLOW-BLOCK-2).

The factor library runs a formula as SQL over a whole panel
(:mod:`stonks.factors.sql`). A rule asks for one name at one decision, from
the window of bars that decision may read, adjusted as of its last bar. This
module works the same tree out on such windows with numpy, by the library's
rules: a rolling operator needs a full window, a division by zero and the log
of a number that is not positive are unknown, and an unknown input gives an
unknown result.

Many windows go in at once, one per row, and every row is worked out on its
own, so a window alone and among hundreds gives the same number bit for bit.

Operators that compare names with each other are refused here: a Score does
that (REQ-FLOW-BLOCK-3).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from functools import lru_cache

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

from stonks.factors.expression import (
    Call,
    Const,
    ExpressionError,
    Field,
    Node,
    lookback,
    parse_factor,
)

__all__ = ["CROSS_MESSAGE", "bars_needed", "fields_of", "formula_node", "formula_values"]

#: Bars before the decision a formula in a rule may read.
MAX_LOOKBACK = 1000

CROSS_MESSAGE = (
    "a formula in a strategy works on one stock at a time; to compare stocks with each other, "
    "connect it to a Score"
)

_SCALARS: dict[str, Callable[..., np.ndarray]] = {
    "Add": np.add,
    "Sub": np.subtract,
    "Mul": np.multiply,
    "Neg": np.negative,
    "Abs": np.abs,
    "Sign": np.sign,
    "Greater": np.maximum,
    "Less": np.minimum,
}
_COMPARES: dict[str, Callable[..., np.ndarray]] = {
    "Gt": np.greater,
    "Ge": np.greater_equal,
    "Lt": np.less,
    "Le": np.less_equal,
    "Eq": np.equal,
    "Ne": np.not_equal,
}


@lru_cache(maxsize=512)
def formula_node(text: str) -> Node:
    """The checked tree of ``text``, or the factor library's own
    :class:`~stonks.factors.expression.ExpressionError`."""
    node = parse_factor(text)
    if _crosses(node):
        raise ExpressionError(CROSS_MESSAGE)
    if not fields_of(node):
        raise ExpressionError("the formula reads no prices; use a field such as $close")
    if lookback(node) > MAX_LOOKBACK:
        raise ExpressionError(
            f"the formula looks back over {lookback(node)} bars, at most {MAX_LOOKBACK}"
        )
    return node


def _crosses(node: Node) -> bool:
    return isinstance(node, Call) and (
        node.spec.kind == "cross" or any(_crosses(a) for a in node.series)
    )


def fields_of(node: Node) -> tuple[str, ...]:
    """The bar columns the formula reads."""
    if isinstance(node, Field):
        return (node.name,)
    if isinstance(node, Const):
        return ()
    return tuple(sorted({f for a in node.series for f in fields_of(a)}))


def bars_needed(text: str) -> int:
    """Bars for the value on the last one."""
    return lookback(formula_node(text)) + 1


def formula_values(text: str, columns: Mapping[str, np.ndarray], last: int = 2) -> np.ndarray:
    """The formula on the ``last`` bars of every window: ``columns`` holds
    ``(windows, bars)`` arrays, the result is ``(windows, last)``."""
    with np.errstate(all="ignore"):
        out = _work(formula_node(text), columns, last)
    return np.where(np.isfinite(out), out, np.nan)


def _work(node: Node, columns: Mapping[str, np.ndarray], m: int) -> np.ndarray:
    if isinstance(node, Const):
        rows = next(iter(columns.values())).shape[0]
        return np.full((rows, m), node.value)
    if isinstance(node, Field):
        return _tail(columns[node.name], m)
    if node.spec.kind == "rolling":
        return _rolling(node, columns, m)
    return _scalar(node.op, [_work(a, columns, m) for a in node.series])


def _tail(values: np.ndarray, m: int) -> np.ndarray:
    """The last ``m`` bars of every window, unknown above its first."""
    have = values.shape[1]
    if have >= m:
        return values[:, have - m :]
    return np.concatenate([np.full((values.shape[0], m - have), np.nan), values], axis=1)


def _known(value: np.ndarray, *inputs: np.ndarray) -> np.ndarray:
    unknown = np.zeros(value.shape, dtype=bool)
    for given in inputs:
        unknown |= np.isnan(given)
    return np.where(unknown, np.nan, value)


def _scalar(op: str, a: list[np.ndarray]) -> np.ndarray:
    if op in _SCALARS:
        return _known(_SCALARS[op](*a), *a)
    if op in _COMPARES:
        return _known(_COMPARES[op](*a).astype(float), *a)
    x = a[0]
    if op == "Div":
        return np.where(a[1] == 0, np.nan, x / a[1])
    if op == "Log":
        return np.where(x > 0, np.log(np.where(x > 0, x, 1.0)), np.nan)
    if op in ("And", "Or"):
        # as SQL: a side that settles it alone does so beside an unknown one
        settles = 0.0 if op == "And" else 1.0
        sides = [np.where(np.isnan(v), np.nan, (v != 0).astype(float)) for v in a]
        settled = (sides[0] == settles) | (sides[1] == settles)
        return np.where(settled, settles, _known(np.full(x.shape, 1.0 - settles), *sides))
    if op == "If":
        return np.where(np.isnan(x), np.nan, np.where(x != 0, a[1], a[2]))
    if op == "Mask":
        return np.where(np.isnan(a[1]) | (a[1] == 0), np.nan, x)
    raise AssertionError(f"no rule for {op}")  # pragma: no cover


def _rolling(node: Call, columns: Mapping[str, np.ndarray], m: int) -> np.ndarray:
    n = int(node.params[0])
    if node.op == "Ref":
        return _work(node.series[0], columns, m + n)[:, :m]
    if node.op == "Delta":
        x = _work(node.series[0], columns, m + n)
        return x[:, n:] - x[:, :m]
    parts = [_laid(_work(a, columns, m + n - 1), n) for a in node.series]
    x = parts[0]
    known = ~np.isnan(sum(parts[1:], start=x)).any(axis=1)
    out = np.full(len(x), np.nan)
    if known.any():
        out[known] = _reduce(node, [p[known] for p in parts], n)
    return out.reshape(-1, m)


def _laid(values: np.ndarray, n: int) -> np.ndarray:
    """Every run of ``n`` bars, one per row, each row next to each other in
    memory, so a sum adds the same numbers in the same order however many
    rows there are."""
    return np.ascontiguousarray(sliding_window_view(values, n, axis=1).reshape(-1, n))


def _reduce(node: Call, parts: list[np.ndarray], n: int) -> np.ndarray:
    op, x = node.op, parts[0]
    last = x[:, -1]
    if op == "Mean":
        return x.mean(axis=1)
    if op == "Sum":
        return x.sum(axis=1)
    if op == "Std":
        return x.std(axis=1, ddof=1)
    if op == "Min":
        return x.min(axis=1)
    if op == "Max":
        return x.max(axis=1)
    if op == "Quantile":
        return np.quantile(x, node.params[1], axis=1)
    if op == "Rank":
        below = (x < last[:, None]).sum(axis=1)
        upto = (x <= last[:, None]).sum(axis=1)
        return (below + upto + 1) / (2.0 * n)
    if op in ("IdxMax", "IdxMin"):
        return (x.argmax(axis=1) if op == "IdxMax" else x.argmin(axis=1)) + 1.0
    if op == "Corr":
        return _corr(x, parts[1])
    # a straight line fitted to the window
    t = np.arange(n, dtype=float) - (n - 1) / 2.0
    centred = x - x.mean(axis=1)[:, None]
    slope = (centred * t).sum(axis=1) / (t * t).sum()
    if op == "Slope":
        return slope
    if op == "Resi":
        return centred[:, -1] - slope * t[-1]
    if op == "Rsquare":
        total = (centred * centred).sum(axis=1)
        flat = x.max(axis=1) == x.min(axis=1)
        fitted = slope * slope * (t * t).sum()
        return np.where(flat, np.nan, fitted / np.where(flat, 1.0, total))
    raise AssertionError(f"no rule for {op}")  # pragma: no cover


def _corr(x: np.ndarray, y: np.ndarray) -> np.ndarray:
    flat = (x.max(axis=1) == x.min(axis=1)) | (y.max(axis=1) == y.min(axis=1))
    a, b = x - x.mean(axis=1)[:, None], y - y.mean(axis=1)[:, None]
    under = np.sqrt((a * a).sum(axis=1) * (b * b).sum(axis=1))
    return np.where(flat, np.nan, (a * b).sum(axis=1) / np.where(flat, 1.0, under))
