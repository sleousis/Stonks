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
from dataclasses import dataclass, field
from typing import Any, Literal

import numpy as np
from pydantic import TypeAdapter

from stonks.strategies.flow.base import Node
from stonks.strategies.flow.checking import Check, check
from stonks.strategies.flow.rules_v1 import nodes_of
from stonks.strategies.flow.trace import Day, Decision, Pairs, SoldWhy, Tracer
from stonks.strategies.flow.words import Words
from stonks.strategies.rules.indicators import required_bars
from stonks.strategies.rules.series import (
    NameBars,
    Pair,
    has_whole_series,
    measure_series,
    rule_series,
    truth_series,
)
from stonks.strategies.rules.spec import Condition, FundamentalIndicator, Indicator, RuleSpec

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
    "no_series",
    "not_used",
]

#: The five reasons a value of the stock shown can be unknown on the day
#: (REQ-FLOW-TIME-4, design section 9). The others are about the flow.
DATA_REASONS: tuple[Reason, ...] = ("warming_up", "not_published", "stale", "missing", "not_member")

#: Calendar days a last price may be older than the day shown before it is stale.
STALE_DAYS = 7

#: Bars a measure series is kept in. A step to the day before or after reads
#: the same kept pieces, so it works out almost nothing (REQ-FLOW-TRACE-4).
CHUNK = 512

REASONS: dict[str, Words] = {
    "warming_up": Words(
        "Warming up: not enough candles yet on this day.",
        "Προθέρμανση: δεν υπάρχουν ακόμη αρκετά κεριά αυτή την ημέρα.",
    ),
    "not_published": Words(
        "Not published yet: no report of this company was out by this day.",
        "Δεν έχει δημοσιευτεί ακόμη: καμία έκθεση αυτής της εταιρείας δεν είχε βγει ως αυτή την ημέρα.",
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
    "no_series": Words(
        "Company figures show in a test, not here yet.",
        "Τα στοιχεία εταιρειών φαίνονται σε μια δοκιμή, όχι ακόμη εδώ.",
    ),
    "not_used": Words(
        "Not used: this step does not reach Holdings.",
        "Δεν χρησιμοποιείται: αυτό το βήμα δεν φτάνει στις Θέσεις.",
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
class ValuesRequest:
    """Everything one preview needs. ``names`` holds the bars of the sample
    up to the chosen day, the chosen name among them."""

    document: Mapping[str, Any]
    names: Sequence[NameBars]
    ticker: str
    shown_bars: int = SHOWN_BARS
    #: The day asked for, ISO. A last bar more than ``STALE_DAYS`` before it is stale.
    day: str | None = None
    #: The names the strategy could choose on the day, or ``None`` when not known.
    members: frozenset[str] | None = None
    #: The company figures of ``ticker`` as known on the day, by figure, when
    #: the flow reads any. A figure that is ``None`` or absent is not published.
    figures: Mapping[str, float | None] | None = None
    #: Give the prices of ``ticker`` after the day ("Show what happened
    #: next", REQ-FLOW-TRACE-5). Values never read them.
    later: bool = False


@dataclass
class SeriesCache:
    """Measure series kept between previews, so a change works out only the
    block it touches and the blocks after it (REQ-FLOW-SPEED-2). Keyed by the
    fingerprint of the bars up to the last day a preview may read, the
    indicator, the window and the first bar of a piece of ``CHUNK`` bars."""

    most: int = 4096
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
    work = _Work(request, result, names, chosen, cache, cancelled, full=full)
    return work.run()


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
        #: ticker -> its rule at every bar shown, from the holdings replay.
        self.rules: dict[str, Any] = {}
        self.nodes: Mapping[str, Node] = {}

    # ---- the whole preview -----------------------------------------------------

    def run(self) -> dict[str, Any]:
        document = self.result.document
        days = self._days()
        if document is None:
            return self._answer(days)
        broken = {p.blocks[0] for p in self.result.problems if p.blocks and p.weight != "warning"}
        unused = set(self.result.unused)
        nodes = nodes_of(document, skip=broken)
        self.nodes = nodes
        indicators = self._indicators(nodes)
        window = self._window(indicators)
        for b in document.blocks:
            if b.id in nodes:
                continue
            reason: Reason = "unfinished" if b.id in broken else "upstream"
            self.values[b.id] = _empty(b.id, reason)
        for node in nodes.values():
            self._check_cancel()
            try:
                if node.id in indicators:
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
        self._decisions(nodes, self.result.rules)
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
                raw = node.block.indicator(node.settings)
                if raw is not None:
                    out[node.id] = _INDICATOR.validate_python({"id": node.id, **raw})
            except Exception:
                self.values[node.id] = _empty(node.id, "error")
        return out

    def _window(self, indicators: Mapping[str, Any]) -> int:
        """The window a test of this strategy reads (``window_size``)."""
        rules = self.result.rules
        if rules is not None:
            from stonks.strategies.rules.interpreter import window_size

            return window_size(rules)
        need = max((required_bars(i) for i in indicators.values()), default=1)
        return need + 1

    def _series(
        self, ind: Any, bars: NameBars, window: int, start: int
    ) -> tuple[Pair | None, bool]:
        """A measure's series over ``bars`` from ``start``, put together from
        pieces of ``CHUNK`` bars kept in the cache, or worked out and kept;
        and whether any piece was worked out now. A piece is worked out on
        the bars up to the last day a preview may read: a value never reads
        a later bar, so it is the value at the day."""
        if isinstance(ind, FundamentalIndicator) or not has_whole_series(ind):
            return None, False
        whole = self.full.get(bars.ticker)
        if whole is None or len(whole) < len(bars):
            whole = bars
        end = len(bars)
        if end <= start:
            return measure_series(ind, bars, window, start=start), False
        spelled = json.dumps(ind.model_dump(mode="json", exclude={"id"}), sort_keys=True)
        print_ = self.cache.fingerprint(whole)
        first = (start // CHUNK) * CHUNK
        pieces: list[Pair] = []
        fresh = False
        for lo in range(first, end, CHUNK):
            key = (print_, spelled, window, lo)
            pair = self.cache.get(key)
            if pair is None:
                pair = measure_series(ind, whole, window, start=lo, stop=lo + CHUNK)
                assert pair is not None
                self.cache.put(key, pair)
                fresh = True
            pieces.append(pair)
        if len(pieces) == 1:
            current, previous = pieces[0].current, pieces[0].previous
        else:
            current = np.concatenate([p.current for p in pieces])
            previous = np.concatenate([p.previous for p in pieces])
        lo, hi = start - first, end - first
        return Pair(previous[lo:hi], current[lo:hi]), fresh

    def _measure(self, node: Node, ind: Any, window: int) -> None:
        if isinstance(ind, FundamentalIndicator) and self.request.figures is not None:
            self.values[node.id] = self._figure(node, ind)
            return
        if isinstance(ind, FundamentalIndicator) or not has_whole_series(ind):
            self.values[node.id] = _empty(node.id, "no_series", kind="number")
            return
        per_name: dict[str, Pair] = {}
        fresh = False
        for bars in self.names:
            self._check_cancel()
            pair, new = self._series(ind, bars, window, self._start(bars))
            assert pair is not None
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
                value["reason"] = "warming_up"
            elif self._stale():
                value["reason"] = "stale"
            value["rows"] = []
        self.values[node.id] = value

    def _figure(self, node: Node, ind: Any) -> dict[str, Any]:
        """A company figure of the stock shown, as known on the day. It has no
        chart here: only the day's value, or "not published yet"."""
        value = _empty(node.id, None, kind="number")
        if self.chosen is None:
            value["reason"] = "missing"
            return value
        figures = self.request.figures or {}
        raw = figures.get(ind.kind)
        number = _number(float(raw)) if raw is not None else None
        value["value"] = number
        if number is None:
            value["reason"] = "not_published"
        value["rows"] = []
        return value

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
            reason: Reason = (
                "no_series"
                if all(self.values.get(i, {}).get("reason") == "no_series" for i in missing)
                else "upstream"
            )
            self.values[node.id] = _empty(node.id, reason, kind="yes_no")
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
                value["reason"] = "warming_up"
            elif self._stale():
                value["reason"] = "stale"
        value["rows"] = _limit_rows(node)
        self.values[node.id] = value

    # ---- buy, how much and holdings ---------------------------------------------

    def _decisions(self, nodes: Mapping[str, Node], rules: RuleSpec | None) -> None:
        later = [n for n in nodes.values() if n.id not in self.measures and n.id not in self.truths]
        later = [n for n in later if not set(n.block.outputs) & {"names", "number", "yes_no"}]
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
        for bars in self.names:
            self._check_cancel()
            series[bars.ticker] = rule_series(
                rules,
                bars,
                start=self._start(bars),
                measure=lambda ind, b, window, start: self._series(ind, b, window, start)[0],
            )
        self.rules = series
        if self.chosen is None:
            return {"reason": "missing"}
        days = self.chosen.timestamps[self._start(self.chosen) :]
        found = _replay(rules, self.names, series, days, self.request.ticker)
        self.day = found.pop("_day")
        return found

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
                )
                hits = np.flatnonzero(ahead.buy)
                if len(hits):
                    after = str(whole.timestamps[len(chosen) + int(hits[0])])[:10]
            except Cancelled:
                raise
            except Exception:  # the next signal is a help, never a failure
                after = None
        return before, after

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
        for block_id, value in self.values.items():
            number = value.get("value")
            if block_id not in current and isinstance(number, int | float):
                if isinstance(number, bool):
                    continue
                current[block_id] = float(number)
        return Pairs(previous, current)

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
            )
            return tracer.trace(self.day), tracer.stopped_by(self.truths, self.measures, len(days))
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
) -> dict[str, Any]:
    """Equal places as ``RuleStrategy.decide`` fills them, on the closes."""
    sizing, risk = rules.sizing, rules.risk
    by_day: dict[str, dict[np.datetime64, int]] = {}
    closes: dict[str, np.ndarray] = {}
    for bars in names:
        start = series[bars.ticker].start
        stamps = bars.timestamps[start:]
        by_day[bars.ticker] = {s: k for k, s in enumerate(stamps)}
        close = bars.raw["close"][start:]
        price = bars.adjustment.price
        closes[bars.ticker] = close if price is None else close * (price[start:] / price[-1])
    widths = {b.ticker: _trail_widths(rules, b, series[b.ticker].start) for b in names}
    why: dict[str, SoldWhy] = {}
    slots_free = 0
    stops: dict[str, float] = {}
    held: dict[str, float] = {}
    signals, says = 0, False
    best: dict[str, float] = {}
    trades = 0
    bought: list[str] = []
    sold: list[str] = []
    waiting: list[str] = []
    candidates = 0
    prices: dict[str, float] = {}
    for day in days:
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
        for t in list(held):
            price = prices.get(t)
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
            if t in exits:
                reason = "rule"
            elif rules.exit_when_entry_false and t not in picked:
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
        slots = max(0, sizing.max_positions - len(held))
        if sizing.top_k is not None:
            slots = min(slots, sizing.top_k)
        fresh = [t for _, t in sorted(picks, reverse=True) if t not in held and t in prices]
        slots_free = slots
        candidates = len(fresh)
        bought = fresh[:slots]
        waiting = fresh[slots:]
        for t in bought:
            held[t] = prices[t]
            best[t] = prices[t]
            stops[t] = -math.inf
        trades += len(bought) + len(sold)
    decision: Decision
    if ticker in bought:
        decision = "bought"
    elif ticker in sold:
        decision = "sold"
    elif ticker in held:
        decision = "held"
    elif ticker in waiting:
        decision = "waiting"
    elif says and ticker not in prices:
        decision = "no_price"
    else:
        decision = "not_bought"
    span_days = (days[-1] - days[0]).astype("timedelta64[D]").astype(int) if len(days) > 1 else 0
    years = max(span_days / 365.25, 1 / 365.25)
    return {
        "held": sorted(held),
        "weight": sizing.allocation / sizing.max_positions,
        "places": sizing.max_positions,
        "free": max(0, sizing.max_positions - len(held)),
        "bought": bought,
        "sold": sorted(sold),
        "waiting": waiting,
        "candidates": candidates,
        "trades_per_year": round(trades / years, 1),
        "holds_ticker": ticker in held,
        # Held with no price on the day: kept, and every stop stays armed
        # until a price comes (REQ-FLOW-TIME-3). Unknown never sells.
        "unpriced": sorted(t for t in held if t not in prices),
        "signals": signals,
        "ticker_says_buy": says,
        "_day": Day(
            decision=decision,
            order=[*bought, *waiting],
            slots=slots_free,
            sold_why=why.get(ticker),
        ),
    }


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
