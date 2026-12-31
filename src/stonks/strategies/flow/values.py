"""Block values: what each block says for a sample of names, as you edit
(REQ-FLOW-LIVE-1 to -5, -11, docs/design/visual-studio.md section 10).

Pure: the caller hands over the bars of a few names, and nothing here opens
the lake or a vendor. It runs in the preview worker process (FLOW12).

What a value may be (REQ-FLOW-LIVE-3): a number a Measure block gives, a yes
or no, how many names say yes, what would be held, free places and turnover.
Never a return, a ratio of returns, a drop or a curve of money.

Measure and condition values are the values the backtest and the trading
run use (:mod:`stonks.strategies.rules.series`). Holdings are replayed day by
day over the sample only, so they say "among these 20 stocks" and are never
the strategy's own decision (REQ-FLOW-LIVE-11).

A broken block leaves every block that does not depend on it with its value
(REQ-FLOW-LIVE-5).
"""

from __future__ import annotations

import hashlib
import json
import math
from collections import OrderedDict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Literal

import numpy as np
from pydantic import TypeAdapter

from stonks.core.interval import Interval
from stonks.strategies.flow.base import Node, RulesDraft
from stonks.strategies.flow.checking import Check, check
from stonks.strategies.flow.measure import CompanyFigure
from stonks.strategies.flow.rules_v1 import nodes_of
from stonks.strategies.flow.trace import Blocked, Day, Decision, Pairs, SoldWhy, Tracer
from stonks.strategies.flow.words import Words
from stonks.strategies.rules.company import CompanyFigures, CompanyReports
from stonks.strategies.rules.gate import NO_FILTER, GateDays
from stonks.strategies.rules.indicators import window_bars
from stonks.strategies.rules.interpreter import window_size
from stonks.strategies.rules.longer import period_ids
from stonks.strategies.rules.rhythm import decides_on
from stonks.strategies.rules.score import aligned
from stonks.strategies.rules.series import (
    NameBars,
    Pair,
    measure_series,
    rule_series,
    score_pairs,
    truth_series,
)
from stonks.strategies.rules.sizing import own_weights
from stonks.strategies.rules.spec import (
    Condition,
    FundamentalIndicator,
    Indicator,
    RuleSpec,
    ScoreIndicator,
    ScoreSizing,
    VolatilitySizing,
)

#: Bars shown and replayed: about two years of days (design section 10).
SHOWN_BARS = 500

#: Why a block has no value for the chosen name and day.
Reason = Literal[
    "warming_up",
    "not_published",
    "stale",
    "missing",
    "not_member",
    "unfinished",
    "upstream",
    "error",
    "not_used",
    "off",
]

#: The five reasons a value of the stock shown can be unknown on the day
#: (REQ-FLOW-TIME-4, design section 9). The others are about the flow.
DATA_REASONS: tuple[Reason, ...] = ("warming_up", "not_published", "stale", "missing", "not_member")

#: Calendar days a last price may be older than the day shown before it is stale.
STALE_DAYS = 7

#: Bars a measure series is kept in. A step to the day before or after reads
#: the same kept pieces, so it works out almost nothing (REQ-FLOW-TRACE-4).
#: Half the bars shown: a longer piece works out bars nobody sees, a shorter
#: one makes more calls (REQ-FLOW-SPEED-2).
CHUNK = 256

REASONS: dict[str, Words] = {
    "warming_up": Words(
        "Warming up: not enough candles yet on this day.",
        "Προθέρμανση: δεν υπάρχουν ακόμη αρκετά κεριά αυτή την ημέρα.",
    ),
    "not_published": Words(
        "Not published yet: no report out by this day gives this figure.",
        "Δεν έχει δημοσιευτεί ακόμη: καμία έκθεση που είχε βγει ως αυτή την ημέρα δεν δίνει αυτό το στοιχείο.",
    ),
    "stale": Words(
        "Stale: the last price of this stock is more than a week older than this day.",
        "Παλιά τιμή: η τελευταία τιμή αυτής της μετοχής είναι πάνω από μία εβδομάδα παλαιότερη από αυτή την ημέρα.",
    ),
    "missing": Words(
        "Missing: Stonks has no prices of this stock on this day.",
        "Λείπει: το Stonks δεν έχει τιμές αυτής της μετοχής αυτή την ημέρα.",
    ),
    "not_member": Words(
        "Not a member: the strategy could not choose this stock on this day.",
        "Εκτός λίστας: η στρατηγική δεν μπορούσε να επιλέξει αυτή τη μετοχή αυτή την ημέρα.",
    ),
    "unfinished": Words(
        "Finish this step to see its values.",
        "Ολοκληρώστε αυτό το βήμα για να δείτε τις τιμές του.",
    ),
    "upstream": Words(
        "Waits for a step before it that has a problem.",
        "Περιμένει ένα προηγούμενο βήμα που έχει πρόβλημα.",
    ),
    "error": Words(
        "Stonks could not work this step out. The other steps keep their values.",
        "Το Stonks δεν μπόρεσε να υπολογίσει αυτό το βήμα. Τα άλλα βήματα κρατούν τις τιμές τους.",
    ),
    "not_used": Words(
        "Not used: this step does not reach Holdings.",
        "Δεν χρησιμοποιείται: αυτό το βήμα δεν φτάνει στις Θέσεις.",
    ),
    "off": Words(
        "Off: the strategy runs without this step.",
        "Κλειστό: η στρατηγική τρέχει χωρίς αυτό το βήμα.",
    ),
}

AMONG = Words("among these {n} stocks", "ανάμεσα σε αυτές τις {n} μετοχές")

#: What a block value is. Nothing here is a performance figure (P2).
ValueKind = Literal["number", "yes_no", "picks", "holdings", "names"]

_INDICATOR: TypeAdapter[Any] = TypeAdapter(Indicator)
_CONDITION: TypeAdapter[Any] = TypeAdapter(Condition)


class Cancelled(Exception):
    """A newer edit replaced this preview."""


@dataclass(frozen=True)
class TradeBook:
    """What a test held when it decided to buy: the facts of that run."""

    #: The names held as the day began, the ones sold on it included.
    held: tuple[str, ...]
    #: Of those, the ones the same day's decisions sold.
    sold: tuple[str, ...]


@dataclass(frozen=True)
class TradeOfTest:
    """The stock shown was bought by a test on the decision of the day
    (REQ-FLOW-TRACE-2). The replay starts with nothing held, so alone it
    could say the places were full for a trade the test made."""

    #: ``None`` for a test that kept no book: the reason then names no places.
    book: TradeBook | None
    #: The names given are every name of the test, so a rank among them is
    #: the test's own.
    whole: bool = True
    #: The rules the test ran, when the draft trades differently now.
    document: Mapping[str, Any] | None = None


@dataclass(frozen=True)
class ValuesRequest:
    """Everything one preview needs. ``names`` holds the bars of the sample
    up to the chosen day, the chosen name among them."""

    document: Mapping[str, Any]
    names: Sequence[NameBars]
    ticker: str
    shown_bars: int = SHOWN_BARS
    #: The day asked for, ISO, or the start of its last candle when a candle is
    #: shorter than a day. A last bar more than ``STALE_DAYS`` before it is stale.
    day: str | None = None
    #: The names the strategy could choose on the day, or ``None`` when not known.
    members: frozenset[str] | None = None
    #: The reports of the names, by ticker, when the flow reads a company
    #: figure. A name without any has published nothing.
    reports: Mapping[str, CompanyReports] = field(default_factory=dict)
    #: Give the prices of ``ticker`` after the day ("Show what happened
    #: next", REQ-FLOW-TRACE-5). Values never read them.
    later: bool = False
    #: The trade of a test to explain.
    tested: TradeOfTest | None = None
    #: What the market filter said, when the flow has one. Without it such a
    #: flow has no holdings to show: leaving the filter out would call names
    #: bought that a test holds back.
    market: GateDays | None = None


@dataclass
class SeriesCache:
    """Measure series kept between previews, so a change works out only the
    block it touches and the blocks after it (REQ-FLOW-SPEED-2). Keyed by the
    fingerprint of the bars up to the last day a preview may read, the
    indicator, the window and the first bar of a piece of ``CHUNK`` bars."""

    most: int = 8192
    items: OrderedDict[tuple[str, str, int, int], Pair] = field(default_factory=OrderedDict)
    fingerprints: dict[int, str] = field(default_factory=dict)

    def fingerprint(self, bars: NameBars) -> str:
        key = id(bars)
        known = self.fingerprints.get(key)
        if known is not None:
            return known
        digest = hashlib.blake2b(digest_size=16)
        digest.update(bars.ticker.encode())
        digest.update(bars.timestamps.tobytes())
        for column in sorted(bars.raw):
            digest.update(bars.raw[column].tobytes())
        for factor in (bars.adjustment.price, bars.adjustment.volume):
            digest.update(b"-" if factor is None else factor.tobytes())
        self.fingerprints[key] = digest.hexdigest()
        return self.fingerprints[key]

    def get(self, key: tuple[str, str, int, int]) -> Pair | None:
        pair = self.items.get(key)
        if pair is not None:
            self.items.move_to_end(key)
        return pair

    def put(self, key: tuple[str, str, int, int], pair: Pair) -> None:
        self.items[key] = pair
        while len(self.items) > self.most:
            self.items.popitem(last=False)


def block_values(
    request: ValuesRequest,
    *,
    cache: SeriesCache | None = None,
    cancelled: Callable[[], bool] = lambda: False,
) -> dict[str, Any]:
    """The value of every block for ``request.ticker`` on ``request.day``
    (default: its last bar), and the counts over the sample. The bars may go
    past the day, up to the last day a preview may read: every value stops
    at the day, and later bars only serve "Show what happened next" and the
    next signal. Plain JSON data."""
    cache = cache if cache is not None else SeriesCache()
    cache.fingerprints.clear()
    result = check(dict(request.document))
    full = {n.ticker: n for n in request.names if len(n)}
    cut = (
        {t: b.upto(b.count_upto(request.day)) for t, b in full.items()}
        if request.day
        else dict(full)
    )
    names = [b for b in cut.values() if len(b)]
    chosen = next((n for n in names if n.ticker == request.ticker), None)
    answer = _Work(request, result, names, chosen, cache, cancelled, full=full).run()
    tested = request.tested
    if tested is not None and tested.document is not None:
        # The rules changed since the test: the blocks show the rules as they
        # are now, and the reason is the test's own, by the rules it ran.
        then = replace(
            request,
            document=tested.document,
            tested=replace(tested, document=None),
            later=False,
            market=NO_FILTER,  # the buy is a fact: the filter let it through
        )
        answer["trace"] = block_values(then, cache=cache, cancelled=cancelled)["trace"]
    return answer


class _Work:
    def __init__(
        self,
        request: ValuesRequest,
        result: Check,
        names: list[NameBars],
        chosen: NameBars | None,
        cache: SeriesCache,
        cancelled: Callable[[], bool],
        *,
        full: Mapping[str, NameBars] | None = None,
    ) -> None:
        self.request = request
        #: Each name's bars up to the last day a preview may read.
        self.full: Mapping[str, NameBars] = full or {}
        self.result = result
        self.names = names
        self.chosen = chosen
        self.cache = cache
        self.cancelled = cancelled
        self.values: dict[str, dict[str, Any]] = {}
        self.worked_out: list[str] = []
        #: block id -> ticker -> its series (a Pair of a Measure)
        self.measures: dict[str, dict[str, Pair]] = {}
        #: block id -> ticker -> truth (a condition)
        self.truths: dict[str, dict[str, np.ndarray]] = {}
        #: The decision about the stock shown, from the holdings replay.
        self.day: Day | None = None
        #: The market filter held back every new buy of the days shown.
        self.market_shut = False
        #: ticker -> its rule at every bar shown, from the holdings replay.
        self.rules: dict[str, Any] = {}
        #: The scores of measures that have no block of their own.
        self.hidden: dict[str, dict[str, Pair]] = {}
        self.companies: dict[str, CompanyFigures] = {}
        self.nodes: Mapping[str, Node] = {}

    # ---- the whole preview -----------------------------------------------------

    def run(self) -> dict[str, Any]:
        document = self.result.document
        days = self._days()
        if document is None:
            return self._answer(days)
        broken = {p.blocks[0] for p in self.result.problems if p.blocks and p.weight != "warning"}
        unused = set(self.result.unused)
        for b in document.blocks:
            if b.off:
                self.values[b.id] = _empty(b.id, "off")
        document = document.switched_on()
        nodes = nodes_of(document, skip=broken)
        self.nodes = nodes
        indicators = self._indicators(nodes)
        window = self._window(indicators)
        for b in document.blocks:
            if b.id in nodes:
                continue
            reason: Reason = "unfinished" if b.id in broken else "upstream"
            self.values[b.id] = _empty(b.id, reason)
        # what a score or a condition reads comes first
        in_order = sorted(nodes.values(), key=_reads_others)
        for node in in_order:
            self._check_cancel()
            try:
                if isinstance(indicators.get(node.id), ScoreIndicator):
                    self._score(node, indicators[node.id])
                elif node.id in indicators:
                    self._measure(node, indicators[node.id], window)
                elif node.block.condition(node) is not None:
                    self._condition(node)
            except Cancelled:
                raise
            except Exception:
                self.values[node.id] = _empty(node.id, "error")
            if node.id in unused and node.id in self.values:
                self.values[node.id]["not_used"] = True
        for node in nodes.values():
            if "names" in node.block.outputs:
                self.values[node.id] = {
                    **_empty(node.id, None, kind="names"),
                    "count": {"yes": len(self.names), "of": len(self.names)},
                }
        self._across(nodes)
        self._decisions(nodes, self.result.rules)
        self._known(nodes)
        for node in nodes.values():
            self.values.setdefault(node.id, _empty(node.id, "unfinished"))
        return self._answer(days)

    def _check_cancel(self) -> None:
        if self.cancelled():
            raise Cancelled

    def _days(self) -> list[str]:
        if self.chosen is None:
            return []
        stamps = self.chosen.timestamps[-self.request.shown_bars :]
        return [str(s)[:10] for s in stamps.astype("datetime64[D]")]

    def _start(self, bars: NameBars) -> int:
        return max(0, len(bars) - self.request.shown_bars)

    # ---- Measure blocks ----------------------------------------------------------

    def _indicators(self, nodes: Mapping[str, Node]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for node in nodes.values():
            if "number" not in node.block.outputs:
                continue
            try:
                raw = node.block.indicator_of(node)
                if raw is not None:
                    out[node.id] = _INDICATOR.validate_python({"id": node.id, **raw})
            except Exception:
                self.values[node.id] = _empty(node.id, "error")
        return out

    def _window(self, indicators: Mapping[str, Any]) -> int:
        """The window a test of this strategy reads (``window_size``)."""
        rules = self.result.rules
        if rules is not None:
            return window_size(rules)
        need = max((window_bars(i) for i in indicators.values()), default=1)
        return need + 1

    def _series(self, ind: Any, bars: NameBars, window: int, start: int) -> tuple[Pair, bool]:
        """A measure's series over ``bars`` from ``start``, put together from
        pieces of ``CHUNK`` bars kept in the cache, or worked out and kept;
        and whether any piece was worked out now. A piece is worked out on
        the bars up to the last day a preview may read: a value never reads
        a later bar, so it is the value at the day."""
        company = None
        if isinstance(ind, FundamentalIndicator):
            company = self._company(bars.ticker)
        whole = self.full.get(bars.ticker)
        if whole is None or len(whole) < len(bars):
            whole = bars
        end = len(bars)
        if end <= start:
            return measure_series(ind, bars, window, start=start, company=company), False
        spelled = json.dumps(ind.model_dump(mode="json", exclude={"id"}), sort_keys=True)
        print_ = self.cache.fingerprint(whole)
        if company is not None:
            print_ = f"{print_}:{company.reports.fingerprint}"
            window = 0  # a report's figure is the same in every window
        first = (start // CHUNK) * CHUNK
        starts = list(range(first, end, CHUNK))
        kept = {lo: self.cache.get((print_, spelled, window, lo)) for lo in starts}
        absent = [lo for lo in starts if kept[lo] is None]
        fresh = bool(absent)
        if absent:
            # one call from the first piece missing to the last: calls cost
            # more than bars
            since, until = absent[0], absent[-1] + CHUNK
            run = measure_series(ind, whole, window, start=since, stop=until, company=company)
            for lo in range(since, until, CHUNK):
                part = slice(lo - since, lo - since + CHUNK)
                pair = Pair(run.previous[part].copy(), run.current[part].copy())
                self.cache.put((print_, spelled, window, lo), pair)
                kept[lo] = pair
        pieces = [pair for lo in starts if (pair := kept[lo]) is not None]
        if len(pieces) == 1:
            current, previous = pieces[0].current, pieces[0].previous
        else:
            current = np.concatenate([p.current for p in pieces])
            previous = np.concatenate([p.previous for p in pieces])
        lo, hi = start - first, end - first
        return Pair(previous[lo:hi], current[lo:hi]), fresh

    def _company(self, ticker: str) -> CompanyFigures:
        """The reports of ``ticker``, shared by the figures of this preview."""
        if ticker not in self.companies:
            reports = self.request.reports.get(ticker) or CompanyReports(ticker)
            document = self.result.document
            every = None if document is None else Interval.parse(document.decides.interval)
            self.companies[ticker] = CompanyFigures(reports, every)
        return self.companies[ticker]

    def _measure(self, node: Node, ind: Any, window: int) -> None:
        per_name: dict[str, Pair] = {}
        fresh = False
        for bars in self.names:
            self._check_cancel()
            pair, new = self._series(ind, bars, window, self._start(bars))
            fresh = fresh or new
            per_name[bars.ticker] = pair
        if fresh:
            self.worked_out.append(node.id)
        self.measures[node.id] = per_name
        value = _empty(node.id, None, kind="number")
        pair = per_name.get(self.request.ticker)
        if pair is None:
            value.update(reason="missing")
        else:
            value["chart"] = [_number(v) for v in pair.current]
            current = _number(pair.current[-1]) if len(pair.current) else None
            value["value"] = current
            if current is None:
                figure = isinstance(ind, FundamentalIndicator)
                value["reason"] = "not_published" if figure else "warming_up"
            elif self._stale():
                value["reason"] = "stale"
            value["rows"] = []
        self.values[node.id] = value

    def _members(self, names: Mapping[str, Any]) -> list[str]:
        """The names the strategy could choose, of ``names``."""
        members = self.request.members
        return [t for t in names if members is None or t in members]

    def _score(self, node: Node, ind: ScoreIndicator) -> None:
        """Every name of a day against the others: only the names a strategy
        could choose are compared (REQ-FLOW-BLOCK-3)."""
        base = self.measures.get(ind.of)
        if base is None:
            self.values[node.id] = _empty(node.id, "upstream", kind="number")
            return
        bars = {b.ticker: b for b in self.names}
        stamps = {t: bars[t].timestamps[self._start(bars[t]) :] for t in self._members(bars)}
        found = score_pairs(ind.how, stamps, base)
        for t in bars:
            if t not in found:
                none = np.full(len(base[t].current), np.nan)
                found[t] = Pair(none, none)
        self.measures[node.id] = found
        value = _empty(node.id, None, kind="number")
        mine = found.get(self.request.ticker)
        if mine is None:
            value.update(reason="missing")
        else:
            value["chart"] = [_number(v) for v in mine.current]
            value["value"] = _number(mine.current[-1]) if len(mine.current) else None
            if self._outside():
                value["reason"] = "not_member"
            elif value["value"] is None:
                value["reason"] = self.values[ind.of].get("reason") or "warming_up"
            elif self._stale():
                value["reason"] = "stale"
            day = self.chosen.timestamps[-1:] if self.chosen is not None else None
            if day is not None and len(day):
                of = list(stamps)
                row = aligned([stamps[t] for t in of], [found[t].current for t in of], day)[0]
                skipped = int(np.isnan(row).sum())
                value["count"] = {"yes": len(of) - skipped, "unknown": skipped, "of": len(of)}
        value["scope"] = AMONG.fill(n=len(stamps)).__dict__
        value["rows"] = []
        self.values[node.id] = value

    # ---- one answer for the whole market, and the rhythm ------------------------

    def _across(self, nodes: Mapping[str, Node]) -> None:
        """The market checks and the schedule, on each day shown."""
        for node in nodes.values():
            outputs = set(node.block.outputs)
            if "market" not in outputs and "days" not in outputs:
                continue
            value = _empty(node.id, None, kind="yes_no")
            if self.chosen is None or not len(self.chosen):
                value["reason"] = "missing"
                self.values[node.id] = value
                continue
            days = self.chosen.timestamps[self._start(self.chosen) :]
            if "days" in outputs:
                every = node.settings.every
                due = [self._due(every, self.request.ticker, d) for d in days]
                value["chart"], value["value"] = due, due[-1]
            else:
                self._market_value(node, days, value)
            self.values[node.id] = value

    def _due(self, every: Any, ticker: str, day: np.datetime64) -> bool:
        document = self.result.document
        interval = Interval.parse("1d" if document is None else document.decides.interval)
        at = day.astype("datetime64[us]").item()
        return decides_on(every, ticker, None, at, interval)

    def _market_value(self, node: Node, days: np.ndarray, value: dict[str, Any]) -> None:
        if "says" in node.inputs:
            truths = self.truths.get(node.inputs["says"].id)
            if truths is None:
                value.update(reason="upstream")
                return
            bars = {b.ticker: b for b in self.names}
            stamps = {t: bars[t].timestamps[self._start(bars[t]) :] for t in self._members(bars)}
            yes, known = votes_on(stamps, truths, days)
            enough = [
                None if not n else bool(y >= node.settings.at_least * n)
                for y, n in zip(yes, known, strict=True)
            ]
            value["chart"], value["value"] = enough, enough[-1]
            if enough[-1] is None:
                value["reason"] = "warming_up"
            value["count"] = {
                "yes": int(yes[-1]),
                "unknown": len(stamps) - int(known[-1]),
                "of": len(stamps),
            }
            value["scope"] = AMONG.fill(n=len(stamps)).__dict__
            return
        gate, draft = self.request.market, RulesDraft()
        node.block.into_rules(node, draft)
        mine = (draft.regime or {}).get("conditions", [])
        if gate is None:
            # the filter could not be worked out, or its rules are unfinished
            value["reason"] = "unfinished" if self.result.rules is None else "error"
            return
        rules = self.result.rules
        whole = [] if rules is None or rules.regime is None else rules.regime.conditions
        value["value"] = not any(s in gate.signs for s in mine)
        if len(whole) == len(mine):
            value["chart"] = [d not in gate.shut for d in days]

    # ---- when each value became known (REQ-FLOW-TIME-1) -------------------------

    def _known(self, nodes: Mapping[str, Node]) -> None:
        """Every value carries the time it became known, no earlier than the
        latest of what it reads, and the note of figures loaded later."""
        if self.chosen is None or not len(self.chosen):
            return
        stamps = self.chosen.timestamps
        last = stamps[-1]
        known: dict[str, np.datetime64] = {}
        later: dict[str, bool] = {}
        for node in sorted(nodes.values(), key=_depth):
            at = [known[n.id] for n in node.inputs.values() if n.id in known]
            corrected = any(later.get(n.id, False) for n in node.inputs.values())
            if "names" in node.block.outputs:
                continue  # a list, no value of a day
            if node.id in self.measures and "score" not in node.block.outputs:
                at = [_known_at(stamps, getattr(node.settings, "every", None))]
                if isinstance(node.block, CompanyFigure):
                    reports = self.request.reports.get(self.request.ticker)
                    day = last.astype("datetime64[D]").item()
                    if reports is not None:
                        out = reports.published_by(day)
                        self.values[node.id]["published"] = None if out is None else str(out)
                        corrected = reports.loaded_later(day)
            elif "yes_no" not in node.block.outputs:
                at = [*at, last]  # it reads every name on the day
            known[node.id] = max(at, default=last)
            later[node.id] = corrected
            value = self.values.get(node.id)
            if value is not None:
                value["known_at"] = str(known[node.id].astype("datetime64[s]"))
                value["corrections"] = corrected

    def _stale(self) -> bool:
        """The stock shown has no price within ``STALE_DAYS`` of the day asked for."""
        if self.chosen is None or not len(self.chosen) or not self.request.day:
            return False
        last = self.chosen.timestamps[-1].astype("datetime64[D]")
        asked = np.datetime64(self.request.day[:10], "D")
        return bool((asked - last).astype(int) > STALE_DAYS)

    def _outside(self) -> bool:
        """The stock shown is not among the names the strategy could choose."""
        members = self.request.members
        return members is not None and self.request.ticker not in members

    # ---- condition blocks --------------------------------------------------------

    def _condition(self, node: Node) -> None:
        raw = node.block.condition(node)
        cond = _CONDITION.validate_python(raw)
        reads = {n.id for n in node.inputs.values()}
        missing = [i for i in reads if i not in self.measures]
        if missing:
            self.values[node.id] = _empty(node.id, "upstream", kind="yes_no")
            return
        per_name: dict[str, np.ndarray] = {}
        for bars in self.names:
            self._check_cancel()
            pairs = {i: self.measures[i][bars.ticker] for i in reads}
            per_name[bars.ticker] = truth_series(cond, pairs)
        self.truths[node.id] = per_name
        value = _empty(node.id, None, kind="yes_no")
        value["count"] = _count_yes(per_name)
        truth = per_name.get(self.request.ticker)
        if truth is None:
            value["reason"] = "missing"
        else:
            value["chart"] = [_truth(v) for v in truth]
            value["value"] = _truth(truth[-1]) if len(truth) else None
            if self._outside():
                value["reason"] = "not_member"
            elif value["value"] is None:
                unknown = {self.values.get(i, {}).get("reason") for i in reads}
                published = "not_published" not in unknown or "warming_up" in unknown
                value["reason"] = "warming_up" if published else "not_published"
            elif self._stale():
                value["reason"] = "stale"
        value["rows"] = _limit_rows(node)
        self.values[node.id] = value

    # ---- buy, how much and holdings ---------------------------------------------

    def _decisions(self, nodes: Mapping[str, Node], rules: RuleSpec | None) -> None:
        later = [n for n in nodes.values() if n.id not in self.measures and n.id not in self.truths]
        across = {"names", "number", "yes_no", "market", "days"}
        later = [n for n in later if not set(n.block.outputs) & across]
        if not later:
            return
        if rules is None:
            for node in later:
                self.values[node.id] = _empty(node.id, "unfinished")
            return
        try:
            replay = self._replay(rules)
        except Cancelled:
            raise
        except Exception:
            for node in later:
                self.values[node.id] = _empty(node.id, "error")
            return
        for node in later:
            outputs = set(node.block.outputs)
            kind: ValueKind = "picks" if "picks" in outputs else "holdings"
            value = _empty(node.id, None, kind=kind)
            if "reason" in replay:
                value["reason"] = replay["reason"]
            else:
                value["holdings"] = replay
                value["count"] = {"yes": len(replay["held"]), "of": len(self.names)}
                value["scope"] = AMONG.fill(n=len(self.names)).__dict__
            self.values[node.id] = value

    def _replay(self, rules: RuleSpec) -> dict[str, Any]:
        """Day by day over the sample: which names would be held (an
        estimate, among these names only)."""
        series = {}
        self._hidden_scores(rules)
        for bars in self.names:
            self._check_cancel()
            series[bars.ticker] = rule_series(
                rules,
                bars,
                start=self._start(bars),
                measure=lambda ind, b, window, start: self._series(ind, b, window, start)[0],
                scores={
                    s.id: found[bars.ticker]
                    for s in rules.scores
                    if (found := self.measures.get(s.id) or self.hidden.get(s.id))
                },
            )
        self.rules = series
        if self.chosen is None:
            return {"reason": "missing"}
        days = self.chosen.timestamps[self._start(self.chosen) :]
        tested = self.request.tested
        if tested is not None and tested.document is not None:
            tested = None  # the trade of other rules than these
        market = self.request.market if rules.regime is not None else NO_FILTER
        if market is None:
            raise ValueError("the market filter was not worked out")
        found = _replay(
            rules,
            self.names,
            series,
            days,
            self.request.ticker,
            tested,
            self.request.members,
            market,
        )
        self.day = found.pop("_day")
        self.market_shut = found.pop("_market_shut")
        return found

    def _hidden_scores(self, rules: RuleSpec) -> None:
        """The scores a block brings with it, like the gap of a pair."""
        window = window_size(rules)
        for score in rules.scores:
            if score.id in self.measures:
                continue
            ind = next(i for i in rules.indicators if i.id == score.of)
            bars = {b.ticker: b for b in self.names}
            base = {t: self._series(ind, b, window, self._start(b))[0] for t, b in bars.items()}
            stamps = {t: bars[t].timestamps[self._start(bars[t]) :] for t in self._members(bars)}
            found = score_pairs(score.how, stamps, base)
            for t, pair in base.items():
                if t not in found:
                    none = np.full(len(pair.current), np.nan)
                    found[t] = Pair(none, none)
            self.hidden[score.id] = found

    # ---- the day view: prices, signals and why -------------------------------------

    def _prices(self) -> tuple[list[float | None], dict[str, Any] | None]:
        """The adjusted closes of the stock shown over the days shown, and
        after the day up to the last day a preview may read when asked."""
        chosen = self.chosen
        if chosen is None or "close" not in chosen.raw:
            return [], None
        whole = self.full.get(chosen.ticker, chosen)
        factor = whole.adjustment.price
        close = whole.raw["close"]
        adjusted = close if factor is None else close * (factor / factor[-1])
        start, end = self._start(chosen), len(chosen)
        shown = [_number(float(v)) for v in adjusted[start:end]]
        if not self.request.later:
            return shown, None
        stamps = whole.timestamps[end:].astype("datetime64[D]")
        return shown, {
            "days": [str(s) for s in stamps],
            "prices": [_number(float(v)) for v in adjusted[end:]],
        }

    def _signals(self) -> tuple[str | None, str | None]:
        """The buy signals of the stock shown before and after the day."""
        chosen, rules = self.chosen, self.result.rules
        if chosen is None or rules is None:
            return None, None
        before: str | None = None
        mine = self.rules.get(chosen.ticker)
        if mine is not None and len(mine.buy) > 1:
            hits = np.flatnonzero(mine.buy[:-1])
            if len(hits):
                before = str(chosen.timestamps[mine.start + int(hits[-1])])[:10]
        whole = self.full.get(chosen.ticker)
        after: str | None = None
        if whole is not None and len(whole) > len(chosen):
            try:
                ahead = rule_series(
                    rules,
                    whole,
                    start=len(chosen),
                    measure=lambda ind, b, window, start: self._series(ind, b, window, start)[0],
                    scores=self._scores_ahead(rules, whole.ticker, len(chosen)),
                )
                hits = np.flatnonzero(ahead.buy)
                if len(hits):
                    after = str(whole.timestamps[len(chosen) + int(hits[0])])[:10]
            except Cancelled:
                raise
            except Exception:  # the next signal is a help, never a failure
                after = None
        return before, after

    def _scores_ahead(self, rules: RuleSpec, ticker: str, start: int) -> dict[str, Pair]:
        """The scores of ``ticker`` on its bars after the day. Each name is
        compared from its last bar by then."""
        if not rules.scores or self._outside():
            return {}
        since = self.full[ticker].timestamps[start]
        first = {
            t: max(0, int(np.searchsorted(self.full[t].timestamps, since, side="right")) - 1)
            for t in self._members(self.full)
        }
        stamps = {t: self.full[t].timestamps[lo:] for t, lo in first.items()}
        window = window_size(rules)
        out: dict[str, Pair] = {}
        for score in rules.scores:
            ind = next(i for i in rules.indicators if i.id == score.of)
            base = {t: self._series(ind, self.full[t], window, lo)[0] for t, lo in first.items()}
            pair = score_pairs(score.how, stamps, base)[ticker]
            skip = start - first[ticker]
            out[score.id] = Pair(pair.previous[skip:], pair.current[skip:])
        return out

    def _next_day(self) -> str | None:
        """The next day the stock shown has a price, up to the last day a
        preview may read: a day without a candle answers with the day before
        it, so a step forward has to know where it goes."""
        whole = self.full.get(self.request.ticker)
        if whole is None:
            return None
        shown = self.chosen
        at = 0 if shown is None else whole.count_upto(str(shown.timestamps[-1])[:10])
        return str(whole.timestamps[at])[:10] if at < len(whole) else None

    def _pairs(self) -> Pairs:
        ticker = self.request.ticker
        previous: dict[str, float | None] = {}
        current: dict[str, float | None] = {}
        for block_id, per_name in self.measures.items():
            pair = per_name.get(ticker)
            if pair is None or not len(pair.current):
                continue
            current[block_id] = _number(float(pair.current[-1]))
            previous[block_id] = _number(float(pair.previous[-1]))
        return Pairs(previous, current)

    def _daily(self) -> bool:
        document = self.result.document
        return document is None or document.decides.interval == "1d"

    def _trace(self, days: list[str]) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        if not self.nodes or self.day is None:
            return None, None
        try:
            tracer = Tracer(
                self.nodes,
                self.values,
                self._pairs(),
                ticker=self.request.ticker,
                n_names=len(self.names),
                daily=self._daily(),
            )
            stopped = tracer.stopped_by(
                self.truths, self.measures, len(days), market_shut=self.market_shut
            )
            return tracer.trace(self.day), stopped
        except Cancelled:
            raise
        except Exception:  # why is a help: the values stand without it
            return None, None

    # ---- the answer ----------------------------------------------------------------

    def _answer(self, days: list[str]) -> dict[str, Any]:
        prices, later = self._prices()
        before, after = self._signals()
        trace, stopped = self._trace(days)
        buy = next(
            (
                v["holdings"]
                for v in self.values.values()
                if v.get("kind") == "picks" and v.get("holdings")
            ),
            None,
        )
        return {
            "ticker": self.request.ticker,
            "day": days[-1] if days else None,
            "days": days,
            "names": len(self.names),
            "blocks": list(self.values.values()),
            "worked_out": self.worked_out,
            "prices": prices,
            "later": later,
            "previous_signal": before,
            "next_signal": after,
            "next_day": self._next_day(),
            "trace": trace,
            "stopped_by": stopped,
            "summary": None
            if buy is None
            else {
                "buy": buy["signals"],
                "of": len(self.names),
                "ticker_says_buy": buy["ticker_says_buy"],
            },
        }


def _replay(
    rules: RuleSpec,
    names: Sequence[NameBars],
    series: Mapping[str, Any],
    days: np.ndarray,
    ticker: str,
    tested: TradeOfTest | None = None,
    members: frozenset[str] | None = None,
    market: GateDays = NO_FILTER,
) -> dict[str, Any]:
    """The places as ``RuleStrategy.decide`` fills them, decided on the
    closes and bought at the next open. Rules with sizes of their own get
    ``weights``: the part each held stock took as it was bought.
    With ``tested`` the last day is a day a test bought ``ticker``: it starts
    from what the test held, and the buy is a fact. A name that is not among
    ``members`` counts among the ones that say buy and is never bought, so it
    takes no place from the others. On a day the ``market`` filter was shut
    nothing new is bought, and sells go through."""
    sizing, risk = rules.sizing, rules.risk
    by_day: dict[str, dict[np.datetime64, int]] = {}
    closes: dict[str, np.ndarray] = {}
    opens: dict[str, np.ndarray] = {}
    for bars in names:
        start = series[bars.ticker].start
        stamps = bars.timestamps[start:]
        by_day[bars.ticker] = {s: k for k, s in enumerate(stamps)}
        close = bars.raw["close"][start:]
        price = bars.adjustment.price
        factor = 1.0 if price is None else price[start:] / price[-1]
        closes[bars.ticker] = close * factor
        if "open" in bars.raw:
            opens[bars.ticker] = bars.raw["open"][start:] * factor
    widths = {b.ticker: _trail_widths(rules, b, series[b.ticker].start) for b in names}
    gets = _size_measures(rules, names, series, widths)
    weights: dict[str, float] = {}
    no_size: set[str] = set()
    why: dict[str, SoldWhy] = {}
    slots_free = 0
    shut = kept_out = let_in = False
    share: tuple[int, int] | None = None
    votes = _votes_of(rules, names, series, members, days)
    interval = Interval.parse(rules.interval)
    due: dict[str, bool] = {}
    fits = False
    stops: dict[str, float] = {}
    held: dict[str, float] = {}
    signals, says = 0, False
    best: dict[str, float] = {}
    unfilled: set[str] = set()
    trades = 0
    bought: list[str] = []
    sold: list[str] = []
    waiting: list[str] = []
    candidates = 0
    prices: dict[str, float] = {}
    for at, day in enumerate(days):
        if rules.schedule is not None:
            moment = day.astype("datetime64[us]").item()
            due = {
                b.ticker: decides_on(rules.schedule, b.ticker, None, moment, interval)
                for b in names
            }
        picks: list[tuple[float, str]] = []
        exits: set[str] = set()
        prices = {}
        for bars in names:
            k = by_day[bars.ticker].get(day)
            if k is None:
                continue
            s = series[bars.ticker]
            close = float(closes[bars.ticker][k])
            if math.isfinite(close):  # no price: no buy, and its stops wait for one
                prices[bars.ticker] = close
            if s.buy[k]:
                rank = float(s.values[rules.rank.by].current[k])
                picks.append((rank if rules.rank.order == "desc" else -rank, bars.ticker))
            if s.exit is not None and s.exit[k] == 1.0:
                exits.add(bars.ticker)
        picked = {t for _, t in picks}
        signals, says = len(picks), ticker in picked
        sold = []
        why = {}
        book = tested.book if tested is not None and day == days[-1] else None
        if book is not None:
            held = {t: prices.get(t, math.nan) for t in book.held}
            sold = [t for t in book.sold if t in held]
        for t in [] if book is not None else list(held):
            price = prices.get(t)
            if t in unfilled and (k := by_day[t].get(day)) is not None:
                # Bought at the first open after the decision, and its stops
                # count from there, as in a test (REQ-FLOW-BLOCK-18).
                unfilled.discard(t)
                paid = float(opens[t][k]) if t in opens else math.nan
                if math.isfinite(paid):
                    held[t] = best[t] = paid
            ref = held[t]
            trailed = False
            if price is not None:
                best[t] = max(best[t], price)
                k = by_day[t].get(day)
                line = widths.get(t)
                width = line[k] if line is not None and k is not None else math.nan
                if math.isfinite(width):
                    stops[t] = max(stops[t], best[t] - width)
                trailed = price <= stops[t]
            reason: SoldWhy | None = None
            decides = due.get(t, True)  # stops act on every bar
            if t in exits and decides:
                reason = "rule"
            elif rules.exit_when_entry_false and t not in picked and decides:
                reason = "entry_false"
            elif price is not None and _price_exit(risk, price, ref):
                reason = (
                    "stop_loss"
                    if risk.stop_loss_pct is not None and price <= ref * (1.0 - risk.stop_loss_pct)
                    else "take_profit"
                )
            elif trailed:
                reason = "trail"
            if reason is not None:
                why[t] = reason
                sold.append(t)
        for t in sold:
            held.pop(t)
            best.pop(t, None)
            stops.pop(t, None)
            weights.pop(t, None)
            unfilled.discard(t)
        slots = max(0, sizing.max_positions - len(held))
        shut, share = day in market.shut, None
        if votes is not None and rules.breadth is not None and votes[1][at]:
            yes, asked = int(votes[0][at]), int(votes[1][at])
            if yes < rules.breadth.at_least * asked:
                shut, share = True, (yes, asked)
        if shut:
            slots = 0
        if sizing.top_k is not None:
            slots = min(slots, sizing.top_k)
        # A name sold today is not bought back today, as the engine decides.
        taken = {*held, *sold}
        fresh = [
            t
            for _, t in sorted(picks, reverse=True)
            if t not in taken
            and t in prices
            and (members is None or t in members)
            and due.get(t, True)
        ]
        measured: dict[str, float] = {}
        if gets is not None:
            for t in fresh:
                k, sized = by_day[t].get(day), gets[t]
                size = math.nan if k is None or sized is None else float(sized[k])
                if math.isfinite(size):
                    measured[t] = size
            no_size = {t for t in fresh if t not in measured}
            fresh = [t for t in fresh if t in measured]
        slots_free = slots
        kept_out = kept_out or (shut and bool(fresh))
        candidates = len(fresh)
        bought = fresh[:slots]
        fits = ticker in bought
        if tested is not None and day == days[-1] and not fits:
            bought = [ticker, *bought][: max(1, slots)]  # a fact: the test bought it
        if gets is not None:
            sized = own_weights(
                rules, [(t, measured[t]) for t in bought if t in measured], sum(weights.values())
            )
            weights |= sized
            if tested is None:
                bought = [t for t in bought if t in sized]
        elif rules.pair is not None:
            weights |= dict.fromkeys(bought, sizing.allocation / 2.0)
        waiting = [t for t in fresh if t not in bought]
        for t in bought:
            held[t] = best[t] = prices.get(t, math.nan)
            stops[t] = -math.inf
            unfilled.add(t)
        let_in = let_in or bool(bought)
        trades += len(bought) + len(sold)
    order: Sequence[str] = [*bought, *waiting]
    places: int | None = slots_free
    if tested is not None:
        # Its rank and places are said only when they are the test's own.
        if tested.book is None or not slots_free:
            order, places = (), None
        elif not tested.whole or not fits:
            order = ()
    decision: Decision
    blocked: Blocked | None = None
    if tested is None and members is not None and ticker not in members:
        decision = "not_member"
    elif ticker in bought:
        decision = "bought"
    elif ticker in sold:
        decision = "sold"
    elif ticker in held:
        decision = "held"
    elif ticker in waiting and shut:
        decision, blocked = "not_bought", "market"
    elif ticker in waiting:
        decision = "waiting"
    elif says and ticker not in prices:
        decision = "no_price"
    elif says and not due.get(ticker, True):
        decision, blocked = "not_bought", "schedule"
    elif ticker in no_size:
        decision, blocked = "not_bought", "no_size"
    else:
        decision = "not_bought"
        blocked = _blocked(series.get(ticker), by_day.get(ticker, {}), days, rules.rank.by)
    span_days = (days[-1] - days[0]).astype("timedelta64[D]").astype(int) if len(days) > 1 else 0
    years = max(span_days / 365.25, 1 / 365.25)
    return {
        "held": sorted(held),
        "weight": sizing.allocation / sizing.max_positions,
        **({"weights": weights} if rules.sizing.own is not None or rules.pair is not None else {}),
        "places": sizing.max_positions,
        "free": max(0, sizing.max_positions - len(held)),
        "bought": bought,
        "sold": sorted(sold),
        "waiting": [] if shut else waiting,  # they wait for a place, not for the market
        "candidates": candidates,
        "trades_per_year": round(trades / years, 1),
        "holds_ticker": ticker in held,
        # Held with no price on the day: kept, and every stop stays armed
        # until a price comes (REQ-FLOW-TIME-3). Unknown never sells.
        "unpriced": sorted(t for t in held if t not in prices),
        "signals": signals,
        "ticker_says_buy": says,
        "_market_shut": kept_out and not let_in,
        "_day": Day(
            decision=decision,
            order=order,
            slots=places,
            sold_why=why.get(ticker),
            blocked=blocked,
            signs=market.signs if blocked == "market" else (),
            share=share if blocked == "market" else None,
            data_changed=tested is not None and not says,
        ),
    }


def _votes_of(
    rules: RuleSpec,
    names: Sequence[NameBars],
    series: Mapping[str, Any],
    members: frozenset[str] | None,
    days: np.ndarray,
) -> tuple[np.ndarray, np.ndarray] | None:
    """How many names said yes and how many could say, on each day."""
    if rules.breadth is None:
        return None
    asked = [b for b in names if members is None or b.ticker in members]
    stamps = {b.ticker: b.timestamps[series[b.ticker].start :] for b in asked}
    return votes_on(stamps, {t: series[t].vote for t in stamps}, days)


def votes_on(
    stamps: Mapping[str, np.ndarray], truths: Mapping[str, np.ndarray], days: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    names = list(stamps)
    said = aligned([stamps[t] for t in names], [truths[t] for t in names], days)
    return (said == 1.0).sum(axis=1), (~np.isnan(said)).sum(axis=1)


def _known_at(stamps: np.ndarray, every: Any) -> Any:
    """When the last value of a measure on these bars became known: at its
    last bar, or at the last bar of the last week or month that has ended."""
    if every is None:
        return stamps[-1]
    ids = period_ids(stamps, every)
    ended = np.flatnonzero(ids != ids[-1])
    return stamps[ended[-1]] if len(ended) else stamps[-1]


def _depth(node: Node) -> int:
    return 1 + max((_depth(n) for n in node.inputs.values()), default=0)


def _reads_others(node: Node) -> int:
    """Measures on prices first, then scores, then the rest."""
    if "number" not in node.block.outputs:
        return 2
    return 1 if "score" in node.block.outputs else 0


def _blocked(
    mine: Any, by_day: Mapping[np.datetime64, int], days: np.ndarray, rank_by: str
) -> Blocked | None:
    """Why the stock shown was no candidate on the last day although its buy
    rule said yes, as ``RuleStrategy.estimate_return`` leaves it out."""
    k = by_day.get(days[-1]) if len(days) else None
    if mine is None or k is None or mine.entry[k] != 1.0:
        return None
    if mine.exit is not None and mine.exit[k] == 1.0:
        return "sell_rule"
    return "no_rank" if math.isnan(mine.values[rank_by].current[k]) else None


def _trail_widths(rules: RuleSpec, bars: NameBars, start: int) -> np.ndarray | None:
    """The trailing stop's distance below the best close at every bar from
    ``start``, like ``stop_width`` on the adjusted bars (an estimate)."""
    risk = rules.risk
    if not risk.has_trailing_stop:
        return None
    import pandas as pd

    from stonks.core.interval import Interval
    from stonks.features.volatility import periods_per_year

    period = risk.trailing_stop_period
    price = bars.adjustment.price
    scale = 1.0 if price is None else price / price[-1]
    close = pd.Series(bars.raw["close"] * scale)
    widths: list[np.ndarray] = []
    if risk.trailing_stop_vol_multiple is not None:
        per_year = periods_per_year(
            rules.universe.asset_classes[0],  # type: ignore[arg-type]
            Interval.parse(rules.interval),
        )
        sigma = pd.Series(np.log(close)).diff().rolling(period, min_periods=period).std(ddof=1)
        scaled = sigma.to_numpy() * close.to_numpy()
        widths.append(risk.trailing_stop_vol_multiple * math.sqrt(per_year) * scaled)
    if risk.trailing_stop_atr_multiple is not None and "high" in bars.raw and "low" in bars.raw:
        high, low = bars.raw["high"] * scale, bars.raw["low"] * scale
        prev = close.shift(1).to_numpy()
        with np.errstate(invalid="ignore"):
            tr = np.fmax(np.fmax(high - low, np.abs(high - prev)), np.abs(low - prev))
        true_range = pd.Series(np.asarray(tr, dtype=float))
        atr = np.asarray(true_range.rolling(period, min_periods=period).mean(), dtype=float)
        widths.append(risk.trailing_stop_atr_multiple * atr)
    if not widths:
        return None
    with np.errstate(invalid="ignore"):
        tightest = np.fmin.reduce(np.vstack(widths), axis=0)
    return tightest[start:]


def _size_measures(
    rules: RuleSpec,
    names: Sequence[NameBars],
    series: Mapping[str, Any],
    widths: Mapping[str, np.ndarray | None],
) -> dict[str, np.ndarray | None] | None:
    """What the rules' own size of each stock rests on at every bar shown, as
    ``RuleStrategy`` measures it (an estimate). ``None``: equal parts."""
    own = rules.sizing.own
    if own is None:
        return None
    if isinstance(own, ScoreSizing):
        return {b.ticker: series[b.ticker].values[own.by].current for b in names}
    import pandas as pd

    from stonks.features.volatility import periods_per_year

    per_year = periods_per_year(
        rules.universe.asset_classes[0],
        Interval.parse(rules.interval),
    )
    out: dict[str, np.ndarray | None] = {}
    for bars in names:
        price = bars.adjustment.price
        close = pd.Series(bars.raw["close"] * (1.0 if price is None else price / price[-1]))
        start = series[bars.ticker].start
        if isinstance(own, VolatilitySizing):
            moves = pd.Series(np.log(close.where(close > 0))).diff()
            swing = moves.rolling(own.period, min_periods=own.period).std(ddof=1)
            yearly = swing.to_numpy(dtype=float) * math.sqrt(per_year)
            out[bars.ticker] = np.where(yearly > 1e-9, yearly, np.nan)[start:]
            continue
        far = np.full(len(close) - start, rules.risk.stop_loss_pct or np.nan, dtype=float)
        if rules.risk.has_trailing_stop:
            width = widths.get(bars.ticker)
            trail = np.nan if width is None else width / close.to_numpy(dtype=float)[start:]
            far = np.where(np.isfinite(trail), np.fmin(far, trail), np.nan)
        out[bars.ticker] = np.where(far > 0, far, np.nan)
    return out


def _price_exit(risk: Any, price: float, ref: float) -> bool:
    if risk.stop_loss_pct is not None and price <= ref * (1.0 - risk.stop_loss_pct):
        return True
    return risk.take_profit_pct is not None and price >= ref * (1.0 + risk.take_profit_pct)


def _limit_rows(node: Node) -> list[dict[str, Any]]:
    """Each condition row that compares a measure with a fixed number: the
    limit line on that block's chart (REQ-FLOW-LIVE-12)."""
    from stonks.strategies.flow import conditions

    rows: list[dict[str, Any]] = []
    raw = node.settings.model_dump(by_alias=True, exclude_none=True)
    for path, form, value, _depth in conditions.walk(raw):
        if form != "is" or not conditions.is_row(value):
            continue
        left, op, right = value
        if isinstance(left, str) and conditions.is_number(right) and left in node.inputs:
            rows.append(
                {"path": path, "reads": node.inputs[left].id, "op": op, "limit": float(right)}
            )
        elif isinstance(right, str) and conditions.is_number(left) and right in node.inputs:
            flipped = {"<": ">", "<=": ">=", ">": "<", ">=": "<="}.get(op)
            if flipped is not None:
                rows.append(
                    {
                        "path": path,
                        "reads": node.inputs[right].id,
                        "op": flipped,
                        "limit": float(left),
                        "flipped": True,
                    }
                )
    return rows


def _count_yes(per_name: Mapping[str, np.ndarray]) -> dict[str, int]:
    last = [t[-1] for t in per_name.values() if len(t)]
    return {
        "yes": int(sum(1 for v in last if v == 1.0)),
        "unknown": int(sum(1 for v in last if math.isnan(v))),
        "of": len(per_name),
    }


def _empty(
    block_id: str, reason: Reason | None, *, kind: ValueKind | None = None
) -> dict[str, Any]:
    out: dict[str, Any] = {"id": block_id, "kind": kind, "reason": reason}
    return out


def _number(value: float) -> float | None:
    return float(value) if math.isfinite(value) else None


def _truth(value: float) -> bool | None:
    return None if math.isnan(value) else bool(value == 1.0)
