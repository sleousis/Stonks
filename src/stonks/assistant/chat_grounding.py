"""Grounding of a chat answer (CHAT-GRND-1 to CHAT-GRND-12).

After a chat turn answers, :func:`build_grounding` reads the answer and the
tool results the model saw in that turn and returns the ``stonks.grounding``
value the console draws:

- ``figures``: every figure, in order, with how often its text came before
  (the console marks that copy). A figure a tool returned is ``verified``
  and names its source (tool, key argument, as-of time). The rest are
  ``unverified``, or ``not_from_stonks`` for a money or return figure the
  model wrote itself (CHAT-GRND-8), or ``mixed_modes`` for a total that adds
  a PAPER and a LIVE figure (CHAT-GRND-6). A count of a cut or paged list
  never matches (CHAT-GRND-7).
- ``asOf``: the oldest and newest time stamp in the tool data (CHAT-GRND-4).
- ``stale``: prices older than the latest session close, or a broker sync
  that is old or failed (CHAT-GRND-5).
- ``asKnownOn`` and ``notChecked``: a question about a past date, and the
  tools that could only use today's data (CHAT-GRND-9).
- ``memoryClaims``: dates and named events no tool result or message holds,
  and years after the model's training cutoff (CHAT-GRND-10).

Nothing here calls a tool or the model: it is a pure function of the text.
"""

from __future__ import annotations

import bisect
import json
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from stonks.assistant import catalog
from stonks.assistant.grounding import GroundingSettings, NumberMention, extract_numbers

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
)
#: Keys of a price row (a bar or a quote).
PRICE_KEYS: tuple[str, ...] = ("close", "price", "last")
#: Arguments that ask for history: data that ends early is wanted then.
HISTORY_ARGS: tuple[str, ...] = ("end", "as_of", "to", "until", "date", "day")
#: Arguments that name what a tool call was about, the first one set wins.
KEY_ARGS: tuple[str, ...] = (
    "ticker",
    "tickers",
    "instrument_id",
    "portfolio_id",
    "portfolio",
    "strategy_id",
    "strategy",
    "universe_id",
    "draft_id",
    "job_id",
    "run_id",
    "id",
    "query",
)
#: Flags that say a list holds only part of the rows.
PARTIAL_FLAGS: tuple[str, ...] = ("truncated", "has_more", "next_offset", "next_cursor")
#: Words that make a figure a money or return figure (CHAT-GRND-8).
MONEY_WORDS = re.compile(
    r"(?i)\b(?:p&l|pnl|profit|loss|gain|return|returns|returned|worth|value|valued|notional|"
    r"equity|cash|balance|cost|costs|sizing|size|exposure|position value)\b|p&l"
)
#: A broker sync this old is stale (CHAT-GRND-5).
SYNC_MAX_AGE = timedelta(hours=24)
#: A share of non-verified figures above this opens the answer with a warning.
MOSTLY_UNVERIFIED = 1 / 3

_MONTHS = {
    m: i + 1
    for i, m in enumerate(
        (
            "january",
            "february",
            "march",
            "april",
            "may",
            "june",
            "july",
            "august",
            "september",
            "october",
            "november",
            "december",
        )
    )
}
_MONTH = (
    r"(?:January|February|March|April|May|June|July|August|September|October|November|December)"
)
_ISO = re.compile(r"\b(?P<y>\d{4})-(?P<m>\d{2})-(?P<d>\d{2})\b")
_DMY = re.compile(rf"\b(?P<d>\d{{1,2}})\s+(?P<mon>{_MONTH})\s+(?P<y>\d{{4}})\b", re.I)
_MDY = re.compile(rf"\b(?P<mon>{_MONTH})\s+(?P<d>\d{{1,2}}),?\s+(?P<y>\d{{4}})\b", re.I)
_MY = re.compile(rf"\b(?P<mon>{_MONTH})\s+(?P<y>\d{{4}})\b", re.I)
_YEAR = re.compile(r"(?<![\w.,-])(?P<y>(?:19|20)\d{2})(?![\w%-]|[.,]\d)")
_EVENT = re.compile(
    r"(?:\b(?:19|20)\d{2}\s+)?(?:\b[A-Z][\w&'-]*\s+){1,3}"
    r"(?:Crisis|Crash|Election|Elections|Meeting|Summit|Bankruptcy|Merger|Acquisition|IPO|"
    r"Halving|Pandemic|War|Recession|Bubble|Default)\b"
)
_CODE = re.compile(r"```.*?```|`[^`\n]*`", re.S)
_LINK_TARGET = re.compile(r"\]\([^)\s]*\)")
_SENTENCE_END = re.compile(r"[.!?](?:\s|$)|\n")

#: ``(ticker, day, now)`` -> closed sessions after ``day`` up to now, or None.
SessionsBehind = Callable[[str, date, datetime], int | None]


@dataclass(frozen=True)
class ToolData:
    """One tool call of the turn as the model saw it."""

    tool_call_id: str
    tool: str
    arguments: Mapping[str, Any]
    #: The tool row's content, parsed (``{"ok": true, "result": ...}``).
    result: Any


@dataclass(frozen=True)
class _Point:
    value: float
    tool: int
    as_of: int | None
    mode: str | None


@dataclass
class _Walk:
    """What one walk over the tool data found."""

    points: list[_Point] = field(default_factory=list[_Point])
    stamps: list[int] = field(default_factory=list[int])
    #: ``(tool index, ticker, day)`` of each price row.
    prices: list[tuple[int, str | None, date]] = field(
        default_factory=list[tuple[int, str | None, date]]
    )
    #: ``(time, failed)`` of each broker sync stamp.
    syncs: list[tuple[datetime, bool]] = field(default_factory=list[tuple[datetime, bool]])


# ---- public ---------------------------------------------------------------------------


def build_grounding(
    answer: str,
    tools: Sequence[ToolData],
    *,
    message_id: int,
    now: datetime,
    user_texts: Sequence[str] = (),
    settings: GroundingSettings | None = None,
    model_cutoff: date | None = None,
    asked_on: date | None = None,
    pit: Sequence[Mapping[str, Any]] = (),
    not_checked: Sequence[Mapping[str, str]] = (),
    sessions_behind: SessionsBehind | None = None,
) -> dict[str, Any]:
    """The ``stonks.grounding`` value for one answer."""
    cfg = settings or GroundingSettings()
    visible = _visible(answer)
    walk = _Walk()
    for index, data in enumerate(tools):
        _walk_value(data.result, index, None, None, data.arguments, walk, partial=False)
    user_points = _Walk()
    for text in user_texts:
        _walk_value(text, -1, None, None, {}, user_points, partial=False)
    points = sorted([*walk.points, *user_points.points], key=lambda p: p.value)
    values = [p.value for p in points]
    paper = sorted({p.value for p in walk.points if p.mode == "PAPER" and p.value})[:500]
    live = sorted({p.value for p in walk.points if p.mode == "LIVE" and p.value})

    dates = _date_spans(visible)
    blanked = _blank_spans(visible, [(s, e) for s, e, _ in dates])
    figures: list[dict[str, Any]] = []
    previous_end = 0
    for mention in extract_numbers(blanked):
        clause_from, previous_end = previous_end, mention.start + len(mention.text)
        if _free(mention, cfg):
            continue
        point = _match(points, values, mention)
        if point is not None and point.tool < 0:
            continue  # the person's own number: not a figure to check
        figure: dict[str, Any] = {
            "text": mention.text,
            "occurrence": _occurrence(visible, mention.text, mention.start),
        }
        if point is not None:
            figure["status"] = "verified"
            figure["source"] = _source(tools[point.tool], point)
        elif _sums_modes(paper, live, mention):
            figure["status"] = "mixed_modes"
        elif _money(visible, mention, clause_from):
            figure["status"] = "not_from_stonks"
        else:
            figure["status"] = "unverified"
        figures.append(figure)

    unverified = sum(1 for f in figures if f["status"] != "verified")
    checked: list[dict[str, str]] = [dict(n) for n in not_checked]
    if asked_on is not None:
        for row in pit:
            if not row.get("asOf"):
                entry = {
                    "what": str(row.get("label") or row.get("tool")),
                    "reason": "uses today's data",
                }
                if entry not in checked:
                    checked.append(entry)
    return {
        "messageId": message_id,
        "state": "checked",
        "figures": figures,
        "claims": [],
        "memoryClaims": _memory_claims(visible, dates, tools, user_texts, model_cutoff),
        "asOf": ({"oldest": min(walk.stamps), "newest": max(walk.stamps)} if walk.stamps else None),
        "stale": None
        if asked_on is not None
        else _stale(walk, tools, now, sessions_behind or default_sessions_behind),
        "notChecked": checked,
        "mostlyUnverified": bool(figures) and unverified / len(figures) > MOSTLY_UNVERIFIED,
        **({"asKnownOn": asked_on.isoformat()} if asked_on is not None else {}),
    }


def timed_out(message_id: int) -> dict[str, Any]:
    """The value sent when the check could not finish: every figure reads
    as not checked on the console (C-GRND-2)."""
    return {
        "messageId": message_id,
        "state": "timed_out",
        "figures": [],
        "claims": [],
        "memoryClaims": [],
        "asOf": None,
        "stale": None,
        "notChecked": [],
        "mostlyUnverified": False,
    }


def grounding_metrics(grounding: Mapping[str, Any]) -> dict[str, Any]:
    """The turn's ``unverified_share`` and ``grounding_outcome`` columns
    (admin metrics)."""
    figures = list(grounding.get("figures") or [])
    if grounding.get("state") != "checked":
        return {"unverified_share": None, "grounding_outcome": "timed_out"}
    bad = sum(1 for f in figures if f.get("status") != "verified")
    share = bad / len(figures) if figures else 0.0
    return {"unverified_share": share, "grounding_outcome": "flagged" if bad else "ok"}


def asked_date(text: str, today: date) -> date | None:
    """The past day a question asks about (CHAT-GRND-9), or None: the
    first ISO or written date in ``text`` that lies before ``today``."""
    for found in _date_spans(text or ""):
        day = found[2]
        if isinstance(day, date) and day < today:
            return day
    return None


def default_sessions_behind(ticker: str, day: date, now: datetime) -> int | None:
    """Closed sessions of the ticker's exchange after ``day`` up to ``now``."""
    from stonks.scheduling.calendar import (
        CalendarRangeError,
        UnknownCalendarError,
        calendar_for_ticker,
        last_closed_session,
    )

    last = last_closed_session(ticker, None, now)
    if last is None:
        return None
    if day >= last:
        return 0
    try:
        return len(calendar_for_ticker(ticker).sessions(day + timedelta(days=1), last))
    except (UnknownCalendarError, CalendarRangeError, ValueError):
        return None


# ---- walking the tool data -----------------------------------------------------------


def _walk_value(
    item: Any,
    tool: int,
    as_of: int | None,
    mode: str | None,
    arguments: Mapping[str, Any],
    out: _Walk,
    *,
    partial: bool,
    ticker: str | None = None,
) -> None:
    if isinstance(item, bool) or item is None:
        return
    if isinstance(item, int | float):
        out.points.append(_Point(abs(float(item)), tool, as_of, mode))
        return
    if isinstance(item, str):
        parsed = _json(item)
        if parsed is not None:
            _walk_value(parsed, tool, as_of, mode, arguments, out, partial=partial, ticker=ticker)
            return
        for mention in extract_numbers(item):
            for value, _ in mention.targets():
                out.points.append(_Point(abs(value), tool, as_of, mode))
        return
    if isinstance(item, list | tuple):
        rows: list[Any] = list(item)  # pyright: ignore[reportUnknownArgumentType]
        cut = partial or any(_is_marker(r) for r in rows)
        if not cut:
            out.points.append(_Point(float(len(rows)), tool, as_of, mode))
        for row in rows:
            _walk_value(row, tool, as_of, mode, arguments, out, partial=False, ticker=ticker)
        return
    if isinstance(item, dict):
        row: dict[str, Any] = dict(item)  # pyright: ignore[reportUnknownArgumentType]
        if _is_marker(row):
            # the marker's "total" is a true count, "shown" is not (CHAT-GRND-7)
            total = row.get("total")
            if isinstance(total, int | float) and not isinstance(total, bool):
                out.points.append(_Point(float(total), tool, as_of, mode))
            return
        stamp = _row_stamp(row)
        if stamp is not None:
            as_of = int(stamp.timestamp() * 1000)
            out.stamps.append(as_of)
        mode = _row_mode(row) or mode
        named = row.get("ticker") or row.get("symbol")
        if isinstance(named, str):
            ticker = named
        if stamp is not None and any(_number(row.get(k)) for k in PRICE_KEYS):
            out.prices.append((tool, ticker or _arg_ticker(arguments), stamp.date()))
        sync = _parse_time(row.get("last_sync_at"))
        if sync is not None:
            status = str(row.get("last_sync_status") or "").lower()
            out.syncs.append((sync, status in ("failed", "error")))
        cut_here = any(bool(row.get(k)) for k in PARTIAL_FLAGS)
        for value in row.values():
            _walk_value(value, tool, as_of, mode, arguments, out, partial=cut_here, ticker=ticker)


def _is_marker(value: Any) -> bool:
    return isinstance(value, dict) and value.get("truncated") is True  # pyright: ignore[reportUnknownMemberType]


def _number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _row_stamp(row: Mapping[str, Any]) -> datetime | None:
    for key in AS_OF_KEYS:
        if key in row:
            found = _parse_time(row[key])
            if found is not None:
                return found
    return None


def _row_mode(row: Mapping[str, Any]) -> str | None:
    live = row.get("live")
    if isinstance(live, bool):
        return "LIVE" if live else "PAPER"
    for key in ("stamp", "mode"):
        value = str(row.get(key) or "").upper()
        if value in ("PAPER", "LIVE"):
            return value
    return None


def _arg_ticker(arguments: Mapping[str, Any]) -> str | None:
    ticker = arguments.get("ticker")
    if isinstance(ticker, str):
        return ticker
    tickers = arguments.get("tickers")
    if isinstance(tickers, list) and len(tickers) == 1:  # pyright: ignore[reportUnknownArgumentType]
        return str(tickers[0])  # pyright: ignore[reportUnknownArgumentType]
    return None


def _parse_time(value: Any) -> datetime | None:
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


# ---- figures -----------------------------------------------------------------------


def _visible(text: str) -> str:
    """The answer with code and link targets blanked, the same length: the
    console marks only text it renders outside code."""
    out = _CODE.sub(lambda m: " " * len(m.group(0)), text or "")
    return _LINK_TARGET.sub(lambda m: "]" + " " * (len(m.group(0)) - 1), out)


def _blank_spans(text: str, spans: Sequence[tuple[int, int]]) -> str:
    chars = list(text)
    for start, end in spans:
        chars[start:end] = " " * (end - start)
    return "".join(chars)


def _occurrence(text: str, needle: str, start: int) -> int:
    """How many copies of ``needle`` come before ``start`` (counted as the
    console searches: left to right, never overlapping)."""
    count, at = 0, text.find(needle)
    while 0 <= at < start:
        count += 1
        at = text.find(needle, at + len(needle))
    return count


def _free(mention: NumberMention, cfg: GroundingSettings) -> bool:
    if not mention.is_integer or mention.currency:
        return False
    if mention.value <= cfg.free_integers_upto:
        return True
    return cfg.ignore_years and 1900 <= mention.value <= 2100 and len(mention.text) == 4


def _match(
    points: Sequence[_Point], values: Sequence[float], mention: NumberMention
) -> _Point | None:
    best: _Point | None = None
    for target, tol in mention.targets():
        slack = tol + 1e-9 * max(1.0, abs(target))
        lo = bisect.bisect_left(values, abs(target) - slack)
        hi = bisect.bisect_right(values, abs(target) + slack)
        for point in points[lo:hi]:
            # the latest call wins, a tool over the person's own words
            if best is None or point.tool > best.tool:
                best = point
    return best


def _sums_modes(paper: Sequence[float], live: Sequence[float], mention: NumberMention) -> bool:
    """Whether the figure adds a PAPER and a LIVE figure (CHAT-GRND-6)."""
    if not paper or not live:
        return False
    for target, tol in mention.targets():
        slack = tol + 1e-9 * max(1.0, abs(target))
        for a in paper:
            rest = abs(target) - a
            i = bisect.bisect_left(live, rest - slack)
            if i < len(live) and live[i] <= rest + slack:
                return True
    return False


def _money(text: str, mention: NumberMention, clause_from: int) -> bool:
    """A money or return figure (CHAT-GRND-8): a currency sign, or a money
    word between the figure before it (or the sentence start) and itself."""
    if mention.currency:
        return True
    before = text[clause_from : mention.start]
    ends = list(_SENTENCE_END.finditer(before))
    clause = before[ends[-1].end() :] if ends else before
    return MONEY_WORDS.search(clause) is not None


def _source(data: ToolData, point: _Point) -> dict[str, Any]:
    return {
        "toolCallId": data.tool_call_id,
        "tool": catalog.label(data.tool),
        "key": _key(data),
        "asOf": point.as_of,
    }


def _key(data: ToolData) -> str:
    for name in KEY_ARGS:
        value = data.arguments.get(name)
        if isinstance(value, list) and value:
            shown = [str(v) for v in value[:3]]  # pyright: ignore[reportUnknownArgumentType, reportUnknownVariableType]
            return ", ".join(shown) + (" ..." if len(value) > 3 else "")  # pyright: ignore[reportUnknownArgumentType]
        if value not in (None, "", []):
            return str(value)
    return catalog.args_summary(data.tool, data.arguments) or data.tool


# ---- staleness -----------------------------------------------------------------------


def _stale(
    walk: _Walk, tools: Sequence[ToolData], now: datetime, behind: SessionsBehind
) -> dict[str, Any] | None:
    newest: dict[str, date] = {}
    for index, ticker, day in walk.prices:
        if ticker is None or any(tools[index].arguments.get(a) for a in HISTORY_ARGS):
            continue
        if ticker not in newest or day > newest[ticker]:
            newest[ticker] = day
    worst: tuple[int, date] | None = None
    for ticker, day in newest.items():
        try:
            sessions = behind(ticker, day, now)
        except Exception:  # a calendar problem never breaks the answer
            sessions = None
        if sessions and (worst is None or sessions > worst[0]):
            worst = (sessions, day)
    if worst is not None:
        return {"kind": "prices", "day": worst[1].isoformat(), "sessions": worst[0]}
    for at, failed in sorted(walk.syncs, key=lambda s: s[0]):
        if failed or now - at > SYNC_MAX_AGE:
            return {"kind": "broker_sync", "at": int(at.timestamp() * 1000)}
    return None


# ---- dates and events ----------------------------------------------------------------


def _date_spans(text: str) -> list[tuple[int, int, date | tuple[int, int]]]:
    """Written dates in ``text``: ``(start, end, day)``, or ``(year, month)``
    for a month and year. Overlaps keep the first, longest form."""
    found: list[tuple[int, int, date | tuple[int, int]]] = []
    taken: list[tuple[int, int]] = []

    def free(start: int, end: int) -> bool:
        return all(end <= s or start >= e for s, e in taken)

    for pattern in (_ISO, _DMY, _MDY):
        for m in pattern.finditer(text):
            day = _to_date(m)
            if day is not None and free(m.start(), m.end()):
                found.append((m.start(), m.end(), day))
                taken.append((m.start(), m.end()))
    for m in _MY.finditer(text):
        if free(m.start(), m.end()):
            found.append((m.start(), m.end(), (int(m["y"]), _MONTHS[m["mon"].lower()])))
            taken.append((m.start(), m.end()))
    return sorted(found, key=lambda f: f[0])


def _to_date(m: re.Match[str]) -> date | None:
    groups = m.groupdict()
    month = int(groups["m"]) if groups.get("m") else _MONTHS[groups["mon"].lower()]
    try:
        return date(int(groups["y"]), month, int(groups["d"]))
    except ValueError:
        return None


def _memory_claims(
    text: str,
    dates: Sequence[tuple[int, int, date | tuple[int, int]]],
    tools: Sequence[ToolData],
    user_texts: Sequence[str],
    cutoff: date | None,
) -> list[dict[str, Any]]:
    """Dates and named events nothing in the turn holds (CHAT-GRND-10)."""
    haystack = "\n".join(
        [*(json.dumps(t.result, default=str, ensure_ascii=False) for t in tools), *user_texts]
    )
    known_days = {d for _, _, d in _date_spans(haystack) if isinstance(d, date)}
    known_months = {(d.year, d.month) for d in known_days}
    known_months |= {d for _, _, d in _date_spans(haystack) if isinstance(d, tuple)}
    known_years = {int(y) for y in re.findall(r"(?<!\d)((?:19|20)\d{2})(?!\d)", haystack)}
    lowered = haystack.lower()
    claims: list[tuple[int, str]] = []
    spans: list[tuple[int, int]] = []
    for m in _EVENT.finditer(text):
        phrase = m.group(0).strip()
        spans.append((m.start(), m.end()))
        if phrase.lower() not in lowered:
            claims.append((m.start(), phrase))
    for start, end, day in dates:
        spans.append((start, end))
        if isinstance(day, date):
            if day not in known_days:
                claims.append((start, text[start:end]))
        elif day not in known_months:
            claims.append((start, text[start:end]))
    if cutoff is not None:
        for m in _YEAR.finditer(text):
            if any(s <= m.start() < e for s, e in spans):
                continue
            year = int(m["y"])
            if year > cutoff.year and year not in known_years:
                claims.append((m.start(), m["y"]))
    claims.sort()
    return [{"text": t, "occurrence": _occurrence(text, t, start)} for start, t in claims]
