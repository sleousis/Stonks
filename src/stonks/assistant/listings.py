"""Which listing a ticker means (CHAT-TOOL-21).

A name often trades in several places: on another exchange, as another
share class or as an ADR. When a resolver result (``search_instruments``)
shows several listings of one company and the model then names one of them,
the chat never lets the model pick by the vendor's order: the server asks
the person with chips, one per listing (CHAT-TOOL-6).

Listings belong to one company when they share the code before the dot
(``SHEL.LSE`` and ``SHEL.US``), or a name once share-class and legal-form
words are left out (``Shell plc`` and ``Shell plc ADR``, ``Alphabet Inc
Class A`` and ``Class C``).
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

#: Words that tell listings of one company apart, never the company.
_NOISE = frozenset(
    {
        "adr",
        "ads",
        "gdr",
        "class",
        "cl",
        "a",
        "b",
        "c",
        "plc",
        "inc",
        "ltd",
        "limited",
        "corp",
        "corporation",
        "co",
        "company",
        "sa",
        "ag",
        "nv",
        "se",
        "spa",
        "the",
        "ordinary",
        "shares",
        "share",
        "common",
        "stock",
        "registered",
        "pref",
        "preferred",
    }
)
_WORD = re.compile(r"[a-z0-9]+")
#: A listing id as people type it: ``SHEL.LSE``, ``BRK-B.US``.
_TICKER = re.compile(r"(?<![A-Z0-9.\-])[A-Z0-9][A-Z0-9\-]{0,14}\.[A-Z]{1,8}(?![A-Z0-9])")
#: Most chips one question shows (CHAT-TOOL-6 shows up to 8).
MAX_CHOICES = 8
#: The arguments that name a listing.
TICKER_ARGUMENTS = ("ticker", "tickers")


def listings_in(result: Any) -> list[dict[str, Any]]:
    """The listings in a resolver result: dicts with an ``id`` and a ``name``."""
    items: Any = result.get("items") if isinstance(result, Mapping) else result
    if not isinstance(items, list):
        return []
    out: list[dict[str, Any]] = []
    for item in items:  # pyright: ignore[reportUnknownVariableType]
        if isinstance(item, Mapping) and isinstance(item.get("id"), str):
            out.append(dict(item))  # pyright: ignore[reportUnknownArgumentType]
    return out


def _base(listing_id: str) -> str:
    return listing_id.upper().split(".", 1)[0]


def _name_key(name: Any) -> str:
    words = [w for w in _WORD.findall(str(name or "").lower()) if w not in _NOISE]
    return " ".join(words)


def group_of(listing_id: str, listings: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Every listing of the same company as ``listing_id``, ``listing_id``
    included, in the order the resolver gave. Empty when it is not there."""
    wanted = listing_id.upper()
    by_id = {str(item["id"]).upper(): dict(item) for item in listings}
    if wanted not in by_id:
        return []
    group = {wanted}
    changed = True
    while changed:
        changed = False
        bases = {_base(i) for i in group}
        names = {_name_key(by_id[i].get("name")) for i in group} - {""}
        for other, item in by_id.items():
            if other in group:
                continue
            if _base(other) in bases or (_name_key(item.get("name")) in names):
                group.add(other)
                changed = True
    return [item for key, item in by_id.items() if key in group]


def chosen_in(texts: Iterable[str]) -> set[str]:
    """Listing ids the person named or picked in ``texts``."""
    found: set[str] = set()
    for text in texts:
        found.update(_TICKER.findall(text.upper()))
    return found


def named(arguments: Mapping[str, Any]) -> list[tuple[str, int | None, str]]:
    """``(argument, index, listing id)`` for every listing a call names."""
    out: list[tuple[str, int | None, str]] = []
    single = arguments.get("ticker")
    if isinstance(single, str) and single.strip():
        out.append(("ticker", None, single.strip().upper()))
    many = arguments.get("tickers")
    if isinstance(many, list):
        for i, value in enumerate(many):  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]
            if isinstance(value, str) and value.strip():
                out.append(("tickers", i, value.strip().upper()))
    return out


def ambiguous(
    arguments: Mapping[str, Any],
    listings: Sequence[Mapping[str, Any]],
    chosen: set[str],
) -> tuple[str, int | None, list[dict[str, Any]]] | None:
    """The first listing a call names that has siblings the person did not
    choose between: ``(argument, index, the company's listings)``."""
    for argument, index, listing_id in named(arguments):
        if listing_id in chosen:
            continue
        group = group_of(listing_id, listings)
        if len(group) > 1 and not any(str(g["id"]).upper() in chosen for g in group):
            return argument, index, group
    return None


def company(group: Sequence[Mapping[str, Any]]) -> str:
    """The company's name as the first listing gives it."""
    return next((str(g["name"]) for g in group if g.get("name")), str(group[0]["id"]))


def question(group: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """The ask_user arguments for the chips: one per listing, the company's
    name in the prompt, the exchange and currency under each id."""
    choices: list[dict[str, str]] = []
    for g in group[:MAX_CHOICES]:
        detail = ", ".join(str(g[k]) for k in ("name", "exchange", "currency") if g.get(k))
        choice = {"id": str(g["id"]), "label": str(g["id"])}
        if detail:
            choice["detail"] = detail
        choices.append(choice)
    return {
        "prompt": f"{company(group)} trades in more than one place. Which listing do you mean?",
        "kind": "choices",
        "choices": choices,
    }


def with_choice(
    arguments: Mapping[str, Any], argument: str, index: int | None, listing_id: str
) -> dict[str, Any]:
    """The call's arguments with the listing the person picked."""
    out = dict(arguments)
    if argument == "tickers" and index is not None and isinstance(out.get("tickers"), list):
        values = list(out["tickers"])  # pyright: ignore[reportUnknownArgumentType]
        if 0 <= index < len(values):
            values[index] = listing_id
        out["tickers"] = values
    else:
        out["ticker"] = listing_id
    return out
