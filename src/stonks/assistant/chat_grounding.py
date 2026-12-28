"""Grounding of a chat answer (CHAT-GRND-1 to CHAT-GRND-12).

After a chat turn answers, :func:`build_grounding` reads the answer and the
tool results the model saw in that turn and returns the ``stonks.grounding``
value the console draws:

- ``figures``: every figure, in order, with how often its text came before
  (the console marks that copy). A figure a tool returned is ``verified``
  when the text gives it the ticker, measure, unit, sign and day the tool
  gives it (:mod:`stonks.assistant.figures`), and names its source: the tool,
  ticker, measure, day and value, or the attached file. A figure the data
  holds as something else is ``unverified`` with a ``mismatch`` that says
  what differs and the source it was found in (CHAT-GRND-2). The rest are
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
- A ``not_from_stonks`` figure names the ``computable`` kind the console's
  "Compute it" asks for (CHAT-GRND-15). A figure of a ticker with quarantined
  bars, or of a tool whose preflight found a gap, is ``data_quality`` with
  the reason and a link (CHAT-GRND-17). A sum across currencies, or a figure
  labelled with the wrong currency or none while currencies mix, is
  ``mixed_currency`` (CHAT-GRND-18).
- ``cutoff``: each backtest or lab window and whether it lies after the
  model's training cutoff (CHAT-GRND-19).
- ``brokerSync``: the oldest broker sync the data rests on, whether one
  failed and whether a session closed since (CHAT-GRND-20).

Nothing here calls a tool or the model: it is a pure function of the text.
"""

from __future__ import annotations

import bisect
import json
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from stonks.assistant import catalog
from stonks.assistant.figures import measures
from stonks.assistant.figures.binding import FigureIndex
from stonks.assistant.figures.claims import Names, read_claims
from stonks.assistant.figures.dates import DaySpan, blank, read_days
from stonks.assistant.figures.facts import (
    BARE_KEYS,
    Fact,
    Issue,
    ToolData,
    Walk,
    name_ticker,
    parse_time,
    walk_texts,
    walk_tools,
)
from stonks.assistant.figures.files import FILE_LABEL, as_tools
from stonks.assistant.figures.free import index_names, time_spans
from stonks.assistant.figures.told import told_facts
from stonks.assistant.grounding import GroundingSettings, NumberMention, extract_numbers
from stonks.assistant.widgets import BACKTEST_TOOLS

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
#: Words that make a figure a money or return figure (CHAT-GRND-8).
MONEY_WORDS = re.compile(
    r"(?i)\b(?:p&l|pnl|profit|loss|gain|return|returns|returned|worth|value|valued|notional|"
    r"equity|cash|balance|cost|costs|sizing|size|exposure|position value)\b|p&l"
)
#: A broker sync this old is stale when no exchange calendar can say
#: whether a session closed since (CHAT-GRND-5, CHAT-GRND-20).
SYNC_MAX_AGE = timedelta(hours=24)
#: The exchange whose sessions date a broker sync (CHAT-GRND-20).
SYNC_EXCHANGE = "US"
#: Words that pick the compute tool's kind for a derived figure (CHAT-GRND-15).
_COMPUTE_KINDS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("return", re.compile(r"(?i)\breturn(?:s|ed)?\b")),
    ("pnl", re.compile(r"(?i)p&l|\b(?:pnl|profit|loss|gain)\b")),
    ("position_size", re.compile(r"(?i)\b(?:size|sizing)\b")),
)
#: Currency signs the number reader knows, and three-letter codes next to a figure.
_SIGNS = {"$": "USD", "€": "EUR", "£": "GBP"}
_CODE_BEFORE = re.compile(r"\b([A-Z]{3})\s?$")
_CODE_AFTER = re.compile(r"^\s?([A-Z]{3})\b")
#: Currency codes read as a label even when the turn's data has none of them.
#: Other three-letter words (a ticker such as SPY, YTD) are not labels.
CURRENCY_CODES: frozenset[str] = frozenset(
    {
        "USD", "EUR", "GBP", "GBX", "CHF", "JPY", "CAD", "AUD", "NZD", "SEK", "NOK", "DKK",
        "PLN", "CZK", "HUF", "HKD", "SGD", "CNY", "KRW", "INR", "ZAR", "BRL", "MXN", "ILS",
        "TRY",
    }
)  # fmt: skip
#: Arguments and result keys that bound a backtest's window (CHAT-GRND-19).
_WINDOW_START = ("start", "test_start", "start_date")
_WINDOW_END = ("end", "test_end", "end_date")
#: A share of non-verified figures above this opens the answer with a warning.
MOSTLY_UNVERIFIED = 1 / 3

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
#: ``(at, now)`` -> sessions that closed after ``at`` up to now, or None.
SessionsSince = Callable[[datetime, datetime], int | None]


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
    sessions_since: SessionsSince | None = None,
    files: Sequence[tuple[str, str]] = (),
    company_names: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """The ``stonks.grounding`` value for one answer. ``files``: the name and
    text of each attached file as the model read it. ``company_names``: what
    people call the tickers of the turn, for the results that only hold codes."""
    cfg = settings or GroundingSettings()
    visible = _visible(answer)
    walk = walk_tools(tools)
    for ticker, name in (company_names or {}).items():
        name_ticker(walk, ticker, name)
    days = read_days(visible)
    figures = _figures(visible, days, tools, walk, user_texts, files, cfg)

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
    sync = _broker_sync(walk, now, sessions_since or default_sessions_since)
    return {
        "messageId": message_id,
        "state": "checked",
        "figures": figures,
        "claims": [],
        "memoryClaims": _memory_claims(visible, days, tools, user_texts, model_cutoff),
        "asOf": ({"oldest": min(walk.stamps), "newest": max(walk.stamps)} if walk.stamps else None),
        "stale": None
        if asked_on is not None
        else _stale(walk, tools, now, sessions_behind or default_sessions_behind, sync),
        "notChecked": checked,
        "mostlyUnverified": bool(figures) and unverified / len(figures) > MOSTLY_UNVERIFIED,
        "cutoff": _cutoff_notes(tools, model_cutoff),
        "brokerSync": sync,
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
        "cutoff": [],
        "brokerSync": None,
    }


def known_values(tools: Sequence[ToolData], user_texts: Sequence[str] = ()) -> list[float]:
    """Every number the turn's tool data and the person's messages hold:
    what the compute tool accepts as inputs (CHAT-GRND-15)."""
    return [f.size for f in (*walk_tools(tools).facts, *walk_texts(user_texts))]


def grounding_metrics(grounding: Mapping[str, Any]) -> dict[str, Any]:
    """The turn's ``unverified_share`` and ``grounding_outcome`` columns
    (admin metrics, CHAT-OBS-2): ``ok``, ``flagged`` (some figure came from
    no tool), ``timed_out`` (the check did not finish) or ``no_figures``
    (nothing to check, no share)."""
    figures = list(grounding.get("figures") or [])
    if grounding.get("state") != "checked":
        return {"unverified_share": None, "grounding_outcome": "timed_out"}
    if not figures:
        return {"unverified_share": None, "grounding_outcome": "no_figures"}
    bad = sum(1 for f in figures if f.get("status") != "verified")
    share = bad / len(figures)
    return {"unverified_share": share, "grounding_outcome": "flagged" if bad else "ok"}


def asked_date(text: str, today: date) -> date | None:
    """The past day a question asks about (CHAT-GRND-9), or None: the
    first ISO or written date in ``text`` that lies before ``today``."""
    for found in read_days(text or ""):
        if found.exact is not None and found.exact < today:
            return found.exact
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


def default_sessions_since(at: datetime, now: datetime) -> int | None:
    """Sessions of the ``SYNC_EXCHANGE`` calendar that closed after ``at``
    and at or before ``now`` (CHAT-GRND-20). None when unknown."""
    from stonks.scheduling.calendar import (
        CalendarRangeError,
        UnknownCalendarError,
        calendar_for_exchange,
    )

    if now <= at:
        return 0
    try:
        sessions = calendar_for_exchange(SYNC_EXCHANGE).sessions(at.date(), now.date())
    except (UnknownCalendarError, CalendarRangeError, ValueError):
        return None
    return sum(1 for s in sessions if at < s.close <= now)


# ---- figures -----------------------------------------------------------------------


@dataclass(frozen=True)
class _Pools:
    """The money figures of the turn a wrong total may have added up, each
    list in order."""

    paper: Sequence[float]
    live: Sequence[float]
    by_currency: Mapping[str, Sequence[float]]

    @classmethod
    def of(cls, facts: Sequence[Fact]) -> _Pools:
        sizes: dict[str, set[float]] = {}
        for f in facts:
            if f.currency and f.value:
                sizes.setdefault(f.currency, set()).add(f.size)
        return cls(
            sorted({f.size for f in facts if f.mode == "PAPER" and f.value})[:500],
            sorted({f.size for f in facts if f.mode == "LIVE" and f.value}),
            {code: sorted(held) for code, held in sizes.items()},
        )

    @property
    def currencies(self) -> list[str]:
        return sorted(self.by_currency)


def _figures(
    visible: str,
    days: Sequence[DaySpan],
    tools: Sequence[ToolData],
    walk: Walk,
    user_texts: Sequence[str],
    files: Sequence[tuple[str, str]],
    cfg: GroundingSettings,
) -> list[dict[str, Any]]:
    """Every figure of the answer with its status and where it came from."""
    attached = as_tools(files)
    sources = [*tools, *attached]
    held = walk_tools(attached, first=len(tools))
    names = Names(walk.names, held.names)
    facts = [*told_facts(walk, names), *told_facts(held, names)]
    index = FigureIndex(facts, walk_texts(user_texts))
    pools = _Pools.of(walk.facts)
    taken = [*((d.start, d.end) for d in days), *index_names(visible), *names.numbered(visible)]
    mentions = extract_numbers(blank(visible, taken))
    spans = time_spans(visible)
    said = [m for m in mentions if m.start not in spans and not _free(m, cfg)]
    claims = {c.mention.start: c for c in read_claims(visible, said, names, days)}
    out: list[dict[str, Any]] = []
    previous_end = 0
    for mention in mentions:
        clause_from, previous_end = previous_end, mention.start + len(mention.text)
        claim = claims.get(mention.start)
        if claim is not None:
            bound = index.bind(claim)
            doubtful = bound is None or (bound.mismatch and not index.denies(claim, bound))
            if doubtful and index.person_said(claim):
                continue  # the person's own number
        else:
            # "the last 30 days" says how long: it is a figure only when a tool says so
            bound = None if _free(mention, cfg) else index.span(mention)
            if bound is None:
                continue
        figure: dict[str, Any] = {
            "text": mention.text,
            "occurrence": _occurrence(visible, mention.text, mention.start),
        }
        money = _money(visible, mention, clause_from)
        if bound is None:
            figure.update(_no_source(visible, mention, clause_from, pools, money=money))
        else:
            fact = bound.fact
            figure["source"] = _source(sources[fact.tool], fact)
            if bound.mismatch is not None:
                figure.update(status="unverified", mismatch=bound.mismatch.as_dict())
            else:
                label = _currency_label(visible, mention, pools.currencies)
                figure.update(_checked(fact, walk.issues, label, pools, mention, money=money))
        out.append(figure)
    return out


def _checked(
    fact: Fact,
    issues: Sequence[Issue],
    label: str | None,
    pools: _Pools,
    mention: NumberMention,
    *,
    money: bool,
) -> dict[str, Any]:
    """The status of a figure that is what its source says it is: verified,
    unless its data has a gap or its currency is wrong or not said."""
    issue = _issue_of(fact, issues)
    if issue is not None:
        return {"status": "data_quality", "reason": issue.reason, "link": issue.link}
    if fact.currency and label and label != fact.currency:
        why = f"Labelled {label}, the Stonks figure is in {fact.currency}."
        return {"status": "mixed_currency", "reason": why}
    amount = money and not mention.percent and fact.unit in ("money", "any")
    if fact.currency and not label and amount and len(pools.currencies) > 1:
        why = f"Currency not stated: this answer mixes {', '.join(pools.currencies)}."
        return {"status": "mixed_currency", "reason": why}
    return {"status": "verified"}


def _no_source(
    text: str, mention: NumberMention, clause_from: int, pools: _Pools, *, money: bool
) -> dict[str, Any]:
    """The status of a figure no result and no file holds."""
    if _sums_modes(pools.paper, pools.live, mention):
        return {"status": "mixed_modes"}
    if _sums_currencies(pools.by_currency, mention):
        return {"status": "mixed_currency", "reason": "Not added up: different currencies."}
    if not money:
        return {"status": "unverified"}
    kind = _compute_kind(text, mention, clause_from)
    return {
        "status": "not_from_stonks",
        "computable": {"kind": kind, "args": {"figure": mention.text}},
    }


def _visible(text: str) -> str:
    """The answer with code and link targets blanked, the same length: the
    console marks only text it renders outside code."""
    out = _CODE.sub(lambda m: " " * len(m.group(0)), text or "")
    return _LINK_TARGET.sub(lambda m: "]" + " " * (len(m.group(0)) - 1), out)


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


def _compute_kind(text: str, mention: NumberMention, clause_from: int) -> str:
    """The compute tool's kind for a derived money figure (CHAT-GRND-15)."""
    clause = text[clause_from : mention.start]
    for kind, words in _COMPUTE_KINDS:
        if words.search(clause):
            return kind
    return "position_value"


def _issue_of(fact: Fact, issues: Sequence[Issue]) -> Issue | None:
    """The data-quality finding a matched figure rests on (CHAT-GRND-17):
    one about its ticker anywhere in the turn, or one about its tool call."""
    for issue in issues:
        if issue.ticker is None and issue.tool == fact.tool:
            return issue
        if issue.ticker is not None and issue.ticker == fact.ticker:
            return issue
    return None


def _currency_label(text: str, mention: NumberMention, seen: Sequence[str] = ()) -> str | None:
    """The currency a figure is written with: a sign, or a currency code
    just before or after it (CHAT-GRND-18). A code counts when it is a known
    currency or one the turn's data uses, so a ticker is never a label."""
    for sign, code in _SIGNS.items():
        if sign in mention.text:
            return code
    before = _CODE_BEFORE.search(text[max(0, mention.start - 4) : mention.start])
    end = mention.start + len(mention.text)
    after = _CODE_AFTER.search(text[end : end + 4])
    for found in (before, after):
        if found and (found.group(1) in CURRENCY_CODES or found.group(1) in seen):
            return found.group(1)
    return None


def _sums_currencies(by_currency: Mapping[str, Sequence[float]], mention: NumberMention) -> bool:
    """Whether the figure adds figures of two currencies (CHAT-GRND-18)."""
    codes = sorted(by_currency)
    for i, a in enumerate(codes):
        for b in codes[i + 1 :]:
            if _sums_modes(by_currency[a][:500], by_currency[b], mention):
                return True
    return False


def _source(data: ToolData, fact: Fact) -> dict[str, Any]:
    """Where a figure came from: the tool card or the file, and the ticker,
    measure, day and value it has there."""
    # "value" or "result" says nothing about what the figure is
    field = fact.field if fact.field not in BARE_KEYS else None
    held: dict[str, Any] = {"ticker": fact.ticker, "row": fact.row, "field": field or None}
    label = measures.label_of(fact.measures)
    if label is not None:
        held["measure"] = {"id": label[0], "label": label[1]}
    if fact.day is not None:
        held["day"] = fact.day.isoformat()
    if not fact.worded or fact.moved:
        value = fact.moved * fact.value if fact.worded else fact.value
        held.update(value=value, currency=fact.currency)
        held["unit"] = None if fact.unit == "any" else fact.unit
    named = {k: v for k, v in held.items() if v is not None}
    if data.file is not None:
        return {
            "toolCallId": None,
            "tool": FILE_LABEL,
            "key": data.file,
            "asOf": None,
            "file": data.file,
            **named,
        }
    return {
        "toolCallId": data.tool_call_id,
        "tool": catalog.label(data.tool),
        "key": _key(data),
        "asOf": fact.as_of,
        **named,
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
    walk: Walk,
    tools: Sequence[ToolData],
    now: datetime,
    behind: SessionsBehind,
    sync: Mapping[str, Any] | None,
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
    if sync is not None and sync["stale"]:
        return {"kind": "broker_sync", "at": sync["at"]}
    return None


def _broker_sync(walk: Walk, now: datetime, since: SessionsSince) -> dict[str, Any] | None:
    """The oldest broker sync the turn's data rests on (CHAT-GRND-20): it is
    stale when it failed or a session closed after it."""
    if not walk.syncs:
        return None
    oldest = min(at for at, _ in walk.syncs)
    failed = any(f for _, f in walk.syncs)
    try:
        closed = since(oldest, now)
    except Exception:  # a calendar problem never breaks the answer
        closed = None
    old = now - oldest > SYNC_MAX_AGE if closed is None else closed > 0
    return {"at": int(oldest.timestamp() * 1000), "failed": failed, "stale": failed or old}


# ---- the model's training cutoff -----------------------------------------------------


def _cutoff_notes(tools: Sequence[ToolData], cutoff: date | None) -> list[dict[str, Any]]:
    """Each backtest or lab window of the turn against the model's training
    cutoff (CHAT-GRND-19): a window that starts after it is clean of what the
    model remembers, one that starts before is not."""
    if cutoff is None:
        return []
    notes: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for data in tools:
        if data.tool not in BACKTEST_TOOLS and "backtest" not in data.tool:
            continue
        result = data.result.get("result") if isinstance(data.result, dict) else None  # pyright: ignore[reportUnknownMemberType]
        found = result if isinstance(result, dict) else {}  # pyright: ignore[reportUnknownVariableType]
        sources: tuple[Mapping[str, Any], ...] = (data.arguments, found)  # pyright: ignore[reportUnknownVariableType]
        start = _first_day(sources, _WINDOW_START)
        if start is None:
            continue
        end = _first_day(sources, _WINDOW_END)
        key = (start.isoformat(), end.isoformat() if end else "")
        if key in seen:
            continue
        seen.add(key)
        notes.append(
            {
                "tool": catalog.label(data.tool),
                "start": key[0],
                "end": key[1] or None,
                "cutoff": cutoff.isoformat(),
                "after": start > cutoff,
            }
        )
    return notes


def _first_day(sources: Sequence[Mapping[str, Any]], keys: Sequence[str]) -> date | None:
    """The first day any of ``keys`` holds, arguments before the result."""
    for source in sources:
        for key in keys:
            found = parse_time(source.get(key))
            if found is not None:
                return found.date()
    return None


# ---- dates and events ----------------------------------------------------------------


def _memory_claims(
    text: str,
    days: Sequence[DaySpan],
    tools: Sequence[ToolData],
    user_texts: Sequence[str],
    cutoff: date | None,
) -> list[dict[str, Any]]:
    """Dates and named events nothing in the turn holds (CHAT-GRND-10)."""
    haystack = "\n".join(
        [*(json.dumps(t.result, default=str, ensure_ascii=False) for t in tools), *user_texts]
    )
    known = read_days(haystack)
    known_days = {d.exact for d in known if d.exact is not None}
    known_months = {(d.year, d.month) for d in known if d.year is not None}
    known_years = {int(y) for y in re.findall(r"(?<!\d)((?:19|20)\d{2})(?!\d)", haystack)}
    lowered = haystack.lower()
    claims: list[tuple[int, str]] = []
    spans: list[tuple[int, int]] = []
    for m in _EVENT.finditer(text):
        phrase = m.group(0).strip()
        spans.append((m.start(), m.end()))
        if phrase.lower() not in lowered:
            claims.append((m.start(), phrase))
    for day in days:
        spans.append((day.start, day.end))
        if day.year is None:
            continue  # "14 December" leaves the year to the reader
        held = day.exact in known_days if day.day else (day.year, day.month) in known_months
        if not held:
            claims.append((day.start, text[day.start : day.end]))
    if cutoff is not None:
        for m in _YEAR.finditer(text):
            if any(s <= m.start() < e for s, e in spans):
                continue
            year = int(m["y"])
            if year > cutoff.year and year not in known_years:
                claims.append((m.start(), m["y"]))
    claims.sort()
    return [{"text": t, "occurrence": _occurrence(text, t, start)} for start, t in claims]
