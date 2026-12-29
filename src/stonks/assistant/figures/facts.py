"""The figures a turn's tool results hold, each with what it is about
(CHAT-GRND-1): its field, measure, unit, sign, ticker or named row, day and
currency. Nothing here reads the answer.

The walk knows no tool by name. It reads the shapes Stonks answers with:
rows with a ``ticker`` or a ``name``, a ``value`` beside the metric it is a
value of, days on a row, and objects keyed by ticker.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime
from typing import Any

from stonks.assistant.figures import measures
from stonks.assistant.figures.dates import read_days
from stonks.assistant.grounding import NumberMention, extract_numbers
from stonks.ingest.quality_config import QUARANTINE_REASONS

#: Keys whose value says when a row's figures were true.
AS_OF_KEYS: tuple[str, ...] = (
    "as_of",
    "asOf",
    "timestamp",
    "date",
    "day",
    "price_date",
    "priced_at",
    "last_price_at",
    "updated_at",
    "known_at",
    "last_sync_at",
    "time",
    "ts",
    "period_end",
)
#: The keys among them that name the day of the row itself.
DAY_KEYS: frozenset[str] = frozenset({"timestamp", "date", "day", "time", "ts", "period_end"})
#: Keys of a price row (a bar or a quote).
PRICE_KEYS: tuple[str, ...] = ("close", "price", "last")
#: Flags that say a list holds only part of the rows.
PARTIAL_FLAGS: tuple[str, ...] = ("truncated", "has_more", "next_offset", "next_cursor")
#: Sync statuses that mean the last sync failed.
SYNC_FAILED = ("failed", "error")
#: Keys that say what the ``value`` beside them is a value of.
HINT_KEYS: tuple[str, ...] = (
    "metric",
    "measure",
    "factor_id",
    "factor",
    "indicator",
    "stat",
    "method",
    "kind",
    "name",
    "label",
    "key",
)
#: Keys that say nothing about their value on their own.
BARE_KEYS: frozenset[str] = frozenset(
    {"value", "v", "y", "amount", "pct", "percent", "share", "score", "number", "count", "result"}
)
#: Keys that name an instrument, and keys that name another kind of row.
TICKER_KEYS: tuple[str, ...] = ("ticker", "symbol", "instrument_id", "underlying")
ROW_KEYS: tuple[str, ...] = (
    "portfolio_id",
    "strategy_id",
    "id",
    "key",
    "portfolio_name",
    "strategy_name",
    "name",
    "label",
)
OPTION_TYPES = ("call", "put")
#: ``AAPL.US``, ``SHEL.LSE``, ``GSPC.INDX``.
TICKER = re.compile(r"[A-Z0-9][A-Z0-9-]{0,11}\.[A-Z]{2,6}")
_NUMERIC = re.compile(r"\(?[-+−]?\s?[$€£]?\s?[\d.,\u00a0\u202f]+\s?%?\)?(?:\s?[A-Z]{3})?")

#: What a figure can be about: ``("ticker", "AAPL.US")``, or a named row such
#: as ``("list_portfolios.items", "pf_live")``. Two of one kind are different
#: things, two of different kinds say nothing about each other.
Entity = tuple[str, str]
TICKER_KIND = "ticker"


@dataclass(frozen=True)
class ToolData:
    """One tool call of the turn as the model saw it."""

    #: Empty for a file: it has no tool card.
    tool_call_id: str
    tool: str
    arguments: Mapping[str, Any]
    #: The tool row's content, parsed (``{"ok": true, "result": ...}``).
    result: Any
    #: The name of the attached file these figures come from, if they do.
    file: str | None = None


@dataclass(frozen=True, slots=True)
class Fact:
    """One number of the turn's data."""

    #: With its sign. A number read from words has none (``worded``).
    value: float
    #: The tool call's place in the turn, below 0 for the person's own words.
    tool: int
    as_of: int | None = None
    mode: str | None = None
    ticker: str | None = None
    currency: str | None = None
    #: The key it stands under, and the list it is a row of.
    field: str = ""
    listed: int | None = None
    measures: frozenset[str] = frozenset()
    unit: measures.Unit = "any"
    entities: frozenset[Entity] = frozenset()
    #: What people call its row when that is no ticker: "Technology", "250 call".
    row: str | None = None
    #: The day of its row, and whether that is a time within the day.
    day: date | None = None
    timed: bool = False
    #: The day ends a period, such as a quarter that is reported a month later.
    period: bool = False
    #: Read from words: a title, a note, a warning.
    worded: bool = False
    #: What those words call it: a gain (1), a loss (-1) or neither.
    moved: int = 0
    #: Read from a file the person attached.
    from_file: bool = False

    @property
    def size(self) -> float:
        return abs(self.value)


@dataclass(frozen=True)
class Issue:
    """A data-quality finding in the turn's data (CHAT-GRND-17)."""

    tool: int
    #: The ticker it is about; None covers every figure of the tool call.
    ticker: str | None
    reason: str
    link: str


@dataclass(frozen=True)
class Words:
    """A text in the data with numbers in it."""

    text: str
    mentions: Sequence[NumberMention]
    #: Where the facts of each mention stand in ``Walk.facts``.
    places: Sequence[range]


@dataclass
class Walk:
    """What one walk over the tool data found."""

    facts: list[Fact] = field(default_factory=list[Fact])
    texts: list[Words] = field(default_factory=list[Words])
    stamps: list[int] = field(default_factory=list[int])
    #: ``(tool index, ticker, day)`` of each price row.
    prices: list[tuple[int, str | None, date]] = field(
        default_factory=list[tuple[int, str | None, date]]
    )
    #: ``(time, failed)`` of each broker sync stamp.
    syncs: list[tuple[datetime, bool]] = field(default_factory=list[tuple[datetime, bool]])
    issues: list[Issue] = field(default_factory=list[Issue])
    #: What an answer may call an entity: ``Apple``, ``Savings``.
    names: dict[str, set[Entity]] = field(default_factory=dict[str, set[Entity]])
    lists: int = 0


@dataclass(frozen=True, slots=True)
class _Place:
    """Where the walk is: what the numbers here belong to."""

    tool: int
    key: str = ""
    hint: frozenset[str] = frozenset()
    #: The measure the row's own name says: the ``weight`` of ``"key": "Cash"``.
    labelled: frozenset[str] = frozenset()
    #: The value's unit when the row says it (``"unit": "%"``).
    unit: str | None = None
    as_of: int | None = None
    mode: str | None = None
    ticker: str | None = None
    currency: str | None = None
    entities: frozenset[Entity] = frozenset()
    row: str | None = None
    day: date | None = None
    timed: bool = False
    period: bool = False
    listed: int | None = None
    #: The tool and keys that lead here: rows of one list are one kind.
    path: str = ""
    from_file: bool = False


def walk_tools(tools: Sequence[ToolData], *, first: int = 0) -> Walk:
    """Every figure of the turn's tool results, numbered from ``first``."""
    out = Walk()
    for index, data in enumerate(tools, first):
        ticker = arg_ticker(data.arguments)
        entities = frozenset({(TICKER_KIND, ticker)}) if ticker else frozenset[Entity]()
        if ticker:
            name_ticker(out, ticker, None)
        place = _Place(
            index,
            ticker=ticker,
            entities=entities,
            path=data.tool,
            from_file=data.file is not None,
        )
        _walk(data.result, place, out, partial=False)
    return out


def tickers_in(tools: Sequence[ToolData]) -> list[str]:
    """The tickers the results and their arguments hold, in order. Those in
    the middle of a sentence are left out."""
    found: set[str] = set()
    left: list[Any] = [part for data in tools for part in (data.arguments, data.result)]
    while left:
        item = left.pop()
        if isinstance(item, Mapping):
            left.extend(item.keys())  # pyright: ignore[reportUnknownArgumentType]
            left.extend(item.values())  # pyright: ignore[reportUnknownArgumentType]
        elif isinstance(item, list | tuple):
            left.extend(item)  # pyright: ignore[reportUnknownArgumentType]
        elif isinstance(item, str) and TICKER.fullmatch(item):
            found.add(item)
    return sorted(found)


def walk_texts(texts: Sequence[str], *, tool: int = -1) -> list[Fact]:
    """The figures of plain words: the person's messages."""
    out = Walk()
    for text in texts:
        _walk(text, _Place(tool), out, partial=False)
    return out.facts


def _walk(item: Any, at: _Place, out: Walk, *, partial: bool) -> None:
    if isinstance(item, bool) or item is None:
        return
    if isinstance(item, int | float):
        value = _finite(item)
        if value is not None:
            out.facts.append(_fact(value, at, whole=isinstance(item, int)))
    elif isinstance(item, str):
        _walk_words(item, at, out, partial=partial)
    elif isinstance(item, list | tuple):
        _walk_list(list(item), at, out, partial=partial)  # pyright: ignore[reportUnknownArgumentType]
    elif isinstance(item, dict):
        _walk_row(dict(item), at, out)  # pyright: ignore[reportUnknownArgumentType]


def _finite(value: float) -> float | None:
    """``value`` as a float, or None for one that is no figure (NaN, too large)."""
    try:
        found = float(value)
    except OverflowError:
        return None
    return found if math.isfinite(found) else None


def _walk_list(rows: list[Any], at: _Place, out: Walk, *, partial: bool) -> None:
    if not (partial or any(is_marker(r) for r in rows)):
        # its length is a figure too: "5 positions"
        out.facts.append(
            Fact(float(len(rows)), at.tool, at.as_of, at.mode, field=at.key, unit="count",
                 measures=measures.of_key(at.key) | {"rows"}, entities=at.entities,
                 row=at.row, ticker=at.ticker, from_file=at.from_file)
        )  # fmt: skip
    out.lists += 1
    inside = _moved(at, listed=out.lists)
    for row in rows:
        _walk(row, inside, out, partial=False)


def _walk_row(row: dict[str, Any], at: _Place, out: Walk) -> None:
    if is_marker(row):
        # the marker's "total" is a true count, "shown" is not (CHAT-GRND-7)
        total = row.get("total")
        if isinstance(total, int | float) and not isinstance(total, bool):
            count = Fact(float(total), at.tool, at.as_of, at.mode, field=at.key, unit="count")
            out.facts.append(replace(count, measures=frozenset({"rows"})))
        return
    here = _row_place(row, at, out)
    _row_issues(row, here, out)
    stamp = row_stamp(row)
    if stamp is not None and any(_is_number(row.get(k)) for k in PRICE_KEYS):
        out.prices.append((here.tool, here.ticker, stamp[0].date()))
    sync = parse_time(row.get("last_sync_at"))
    if sync is not None:
        status = str(row.get("last_sync_status") or "").lower()
        out.syncs.append((sync, status in SYNC_FAILED))
    cut_here = any(bool(row.get(k)) for k in PARTIAL_FLAGS)
    for key, value in row.items():
        if key == "truncated" and isinstance(value, dict):
            # the MCP cap's note: "rows" is the true count, "returned" is not
            value = {"truncated": True, "total": value.get("rows")}  # pyright: ignore[reportUnknownMemberType]
        inside = _moved(here, key=key)
        if TICKER.fullmatch(key):  # {"AAPL.US": 10}
            name_ticker(out, key, None)
            inside = _moved(inside, key=at.key, ticker=key, entities=_about(here.entities, key))
        elif key in BARE_KEYS and not isinstance(value, dict | list):
            inside = _moved(inside, hint=_hint(row) or at.hint)
        elif isinstance(value, dict | list):
            # the points of a series are what the series is: "drawdown": [{"value": ...}]
            series = isinstance(value, list) and key not in ("values", "points", "data")
            hint = measures.of_key(key) if series else here.hint
            # an option chain holds both sides of a strike: {"strike": 250, "call": {...}},
            # and "the 250 call" is as good a name as any
            path = f"{here.path}.{key}"
            inside = _moved(inside, hint=hint, path=path)
            if key in OPTION_TYPES and here.row and _is_number(row.get("strike")):
                side = f"{here.row} {key}"
                entities = _one_of_kind(here, _option_names(side), out)
                inside = _moved(inside, row=side, entities=entities)
        _walk(value, inside, out, partial=cut_here)


def _row_place(row: Mapping[str, Any], at: _Place, out: Walk) -> _Place:
    """The place of one row: its ticker, name, day, mode and currency."""
    stamp = row_stamp(row)
    as_of, day, timed, period = at.as_of, at.day, at.timed, at.period
    if stamp is not None:
        when, key = stamp
        as_of = int(when.timestamp() * 1000)
        out.stamps.append(as_of)
        if key in DAY_KEYS:
            day, timed = when.date(), (when.hour, when.minute) != (0, 0)
            period = key == "period_end"
    ticker, entities = _row_entities(row, at, out)
    unit = row.get("unit")
    return _moved(
        at,
        as_of=as_of,
        day=day,
        timed=timed,
        period=period,
        mode=row_mode(row) or at.mode,
        ticker=ticker,
        entities=entities,
        row=_row_name(row, own_ticker=ticker != at.ticker) or at.row,
        currency=row_currency(row) or at.currency,
        unit=unit if isinstance(unit, str) else at.unit,
        labelled=_labelled(row),
    )


def _row_entities(
    row: Mapping[str, Any], at: _Place, out: Walk
) -> tuple[str | None, frozenset[Entity]]:
    name = row.get("name")
    known = name.strip() if isinstance(name, str) else None
    for key in (*TICKER_KEYS, "id", "key"):
        value = row.get(key)
        if not isinstance(value, str) or not value.strip():
            continue
        # an id is a ticker only when it looks like one
        if key in TICKER_KEYS or TICKER.fullmatch(value):
            ticker = value.strip()
            name_ticker(out, ticker, known)
            return ticker, _about(at.entities, ticker)
    if at.listed is None:  # a lone object needs no name to be told apart
        return at.ticker, at.entities
    is_option = row.get("type") in OPTION_TYPES and _is_number(row.get("strike"))
    option = _row_name(row, own_ticker=False) if is_option else None
    names = _option_names(option) if option else _names_of(row)
    return at.ticker, _one_of_kind(at, names, out) if names else at.entities


def _one_of_kind(at: _Place, names: Sequence[str], out: Walk) -> frozenset[Entity]:
    """What the row is about, with its own name among the rows of its list."""
    entity: Entity = (at.path, names[0])
    for n in names:
        out.names.setdefault(n, set()).add(entity)
    return frozenset({*(e for e in at.entities if e[0] != at.path), entity})


def _option_names(option: str) -> list[str]:
    """What an answer calls an option: "the 250 call", then only "the 250" or
    "the 250 strike"."""
    strike = option.partition(" ")[0]
    return [option, f"the {option}", f"{strike} strike", f"the {strike} strike", f"the {strike}"]


def _names_of(row: Mapping[str, Any]) -> list[str]:
    """The names of a row, its id first. A measure's name is none."""
    names = [str(row[k]).strip() for k in ROW_KEYS if isinstance(row.get(k), str) and row[k]]
    return [n for n in names if len(n) >= 3 and not measures.of_name(n)]


def _row_name(row: Mapping[str, Any], *, own_ticker: bool) -> str | None:
    """What people call a row. A row with a ticker of its own needs no name,
    and an option is its strike."""
    strike = row.get("strike")
    if _is_number(strike):
        kind = row.get("type")
        return f"{strike:g} {kind}" if kind in OPTION_TYPES else f"{strike:g}"
    names = [] if own_ticker else _names_of(row)
    return names[-1] if names else None


def _about(entities: frozenset[Entity], ticker: str) -> frozenset[Entity]:
    return frozenset({*(e for e in entities if e[0] != TICKER_KIND), (TICKER_KIND, ticker)})


def _moved(at: _Place, **values: Any) -> _Place:
    out = {name: getattr(at, name) for name in _Place.__slots__}
    out.update(values)
    return _Place(**out)


def _labelled(row: Mapping[str, Any]) -> frozenset[str]:
    names = (row.get(k) for k in ("key", "name", "label"))
    return frozenset(m for n in names if isinstance(n, str) and (m := measures.of_name(n)))


def _hint(row: Mapping[str, Any]) -> frozenset[str]:
    """What a bare ``value`` is, from the keys beside it."""
    for key in HINT_KEYS:
        value = row.get(key)
        if isinstance(value, str) and len(value) <= 60:
            found = measures.of_key(value)
            if found:
                return found
    return frozenset()


def _fact(value: float, at: _Place, *, whole: bool, percent: bool = False) -> Fact:
    bare = at.key in BARE_KEYS
    held = at.hint if bare else measures.of_key(at.key)
    unit = "any" if bare and not held else measures.unit_of(at.key, held, whole=whole)
    held |= at.labelled
    if percent or at.unit in ("%", "percent"):
        unit = "percent"
    return Fact(
        value,
        at.tool,
        at.as_of,
        at.mode,
        at.ticker,
        at.currency,
        at.key,
        at.listed,
        held,
        unit,
        at.entities,
        at.row,
        at.day,
        at.timed,
        at.period,
        from_file=at.from_file,
    )


def _walk_words(text: str, at: _Place, out: Walk, *, partial: bool) -> None:
    parsed = _json(text)
    if parsed is not None:
        _walk(parsed, at, out, partial=partial)
        return
    found = extract_numbers(text)
    if len(found) == 1 and _NUMERIC.fullmatch(text.strip()):
        out.facts.extend(_cell_facts(text, found[0], at))
        return
    places: list[range] = []
    for mention in found:
        start = len(out.facts)
        out.facts.extend(
            Fact(abs(value), at.tool, at.as_of, at.mode, at.ticker, at.currency, field=at.key,
                 entities=at.entities, worded=True, from_file=at.from_file)
            for value, _ in mention.targets()
        )  # fmt: skip
        places.append(range(start, len(out.facts)))
    if found:
        out.texts.append(Words(text, found, places))


def _cell_facts(text: str, mention: NumberMention, at: _Place) -> list[Fact]:
    """A number written as text (``"251.37"``, ``"-5.35%"``, ``"(41.70)"``)."""
    sign = -1.0 if mention.negative or text.strip().startswith("(") else 1.0
    return [
        _fact(sign * value, at, whole=mention.is_integer, percent=mention.percent)
        for value, _ in mention.targets()
    ]


# ---- names ------------------------------------------------------------------------------

#: Endings of a company name nobody says.
_LEGAL = re.compile(
    r"(?:[,\s]+(?:Inc|Incorporated|Corp|Corporation|Company|Co|Ltd|Limited|plc|PLC|SE|SA|S\.A|AG|NV|N\.V"
    r"|SpA|ASA|AB|Oyj|KGaA|Holdings?|Group|Class [A-C]|ADR|ETF|Trust|Common Stock|Ordinary Shares)\.?)+$"
)


def name_ticker(out: Walk, ticker: str, name: str | None) -> None:
    """What an answer may call ``ticker``: its code with and without the
    exchange, and the company's name with and without its legal ending."""
    entity: Entity = (TICKER_KIND, ticker)
    said = {ticker}
    base = ticker.partition(".")[0]
    if len(base) >= 2:
        said.add(base)
    if name and len(name) >= 3:
        short = _LEGAL.sub("", name).strip(" ,.")
        said |= {name, short}
        if short.isupper() and len(short) >= 5:
            said.add(short.title())  # "NVIDIA" is Nvidia in a sentence
    for text in said:
        if text:
            out.names.setdefault(text, set()).add(entity)


# ---- one row ----------------------------------------------------------------------------


def row_currency(row: Mapping[str, Any]) -> str | None:
    for key in ("currency", "base_currency"):
        value = row.get(key)
        if isinstance(value, str) and len(value) == 3 and value.isalpha():
            return value.upper()
    return None


def _row_issues(row: Mapping[str, Any], at: _Place, out: Walk) -> None:
    """Quarantined bars and preflight findings in one row (CHAT-GRND-17)."""
    reasons = row.get("reasons")
    found = reasons if isinstance(reasons, list) else [row.get("reason")]
    held = [str(r) for r in found if r in QUARANTINE_REASONS]  # pyright: ignore[reportUnknownVariableType]
    if held and at.ticker:
        words = ", ".join(r.replace("_", " ") for r in held)
        why = f"{at.ticker} has bars set aside ({words})"
        out.issues.append(Issue(at.tool, at.ticker, why, link=f"/data?aside={at.ticker}"))
    issues = row.get("issues")
    if not isinstance(issues, list):
        return
    for item in issues:  # pyright: ignore[reportUnknownVariableType]
        if not isinstance(item, dict) or "code" not in item:
            continue
        finding: dict[str, Any] = dict(item)  # pyright: ignore[reportUnknownArgumentType]
        if finding.get("severity") in ("warning", "error"):
            message = str(finding.get("message") or finding["code"])
            out.issues.append(Issue(at.tool, None, message, link="/data"))


def is_marker(value: Any) -> bool:
    """The note a shortened list ends with (:mod:`stonks.assistant.context`).
    A result that only says ``truncated`` beside its rows is not one."""
    return (
        isinstance(value, dict)
        and value.get("truncated") is True  # pyright: ignore[reportUnknownMemberType]
        and set(value) <= {"truncated", "total", "shown"}  # pyright: ignore[reportUnknownArgumentType]
    )


def _is_number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def row_stamp(row: Mapping[str, Any]) -> tuple[datetime, str] | None:
    """When a row's figures were true, and the key that says so."""
    for key in AS_OF_KEYS:
        if key in row:
            found = parse_time(row[key])
            if found is not None:
                return found, key
    return None


def row_mode(row: Mapping[str, Any]) -> str | None:
    live = row.get("live")
    if isinstance(live, bool):
        return "LIVE" if live else "PAPER"
    for key in ("stamp", "mode"):
        value = str(row.get(key) or "").upper()
        if value in ("PAPER", "LIVE"):
            return value
    return None


def arg_ticker(arguments: Mapping[str, Any]) -> str | None:
    ticker = arguments.get("ticker")
    if isinstance(ticker, str):
        return ticker or None
    tickers = arguments.get("tickers")
    if isinstance(tickers, list) and len(tickers) == 1:  # pyright: ignore[reportUnknownArgumentType]
        return str(tickers[0])  # pyright: ignore[reportUnknownArgumentType]
    return None


def parse_time(value: Any) -> datetime | None:
    if not isinstance(value, str) or len(value) < 10 or not value[:4].isdigit():
        return None
    try:
        found = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return found if found.tzinfo is not None else found.replace(tzinfo=UTC)


def _json(text: str) -> Any:
    stripped = text.strip()
    if not stripped or stripped[0] not in "{[":
        return None
    try:
        return json.loads(stripped)
    except ValueError:
        return None


def written_day(text: str) -> date | None:
    """The one day a cell holds, or None."""
    found = read_days(text)
    return found[0].exact if len(found) == 1 else None


__all__ = [
    "AS_OF_KEYS",
    "TICKER",
    "TICKER_KIND",
    "Entity",
    "Fact",
    "Issue",
    "ToolData",
    "Walk",
    "Words",
    "arg_ticker",
    "name_ticker",
    "parse_time",
    "tickers_in",
    "walk_texts",
    "walk_tools",
    "written_day",
]
