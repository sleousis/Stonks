"""The factor registry (roadmap 22.2): every factor the library defines,
discovered from the modules of :mod:`stonks.factors.library`.

Each public module there has a ``factors()`` function returning its
:class:`~stonks.factors.base.Factor` objects. Adding a set of factors is one
new module; no list is edited. Ids are unique across the library.

:func:`resolve_factor` also accepts a formula typed by a person, which
becomes an unnamed :class:`~stonks.factors.base.ExpressionFactor`, and the
frozen text of a saved ranking system (:mod:`stonks.factors.ranking_ref`).
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from functools import cache
from typing import Any, cast

import stonks.factors.library as _library
from stonks.core.discovery import public_modules
from stonks.factors.base import ExpressionFactor, Factor

__all__ = [
    "FROZEN_PREFIX",
    "RANKING_PREFIX",
    "factor_catalog",
    "factor_sets",
    "get_factor",
    "resolve_factor",
    "resolve_factors",
    "split_top_level",
]

#: The start of a saved ranking system's id.
RANKING_PREFIX = "rks_"
#: The start of a ranking system written out whole; the JSON object follows.
FROZEN_PREFIX = "ranking:"


@cache
def _library_modules() -> tuple[tuple[str, tuple[Factor, ...]], ...]:
    """``(module name, factors)`` for every library module, in module order."""
    out: list[tuple[str, tuple[Factor, ...]]] = []
    seen: set[str] = set()
    for module in public_modules(_library, skip=()):
        make: Any = getattr(module, "factors", None)
        if not callable(make):
            continue
        made: list[Any] = list(cast(Any, make)())
        for factor in made:
            if not isinstance(factor, Factor):
                raise TypeError(f"{module.__name__}.factors() returned {factor!r}")
            if factor.id in seen:
                raise ValueError(f"factor id {factor.id!r} is defined twice")
            seen.add(factor.id)
        out.append((module.__name__.rsplit(".", 1)[-1], tuple(made)))
    return tuple(out)


@cache
def _discover() -> dict[str, Factor]:
    found = {f.id: f for _, made in _library_modules() for f in made}
    return dict(sorted(found.items(), key=lambda kv: (kv[1].family, kv[0])))


def factor_sets() -> dict[str, list[str]]:
    """``set name -> factor ids``: one set per library module (``alpha158``,
    ``classic``, ``fundamentals``), ids in the module's order."""
    return {name: [f.id for f in made] for name, made in _library_modules()}


def split_top_level(text: str) -> list[str]:
    """``text`` split on commas outside parentheses, so a formula such as
    ``Ref($close, 5)`` stays whole. A ranking system written out whole
    stays whole too, commas and all."""
    parts, depth, current = [], 0, []
    at = 0
    while at < len(text):
        if text.startswith(FROZEN_PREFIX + "{", at):
            end = _object_end(text, at + len(FROZEN_PREFIX))
            current.append(text[at:end])
            at = end
            continue
        ch = text[at]
        at += 1
        if ch == "," and depth == 0:
            parts.append("".join(current))
            current = []
            continue
        depth += {"(": 1, ")": -1}.get(ch, 0)
        current.append(ch)
    parts.append("".join(current))
    return [p.strip() for p in parts if p.strip()]


def _object_end(text: str, start: int) -> int:
    """Where the JSON object that starts at ``start`` ends; the end of the
    text when it is broken."""
    try:
        return json.JSONDecoder().raw_decode(text, start)[1]
    except (ValueError, RecursionError):
        return len(text)


def resolve_factors(
    spec: str | Sequence[str], resolve: Callable[[str], Factor] | None = None
) -> list[Factor]:
    """Factors named by ``spec``: comma-separated (or a list of) set names,
    library ids, formulas and ranking systems, in order, without repeats.
    ``resolve`` reads one of them (default :func:`resolve_factor`)."""
    parts = split_top_level(spec) if isinstance(spec, str) else list(spec)
    sets = factor_sets()
    out: dict[str, Factor] = {}
    for part in (p.strip() for p in parts):
        if not part:
            continue
        if part in sets:
            for fid in sets[part]:
                out.setdefault(fid, get_factor(fid))
            continue
        factor = (resolve or resolve_factor)(part)
        out.setdefault(factor.id, factor)
    if not out:
        raise ValueError("name at least one factor, factor set or formula")
    return list(out.values())


def factor_catalog() -> dict[str, Factor]:
    """``id -> factor`` for the whole library, grouped by family."""
    return dict(_discover())


def get_factor(factor_id: str) -> Factor:
    """The library factor ``factor_id``; ``ValueError`` when unknown."""
    catalog = _discover()
    if factor_id not in catalog:
        raise ValueError(f"unknown factor {factor_id!r}; see the factor catalog")
    return catalog[factor_id]


def resolve_factor(text: str) -> Factor:
    """A library factor by id, a ranking system written out whole
    (``ValueError`` when it is broken), else ``text`` parsed as a formula
    (:class:`~stonks.factors.expression.ExpressionError` when it is neither)."""
    name = text.strip()
    catalog = _discover()
    if name in catalog:
        return catalog[name]
    if name.startswith(FROZEN_PREFIX):
        from stonks.factors.ranking_ref import FrozenRanking

        found = FrozenRanking.read(name)
        assert found is not None  # the prefix was just checked
        return found.factor()
    if name.startswith(RANKING_PREFIX):
        raise ValueError(
            f"{name!r} is a saved ranking system. It belongs to a person, so it can only be "
            "read where Stonks knows who is asking"
        )
    return ExpressionFactor.adhoc(name)
