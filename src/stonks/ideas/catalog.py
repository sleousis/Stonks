"""The built-in ideas (REQ-LEAD-IDEA-1): read from ``builtin.toml``.

An idea is one catalogued strategy with fixed params and the names it
trades, plus what a person needs to judge it: the hypothesis and the family
from the strategy's own card (P1), a named source and the market in which it
fails. Adding an idea is one table in the file, and nothing else changes.

An idea that trades US funds also has a European version (REQ-LEAD-IDEA-4)
with the funds of the file's ``[eu_funds]`` table, which an EU or UK retail
person may buy. :func:`offered_ideas` puts that version first for a person
whose jurisdiction is the EU or the UK.
"""

from __future__ import annotations

import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from functools import cache
from pathlib import Path
from typing import Any

from stonks.core.jurisdictions import rules_region
from stonks.strategies.base import AlphaFamily, strategy_metadata

#: The catalogue shipped with Stonks.
BUILTIN_FILE = Path(__file__).with_name("builtin.toml")


@dataclass(frozen=True)
class Idea:
    id: str
    title: str
    #: A strategy id from :func:`stonks.lab.catalog.strategy_catalog`.
    strategy: str
    hypothesis: str
    family: AlphaFamily
    source: str
    fails_in: str
    params: Mapping[str, Any] = field(default_factory=dict[str, Any])
    #: The names it trades. Exactly one of ``tickers`` and ``universe_id``.
    tickers: tuple[str, ...] = ()
    #: A stored universe (point in time, delisted names included, P14).
    universe_id: str | None = None
    #: The id of this idea's European version, when it trades US funds.
    eu_version: str | None = None
    #: On a European version: the id of the idea it was made from.
    version_of: str | None = None


@dataclass(frozen=True)
class EuFund:
    """The fund an EU retail person may buy in place of one US fund."""

    ticker: str
    isin: str
    name: str
    #: Where its exposure is not the same as the US fund's, in words.
    differs: str = ""


#: A ticker inside a param value, such as ``KO.US`` in ``KO.US:PEP.US``.
_TICKER = re.compile(r"[A-Z0-9]+\.[A-Z]+")
#: The file's tables that are not lists of names.
_NOT_LISTS = frozenset({"idea", "eu_funds"})


@cache
def builtin_ideas() -> tuple[Idea, ...]:
    """The shipped ideas, in file order (by family, never by result), each
    European version right after the idea it was made from."""
    return load_ideas(BUILTIN_FILE)


@cache
def eu_funds() -> dict[str, EuFund]:
    """The shipped swaps, US fund ticker to its European fund."""
    return _eu_funds(tomllib.loads(BUILTIN_FILE.read_text(encoding="utf-8")))


def offered_ideas(jurisdiction: str | None, ideas: tuple[Idea, ...] | None = None) -> list[Idea]:
    """``ideas`` (the shipped ones by default) in the order a person of
    ``jurisdiction`` is offered them: the European version first for the EU
    and the UK (Cyprus is EU), else the US one. ``None`` is a person with no
    jurisdiction set. Raises ``ValueError`` for an unknown jurisdiction."""
    eu_first = jurisdiction is not None and rules_region(jurisdiction) in ("eu", "uk")
    pool = builtin_ideas() if ideas is None else ideas
    by_id = {i.id: i for i in pool}
    out: list[Idea] = []
    for idea in pool:
        if idea.version_of is not None and idea.version_of in by_id:
            continue  # placed beside its original
        twin = by_id.get(idea.eu_version) if idea.eu_version else None
        if twin is None:
            out.append(idea)
        else:
            out.extend((twin, idea) if eu_first else (idea, twin))
    return out


def _eu_funds(raw: Mapping[str, Any]) -> dict[str, EuFund]:
    return {
        str(us): EuFund(
            ticker=str(body["ticker"]),
            isin=str(body["isin"]),
            name=str(body["name"]),
            differs=str(body.get("differs", "")),
        )
        for us, body in dict(raw.get("eu_funds", {})).items()
    }


def load_ideas(path: Path) -> tuple[Idea, ...]:
    """The ideas of a catalogue file. Raises ``ValueError`` on a bad entry."""
    from stonks.lab.catalog import strategy_catalog

    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    lists: dict[str, list[str]] = {
        name: list(body.get("tickers", []))
        for name, body in raw.items()
        if name not in _NOT_LISTS and isinstance(body, dict)
    }
    swaps = _eu_funds(raw)
    catalog = strategy_catalog()
    ideas: list[Idea] = []
    seen: set[str] = set()
    for entry in raw.get("idea", []):
        idea_id = str(entry.get("id", ""))
        if not idea_id or idea_id in seen:
            raise ValueError(f"idea id {idea_id!r} is missing or used twice")
        seen.add(idea_id)
        cls = catalog.get(str(entry.get("strategy", "")))
        if cls is None:
            raise ValueError(f"idea {idea_id}: unknown strategy {entry.get('strategy')!r}")
        tickers = list(entry.get("tickers", []))
        if "universe" in entry:
            if entry["universe"] not in lists:
                raise ValueError(f"idea {idea_id}: unknown list {entry['universe']!r}")
            tickers = lists[entry["universe"]]
        universe_id = entry.get("universe_id")
        if bool(tickers) == bool(universe_id):
            raise ValueError(f"idea {idea_id}: give tickers, universe or universe_id, one only")
        card = strategy_metadata(cls)
        idea = Idea(
            id=idea_id,
            title=str(entry["title"]),
            strategy=str(entry["strategy"]),
            hypothesis=str(entry.get("hypothesis") or card.hypothesis),
            family=card.alpha_family,
            source=str(entry["source"]),
            fails_in=str(entry["fails_in"]),
            params=dict(entry.get("params", {})),
            tickers=tuple(tickers),
            universe_id=universe_id,
        )
        twin = _eu_version(idea, cls, swaps)
        if twin is None:
            ideas.append(idea)
            continue
        if twin.id in seen:
            raise ValueError(f"idea id {twin.id!r} is used twice")
        seen.add(twin.id)
        ideas.extend((replace(idea, eu_version=twin.id), twin))
    return tuple(ideas)


def _eu_version(idea: Idea, cls: type[Any], swaps: Mapping[str, EuFund]) -> Idea | None:
    """``idea`` with every US fund swapped for its European fund, or None
    when the names it trades hold none. The strategy's own defaults that
    name a US fund (``dual_momentum``'s four funds) are then set
    explicitly. Raises ``ValueError`` when it also trades a US fund with no
    swap."""
    if not (set(idea.tickers) | _param_names(idea.params)) & set(swaps):
        return None
    defaults = {
        s.name: s.default
        for s in cls.parameter_spec()
        if s.name not in idea.params and _names(s.default) & set(swaps)
    }
    params = {**dict(idea.params), **defaults}
    names = set(idea.tickers) | _param_names(params)
    missing = sorted(n for n in names if n.endswith(".US") and n not in swaps)
    if missing:
        raise ValueError(f"idea {idea.id}: no European fund for {', '.join(missing)}")
    return replace(
        idea,
        id=f"{idea.id}_eu",
        title=f"{idea.title}, with European funds",
        params={k: _swap(v, swaps) for k, v in params.items()},
        tickers=tuple(_swap(t, swaps) for t in idea.tickers),
        version_of=idea.id,
    )


def _param_names(params: Mapping[str, Any]) -> set[str]:
    return {n for v in params.values() for n in _names(v)}


def _names(value: Any) -> set[str]:
    items = value if isinstance(value, list | tuple) else [value]
    return {n for item in items if isinstance(item, str) for n in _TICKER.findall(item)}


def _swap(value: Any, swaps: Mapping[str, EuFund]) -> Any:
    if isinstance(value, list | tuple):
        return [_swap(v, swaps) for v in value]
    if isinstance(value, str):
        return _TICKER.sub(lambda m: swaps[m[0]].ticker if m[0] in swaps else m[0], value)
    return value
