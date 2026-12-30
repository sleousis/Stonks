"""Which instruments a tool call may name (CHAT-SAFE-35).

A model asked about a company often writes the ticker from memory. A ticker
that is wrong, or that belongs to another company, then gives a true price of
the wrong thing. So a call runs only when every instrument in it was named by
the person, picked by them, or read from a Stonks result in the chat. For
anything else the model looks it up first, or asks.

``draft_order`` keeps its own, stricter rule (CHAT-SAFE-4): there only a
search result or an @ chip counts.

Pure functions only: no tool, store or model call.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Mapping
from typing import Any

from stonks.assistant import catalog

#: Arguments that name instruments, at any depth. ``universe`` and ``own`` are
#: lists of ids, and as plain text they name something else (a stored universe).
ARGUMENTS: frozenset[str] = frozenset(
    {
        "ticker",
        "tickers",
        "symbol",
        "symbols",
        "instrument_id",
        "instrument_ids",
        "underlying",
        "underlyings",
        "universe",
        "own",
        "benchmark",
    }
)
_LISTS: frozenset[str] = frozenset({"universe", "own"})
#: Text whose words may be ids: a CSV of a universe.
TEXT_ARGUMENTS: frozenset[str] = frozenset({"csv"})
#: The words ``benchmark`` takes besides an id, and the one Stonks uses itself.
BENCHMARK_WORDS: frozenset[str] = frozenset({"AUTO", "EW", "NONE", "SPY.US"})
#: Arguments that are the lookup: they take part of a ticker to search for.
LOOKUPS: frozenset[tuple[str, str]] = frozenset({("get_universe_history", "ticker")})
#: Free words to search for, in any tool. A guessed id there is looked up, not used.
SEARCH_WORDS: frozenset[str] = frozenset({"q", "query", "search"})
#: Result fields people write in: their words name no instrument.
_PROSE: frozenset[str] = frozenset(
    {"name", "title", "label", "note", "notes", "text", "summary", "description", "reason"}
)
#: An id on its own: ``SHEL.LSE``, ``BRK-B.US``, ``KO.F``.
_ID = re.compile(r"[A-Z0-9][A-Z0-9\-]{0,14}\.[A-Z]{1,8}")
#: The same in a sentence, in any case.
_SAID_ID = re.compile(rf"(?<![\w.\-]){_ID.pattern}(?![\w\-])", re.I)
#: A code without its exchange: capitals (``NVDA``), or any case after a "$".
#: One letter counts only after a "$": "I" and "A" are words.
_SAID_CODE = re.compile(
    r"(?<![\w.\-$])(?=[A-Z0-9\-]*[A-Z])[A-Z0-9][A-Z0-9\-]{1,14}(?![\w\-]|\.\w)"
    r"|(?<=\$)[A-Za-z][A-Za-z0-9\-]{0,14}(?![\w\-]|\.\w)"
)
#: Most ids one refusal names.
MOST_NAMED = 5


def named(tool: str, arguments: Mapping[str, Any]) -> list[str]:
    """Every instrument the call names, upper case, once each and in order."""
    kept = {
        k: v for k, v in arguments.items() if k not in SEARCH_WORDS and (tool, k) not in LOOKUPS
    }
    return list(dict.fromkeys(_named(kept)))


def _named(item: Any, *, key: str | None = None, listed: bool = False) -> Iterator[str]:
    if isinstance(item, Mapping):
        for name, value in item.items():  # pyright: ignore[reportUnknownVariableType]
            name = str(name)  # pyright: ignore[reportUnknownArgumentType]
            if _ID.fullmatch(name):  # {"AAPL.US": 0.3}
                yield name
            yield from _named(value, key=name)
    elif isinstance(item, list | tuple):
        for value in item:  # pyright: ignore[reportUnknownVariableType]
            yield from _named(value, key=key, listed=True)
    elif isinstance(item, str):
        if key in TEXT_ARGUMENTS:
            yield from (m.upper() for m in _SAID_ID.findall(item))
        elif key in ARGUMENTS and (listed or key not in _LISTS):
            parts = (p.strip().upper() for p in item.split(","))
            yield from (p for p in parts if p and not (key == "benchmark" and p in BENCHMARK_WORDS))
        elif _ID.fullmatch(item.strip()):  # {"pair": ["KO.US", "PEP.US"]}
            yield item.strip()


def said(texts: Iterable[str]) -> set[str]:
    """The ids and bare codes the person wrote, upper case."""
    found: set[str] = set()
    for text in texts:
        found.update(m.upper() for m in _SAID_ID.findall(text))
        found.update(m.upper() for m in _SAID_CODE.findall(text))
    return found


def held(tool: str, arguments: Mapping[str, Any], result: Any) -> set[str]:
    """The instruments a tool result gives, upper case. What the call itself
    named is left out: a result that only repeats the question proves nothing.
    Text from outside Stonks and the chat's own tools give none."""
    if catalog.is_external(tool) or tool in catalog.META_TOOLS:
        return set()
    if tool in catalog.RESOLVERS:
        return catalog.instrument_ids(result)
    return _held(result) - set(_named(arguments))


def _held(result: Any) -> set[str]:
    found: set[str] = set()
    stack: list[tuple[str, Any]] = [("", result)]
    while stack:
        key, item = stack.pop()
        if isinstance(item, Mapping):
            for name, value in item.items():  # pyright: ignore[reportUnknownVariableType]
                name = str(name)  # pyright: ignore[reportUnknownArgumentType]
                if _ID.fullmatch(name):
                    found.add(name)
                if name not in _PROSE:
                    stack.append((name, value))
        elif isinstance(item, list | tuple):
            stack.extend((key, value) for value in item)  # pyright: ignore[reportUnknownVariableType]
        elif isinstance(item, str) and (key == "ticker" or _ID.fullmatch(item.strip())):
            found.add(item.strip().upper())
    return found


def unknown(
    wanted: Iterable[str],
    given: set[str],
    answers: Iterable[tuple[str, Mapping[str, Any], Any]],
) -> list[str]:
    """The ids of ``wanted`` nobody gave. ``given``: what the person wrote or
    picked. ``answers``: ``(tool, its arguments, its stored answer)`` of the
    chat, read only until every id is found."""
    left = _missing(wanted, given)
    for tool, arguments, answer in answers:
        if not left:
            break
        if isinstance(answer, Mapping) and answer.get("ok"):  # pyright: ignore[reportUnknownMemberType]
            found = held(tool, arguments, answer.get("result"))  # pyright: ignore[reportUnknownMemberType]
            picks = answer.get("chosenListings")  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
            if isinstance(picks, list):
                found |= {str(p).upper() for p in picks}  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]
            left = _missing(left, found)
    return left


def _missing(wanted: Iterable[str], known: set[str]) -> list[str]:
    """What ``known`` does not hold, by the whole id or by its code without
    the exchange (the person wrote "NVDA")."""
    return [w for w in wanted if w not in known and w.partition(".")[0] not in known]


#: How the refusal ends. The chat's tool row says it in fewer words.
_HOW = (
    "neither the person nor a Stonks result in this chat gave it. Look the instrument up with"
    " search_instruments and use the id it returns, or ask the person which one they mean."
)


def refusal(ids: list[str]) -> str:
    more = f" and {len(ids) - MOST_NAMED} more" if len(ids) > MOST_NAMED else ""
    return f"Not run: {', '.join(ids[:MOST_NAMED])}{more}: {_HOW}"


def is_refusal(sentence: str) -> bool:
    return sentence.endswith(_HOW)


__all__ = [
    "ARGUMENTS",
    "LOOKUPS",
    "SEARCH_WORDS",
    "held",
    "is_refusal",
    "named",
    "refusal",
    "said",
    "unknown",
]
