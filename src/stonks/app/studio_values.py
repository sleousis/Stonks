"""Block values of a draft: what each block says for one stock on one day
(REQ-FLOW-LIVE-1 to -13, docs/design/visual-studio.md section 10).

The app does the part that needs the lake: it picks the names, reads their
bars up to the chosen day (never past the practice end) and hands them to
the preview worker (:mod:`stonks.values`), which works the values out in its
own process. Nothing here fetches vendor data (REQ-FLOW-LIVE-8), and nothing
here is a performance figure, so a preview is never a look (FLOW7).

The names (REQ-FLOW-LIVE-9): the server picks up to ``sample_names`` with a
seed fixed per draft from the names the strategy could choose on that day,
names that later left included, and the trader may add up to ``own_names``
of their own.
"""

from __future__ import annotations

import hashlib
import json
import random
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any, Literal

import numpy as np
import pandas as pd
from pydantic import BaseModel, Field

from stonks.app.context import AppContext
from stonks.app.errors import ValidationError
from stonks.app.fair_tests import FairTests
from stonks.app.serialize import UtcDatetime, UtcInput
from stonks.app.studio_flow import StudioFlow, Text, roles_of, stored_list
from stonks.app.universe_access import UniverseAccess
from stonks.auth.principal import Principal
from stonks.core.clock import SYSTEM_CLOCK
from stonks.core.interval import Interval
from stonks.logging import get_logger
from stonks.strategies.flow.blocks.decide_hold import DecideHold
from stonks.strategies.flow.blocks.decide_market import DecideMarket
from stonks.strategies.flow.checking import check
from stonks.strategies.flow.document import FlowDocument
from stonks.strategies.flow.rules_v1 import open_rules
from stonks.strategies.flow.values import REASONS, TradeBook, TradeOfTest, ValuesRequest
from stonks.strategies.flow.words import Words
from stonks.strategies.rules.company import CompanyReports
from stonks.strategies.rules.gate import GateDays, signs_showing
from stonks.strategies.rules.series import NameBars
from stonks.strategies.rules.spec import RegimeGate
from stonks.values import Ticket, ValuesSettings, ValuesWorker
from stonks.values.worker import FAILURES

_log = get_logger(__name__)

#: Bars kept per name in the app between previews.
_KEEP_SECONDS = 300.0
_KEEP_NAMES = 400
_KEEP_UNIVERSES = 32
#: Bars before and after the ones shown whose market signs are asked for with them.
_SIGNS_AHEAD = 60
#: Seconds a name asked for with Fetch data is read again at each ask.
_EXPECT_SECONDS = 3600.0
_HISTORY_START = datetime(1900, 1, 1)
_TICKER = r"^[A-Za-z0-9][A-Za-z0-9.\-_=^]{0,31}$"

WAITING = Words(
    "Values are waiting for a free moment.",
    "Οι τιμές περιμένουν μια ελεύθερη στιγμή.",
)
PAUSE_WORDS: dict[str, Words] = {
    "trading_run": Words(
        "A trading run is working, and values wait until it ends.",
        "Εκτελείται ένας κύκλος συναλλαγών, και οι τιμές περιμένουν να τελειώσει.",
    ),
    "low_memory": Words(
        "The server is short of memory, and values wait until some is free.",
        "Ο διακομιστής έχει λίγη μνήμη, και οι τιμές περιμένουν να ελευθερωθεί.",
    ),
}
CORRECTIONS = Words(
    "Figures may include later corrections.",
    "Τα στοιχεία ίσως περιέχουν μεταγενέστερες διορθώσεις.",
)
YOU_CHOSE = Words("You chose these", "Τις επιλέξατε εσείς")
TEST_CHANGED = Words(
    "The rules changed since this test, so these are the values of the rules as they are now.",
    "Οι κανόνες άλλαξαν από αυτή τη δοκιμή, οπότε αυτές είναι οι τιμές των κανόνων όπως είναι "
    "τώρα.",
)
TRADE_CHANGED = Words(
    "The rules changed since this test. The reason below comes from the rules it ran. The marks "
    "on the chart and the strategy above show the rules as they are now.",
    "Οι κανόνες άλλαξαν από αυτή τη δοκιμή. Ο λόγος παρακάτω είναι από τους κανόνες που έτρεξε. "
    "Τα σημάδια στο γράφημα και η στρατηγική παραπάνω δείχνουν τους κανόνες όπως είναι τώρα.",
)
TRADE_PAST_END = Words(
    "This trade filled after the practice end, so Stonks does not show the decision behind it. "
    "These are the values on the last practice day.",
    "Αυτή η συναλλαγή έγινε μετά το τέλος της εξάσκησης, οπότε το Stonks δεν δείχνει την απόφαση "
    "πίσω της. Αυτές είναι οι τιμές την τελευταία ημέρα της εξάσκησης.",
)
_JOB_ID = r"^[A-Za-z0-9_\-]{1,64}$"


@dataclass(frozen=True)
class RunNames:
    """What "Why did it buy this?" needs of a test of the draft."""

    names: list[str]
    #: The draft trades differently now than in the test.
    changed: bool
    #: The rules the test ran.
    rules: Mapping[str, Any] | None = None
    #: What it held at the decision of each trade it lists, by stock and the
    #: time the buy filled (naive UTC). ``None`` for a test that kept no book.
    trades: Mapping[tuple[str, datetime], TradeBook | None] = field(default_factory=dict)

    def filled(self, ticker: str, asked: datetime) -> datetime:
        """The fill ``asked`` means: a day without a time is the first buy of
        ``ticker`` on that day."""
        if (ticker, asked) in self.trades or asked.time() != datetime.min.time():
            return asked
        that_day = [at for t, at in self.trades if t == ticker and at.date() == asked.date()]
        return min(that_day, default=asked)

    def trade(
        self, ticker: str, filled: datetime, flow: FlowDocument, *, whole: bool
    ) -> TradeOfTest | None:
        """The trade to explain, or ``None`` when the test lists no such buy.
        When the draft changed since, it brings the rules the test ran, as
        blocks with the ids they have in the draft."""
        if (ticker, filled) not in self.trades:
            return None
        document = None
        if self.changed and self.rules is not None:
            document = open_rules(self.rules, roles=roles_of(flow)).document.as_json()
        return TradeOfTest(self.trades[(ticker, filled)], whole=whole, document=document)


# ---- models -------------------------------------------------------------------------


class FlowValuesRequest(BaseModel):
    ticker: str | None = Field(
        default=None, pattern=_TICKER, description="The stock the values are for."
    )
    day: date | None = Field(
        default=None,
        description="The last day shown. Default and latest: the practice end, or today.",
    )
    own: list[str] = Field(
        default_factory=list,
        max_length=20,
        description="Names you add to the counts, at most `own_names` (5).",
    )
    later: bool = Field(
        default=False,
        description="Also give the prices after the day, up to the practice end (Show what "
        "happened next). Free: they are never a check.",
    )
    test: str | None = Field(
        default=None,
        pattern=_JOB_ID,
        description="A backtest job of this draft: the values read its names, and the prices "
        "after the day come with them (Why did it buy this?).",
    )
    bought: UtcInput | None = Field(
        default=None,
        description="With `test`: when a trade of `ticker` filled, as the test lists it, or its "
        "day alone. The values show the decision it filled after: the candle before it.",
    )


class ValueName(BaseModel):
    ticker: str
    chosen_by: Literal["stonks", "you"]
    has_bars: bool


class ValueCount(BaseModel):
    yes: int
    of: int
    unknown: int = 0


class LimitRow(BaseModel):
    """A condition row that compares a measure with a number: the limit line
    on that measure's chart."""

    path: str
    reads: str
    op: str
    limit: float
    flipped: bool = False


class HoldingsValue(BaseModel):
    """What would be held among the names shown, on the day. An estimate,
    never the strategy's own decision (REQ-FLOW-LIVE-11)."""

    held: list[str]
    weight: float = Field(description="The equal part of each place.")
    weights: dict[str, float] | None = Field(
        default=None,
        description="The part each held stock took as it was bought, when the strategy works out "
        "its own sizes.",
    )
    places: int
    free: int
    bought: list[str]
    sold: list[str]
    waiting: list[str]
    candidates: int
    trades_per_year: float
    holds_ticker: bool
    unpriced: list[str] = Field(
        default_factory=list,
        description="Held names with no price on the day. They stay held and their stops stay "
        "armed.",
    )
    signals: int
    ticker_says_buy: bool


class BlockValue(BaseModel):
    id: str
    kind: Literal["number", "yes_no", "picks", "holdings", "names"] | None = None
    reason: str | None = Field(
        default=None,
        description="Why there is no value. About the stock and the day: warming_up, "
        "not_published, stale, missing, not_member. About the flow: unfinished, upstream or "
        "error.",
    )
    reason_text: Text | None = None
    current: float | bool | None = Field(
        default=None,
        description="What the block says on the day: a number or yes and no. Never money: a "
        "measure of price is in the stock's own units.",
    )
    chart: list[float | bool | None] | None = Field(
        default=None, description="One value per day of `days`, for the chosen stock."
    )
    count: ValueCount | None = None
    rows: list[LimitRow] | None = None
    not_used: bool = False
    known_at: UtcDatetime | None = Field(
        default=None,
        description="When this value became known, never earlier than what it reads.",
    )
    published: date | None = Field(
        default=None, description="A company figure: the day its newest report came out."
    )
    corrections: Text | None = Field(
        default=None,
        description="Said when Stonks first loaded the reports behind this value after the day.",
    )
    scope: Text | None = Field(
        default=None, description="Said with a value that compares the names shown."
    )
    holdings: HoldingsValue | None = None


class ValuesSummary(BaseModel):
    buy: int
    of: int
    ticker_says_buy: bool


class LaterPrices(BaseModel):
    """The closes of the stock shown after the day, up to the practice end."""

    days: list[date]
    prices: list[float | None]


class TraceStep(BaseModel):
    id: str
    name: Text = Field(
        description="The block's name. A block of the rules a test ran may be gone from the draft."
    )
    said: Literal["yes", "no", "unknown", "value"]
    text: Text


class FlowTrace(BaseModel):
    """The path to the decision about the stock shown on the day, in order,
    and the decision in one sentence (Why did it buy this?)."""

    decision: Literal["bought", "held", "sold", "waiting", "not_bought", "no_price", "not_member"]
    path: list[str] = Field(description="Block ids from the names to the result, in order.")
    steps: list[TraceStep]
    sentence: Text
    first_no: str | None = Field(
        default=None,
        description="Not bought: the first block that said no or did not know. The names block "
        "when the stock is not one the strategy could choose, and the sell rule, the number it "
        "ranks by or the block with the market filter when that kept it out although the buy rule "
        "said yes.",
    )


class StoppedBy(BaseModel):
    """Over the days shown, the block that said yes for none of the names."""

    id: str
    text: Text


class FlowValues(BaseModel):
    """Block values for one stock and day. `waiting` comes back again with the
    values once the server has a free moment: ask again."""

    status: Literal["ready", "waiting", "failed"]
    message: Text | None = None
    revision: str
    ticker: str | None = None
    day: date | None = None
    practice_end: date | None = None
    days: list[date] = Field(default_factory=list)
    names: list[ValueName] = Field(default_factory=list)
    shown: int = Field(default=0, description="Names the counts cover.")
    total: int = Field(default=0, description="Names the strategy could choose that day.")
    missing: list[str] = Field(
        default_factory=list, description="Names with no bars up to the day. Nothing is fetched."
    )
    you_chose: Text = Field(default_factory=lambda: Text.of(YOU_CHOSE))
    blocks: list[BlockValue] = Field(default_factory=list)
    summary: ValuesSummary | None = None
    prices: list[float | None] = Field(
        default_factory=list, description="The close of the stock shown on each of `days`."
    )
    later: LaterPrices | None = Field(
        default=None, description="With `later` or `test`: the closes after the day."
    )
    previous_signal: date | None = Field(
        default=None, description="The last day before this one the stock said buy."
    )
    next_signal: date | None = Field(
        default=None,
        description="The next day the stock says buy, up to the practice end.",
    )
    next_day: date | None = Field(
        default=None,
        description="The next day the stock has a price, up to the practice end: where one "
        "trading day forward goes.",
    )
    trace: FlowTrace | None = None
    stopped_by: StoppedBy | None = None
    test: str | None = Field(default=None, description="The test whose names the values read.")
    test_names: int | None = Field(
        default=None,
        description="How many names that test had. Past `trace_names` the values read some of them.",
    )
    test_note: Text | None = Field(
        default=None,
        description="Said when the rules changed since that test, or when its trade filled after "
        "the practice end.",
    )


# ---- the service ----------------------------------------------------------------------


class StudioValues:
    def __init__(
        self,
        context: AppContext,
        flow: StudioFlow,
        *,
        paused: Any = None,
        tests: Callable[[str, str, Principal | None], RunNames] | None = None,
    ) -> None:
        self._ctx = context
        self._flow = flow
        self._paused = paused or (lambda: None)
        self._tests = tests
        self._worker: ValuesWorker | None = None
        self._guard = threading.Lock()
        self._bars: OrderedDict[tuple[str, str], tuple[float, NameBars | None]] = OrderedDict()
        self._reports: OrderedDict[str, tuple[float, CompanyReports]] = OrderedDict()
        self._names: OrderedDict[str, tuple[float, ChoosableNames]] = OrderedDict()
        #: a market filter and candle -> the signs that showed on each bar asked for
        self._signs: OrderedDict[str, tuple[float, dict[np.datetime64, tuple[int, ...]]]] = (
            OrderedDict()
        )
        #: when Fetch data asked for a name, and the bars it had then
        self._expected: dict[tuple[str, str], tuple[float, int | None]] = {}

    @property
    def settings(self) -> ValuesSettings:
        return self._ctx.settings.studio.values

    def worker(self) -> ValuesWorker:
        with self._guard:
            if self._worker is None:
                self._worker = ValuesWorker(lambda: self.settings, paused=self._paused)
            return self._worker

    def close(self) -> None:
        with self._guard:
            worker, self._worker = self._worker, None
        if worker is not None:
            worker.close()

    def values(
        self, draft_id: str, request: FlowValuesRequest, principal: Principal | None = None
    ) -> FlowValues:
        settings = self.settings
        own = list(dict.fromkeys(t.strip() for t in request.own if t.strip()))
        if len(own) > settings.own_names:
            raise ValidationError(
                f"Add at most {settings.own_names} stocks of your own, you added {len(own)}."
            )
        paused = self._paused()
        if paused is not None:
            # Answer at once and read nothing more: a console asking again and
            # again during a trading run adds no lake reads to it
            # (REQ-FLOW-LIVE-7).
            revision, _ = self._flow.document(draft_id, principal)
            return FlowValues(
                status="waiting",
                revision=revision,
                ticker=request.ticker,
                message=Text.of(_waiting_words(paused)),
            )
        with self._ctx.state() as state:
            revision, flow = self._flow.document(draft_id, principal, state=state)
            fair = FairTests(self._ctx.settings, state)
            end = fair.practice_end_of(draft_id) or fair.latest_practice_end()
        today = SYSTEM_CLOCK.now().date()
        latest = min(end, today) if end is not None else today
        day = min(request.day, latest) if request.day is not None else latest
        document = flow.as_json()
        named = stored_list(flow)
        if named is not None:
            # its owner may have stopped sharing it since it was saved
            UniverseAccess(self._ctx).check_user(
                None if principal is None else principal.user_id, named
            )
        interval = Interval.parse(flow.decides.interval)
        tested = self._test(draft_id, request, principal)
        whole = tested is not None and len(tested.names) <= settings.trace_names
        with self._lake_if_needed() as lake:
            if tested is None:
                universe = self._choosable(document).on(day, lake)
                sample = _sample(universe, draft_id, settings.sample_names)
            else:
                # A test ran on the names it was given, whatever the strategy
                # could choose on the day, so a name of yours it did not read
                # has no part in its counts and ranks.
                universe = sorted(tested.names)
                sample = universe if whole else _sample(universe, draft_id, settings.sample_names)
                own = [t for t in own if t in tested.names]
                if request.ticker in tested.names and request.ticker not in sample:
                    sample = sorted([*sample, request.ticker])
            chosen = [t for t in own if t not in sample]
            tickers = [*sample, *chosen]
            # Up to the practice end: the worker cuts every name at the day,
            # and a step to another day reads the same bars (REQ-FLOW-TRACE-4).
            bars = {t: self._name_bars(lake, t, interval, latest) for t in tickers}
            ticker = request.ticker or (own[0] if own else (sample[0] if sample else None))
            if ticker is not None and ticker not in bars:
                bars[ticker] = self._name_bars(lake, ticker, interval, latest)
                chosen.append(ticker)
            present = [b for b in bars.values() if b is not None]
            trade: TradeOfTest | None = None
            until = day.isoformat()
            past_end = False
            if tested is not None and request.bought is not None and ticker is not None:
                filled = tested.filled(ticker, naive_utc(request.bought))
                decided = _decided(bars.get(ticker), filled)
                if filled.date() > latest:
                    # A test from before the practice end was kept: the bars
                    # stop there, so its own decision day may not be among them.
                    past_end = True
                elif decided is not None:
                    day = decided.date()
                    until = decided.isoformat() if decided.time() != _MIDNIGHT else day.isoformat()
                    trade = tested.trade(ticker, filled, flow, whole=whole)
            ran = trade.document if trade is not None else None
            reports: dict[str, CompanyReports] = {}
            if _reads_figures(document) or (ran is not None and _reads_figures(ran)):
                reports = {b.ticker: self._company_reports(lake, b.ticker) for b in present}
            shown = bars.get(ticker) if ticker is not None else None
            market = self._market(lake, document, shown, until, interval)
        names = [
            ValueName(
                ticker=t,
                chosen_by="you" if t in chosen else "stonks",
                has_bars=_has_upto(bars[t], day),
            )
            for t in [*sample, *chosen]
        ]
        note = TRADE_PAST_END if past_end else None
        if note is None and tested is not None and tested.changed:
            note = TEST_CHANGED if ran is None else TRADE_CHANGED
        base = FlowValues(
            status="waiting",
            revision=revision,
            ticker=ticker,
            practice_end=end,
            names=names,
            shown=len(names),
            total=max(len(universe), len(sample)),
            missing=[n.ticker for n in names if not n.has_bars],
            test=request.test if tested is not None else None,
            test_names=len(tested.names) if tested is not None else None,
            test_note=Text.of(note) if note is not None else None,
        )
        if ticker is None:
            return base.model_copy(update={"status": "ready", "day": day})
        job = ValuesRequest(
            document,
            present,
            ticker,
            settings.shown_bars,
            day=until,
            members=frozenset(universe) if universe and tested is None else None,
            reports=reports,
            later=request.later or tested is not None,
            tested=trade,
            market=market,
        )
        owner = principal.user_id if principal is not None else "local"
        ticket = self.worker().submit(
            owner or "local",
            draft_id,
            _fingerprint(
                revision,
                ticker,
                until,
                names,
                present,
                reports,
                job.later,
                f"{request.test}:{request.bought}" if trade is not None else "",
                market,
            ),
            job,
        )
        return _answer(base, ticket, settings.wait_seconds)

    def _test(
        self, draft_id: str, request: FlowValuesRequest, principal: Principal | None
    ) -> RunNames | None:
        if request.test is None:
            return None
        if self._tests is None:
            raise ValidationError("This server cannot read a test's stocks here.")
        return self._tests(draft_id, request.test, principal)

    # ---- names and bars ------------------------------------------------------------------

    def universe_on(self, lake: Any, document: dict[str, Any], day: date) -> list[str]:
        """The names the strategy could choose on ``day``."""
        names = ChoosableNames(document, self._ctx.settings.production.universe)
        return names.on(day, lambda: lake)

    def _choosable(self, document: dict[str, Any]) -> ChoosableNames:
        """:class:`ChoosableNames` of the document, kept between previews."""
        fresh = ChoosableNames(document, self._ctx.settings.production.universe)
        now = time.monotonic()
        with self._guard:
            kept = self._names.get(fresh.key)
            if kept is not None and now - kept[0] < _KEEP_SECONDS:
                self._names.move_to_end(fresh.key)
                return kept[1]
            self._names[fresh.key] = (now, fresh)
            while len(self._names) > _KEEP_UNIVERSES:
                self._names.popitem(last=False)
        return fresh

    @contextmanager
    def _lake_if_needed(self) -> Iterator[Callable[[], Any]]:
        """The lake, opened at the first call and closed at the end. A preview
        whose names and bars are in memory never opens it: opening one takes
        longer than the rest of the request (REQ-FLOW-LIVE-7)."""
        with ExitStack() as stack:
            opened: list[Any] = []

            def lake() -> Any:
                if not opened:
                    opened.append(stack.enter_context(self._ctx.lake()))
                return opened[0]

            yield lake

    def expect(self, tickers: Iterable[str], interval: Interval) -> None:
        """Bars of these names are on their way (Fetch data), so a preview
        reads them from the lake until they changed (REQ-FLOW-LIVE-8)."""
        now = time.monotonic()
        with self._guard:
            waiting = {k: v for k, v in self._expected.items() if now - v[0] < _EXPECT_SECONDS}
            for ticker in tickers:
                kept = self._bars.pop((ticker, interval.code), None)
                had = None if kept is None else len(kept[1] or ())
                waiting[ticker, interval.code] = (now, had)
            self._expected = waiting

    def _market(
        self,
        lake: Callable[[], Any],
        document: Mapping[str, Any],
        bars: NameBars | None,
        until: str,
        interval: Interval,
    ) -> GateDays | None:
        """On which of the bars shown the flow's market filter held back new
        buys, as a backtest asks it on each bar (REQ-STRAT-STUDIO-21).
        ``None`` with no filter, and when it could not be worked out."""
        gate = _gate_of(document)
        if gate is None or bars is None:
            return None
        end = bars.count_upto(until)
        start = max(0, end - self.settings.shown_bars)
        key = json.dumps([gate.model_dump(mode="json"), interval.code], sort_keys=True)
        now = time.monotonic()
        with self._guard:
            kept = self._signs.get(key)
            if kept is None or now - kept[0] >= _KEEP_SECONDS:
                kept = (now, {})
            known = dict(kept[1])
        if any(stamp not in known for stamp in bars.timestamps[start:end]):
            # Some bars before them too, so a step back a few days opens no
            # lake (REQ-FLOW-TRACE-4).
            asked = [
                stamp
                for stamp in bars.timestamps[max(0, start - _SIGNS_AHEAD) : end + _SIGNS_AHEAD]
                if stamp not in known
            ]
            try:
                known |= signs_showing(gate, lake(), asked, interval)
            except Exception:
                _log.warning("flow_values_market_failed", exc_info=True)
                return None
            with self._guard:
                self._signs[key] = (kept[0], known)
                self._signs.move_to_end(key)
                while len(self._signs) > _KEEP_UNIVERSES:
                    self._signs.popitem(last=False)
        stamps = bars.timestamps[start:end]
        last = known[stamps[-1]] if len(stamps) else ()
        return GateDays(
            shut=frozenset(s for s in stamps if len(known[s]) >= gate.k),
            signs=tuple(gate.conditions[i] for i in last),
        )

    def _company_reports(self, lake: Callable[[], Any], ticker: str) -> CompanyReports:
        """Every version of ``ticker``'s reports. The worker shows each day
        what was known on it, as a test does (P12, REQ-FLOW-LIVE-4). Empty
        when the read fails, so each figure says why it has no value."""
        now = time.monotonic()
        with self._guard:
            kept = self._reports.get(ticker)
            if kept is not None and now - kept[0] < _KEEP_SECONDS:
                self._reports.move_to_end(ticker)
                return kept[1]
        try:
            reports = CompanyReports.read(lake(), ticker)
        except Exception:
            _log.warning("flow_values_reports_failed", ticker=ticker, exc_info=True)
            return CompanyReports(ticker)
        with self._guard:
            self._reports[ticker] = (now, reports)
            while len(self._reports) > _KEEP_NAMES:
                self._reports.popitem(last=False)
        return reports

    def bars_until(self, lake: Any, ticker: str, interval: Interval, day: date) -> NameBars | None:
        """``ticker``'s bars up to ``day``, as the block values read them."""
        return self._name_bars(lambda: lake, ticker, interval, day)

    def _name_bars(
        self, lake: Callable[[], Any], ticker: str, interval: Interval, day: date
    ) -> NameBars | None:
        """``ticker``'s bars up to ``day``, adjusted exactly as a backtest's bar
        cache adjusts them: the whole history with its corporate actions, then
        cut. ``None`` when there is none."""
        whole = self._history(lake, ticker, interval)
        if whole is None:
            return None
        end = whole.count_upto(day.isoformat())
        return whole.upto(end) if end else None

    def _history(self, lake: Callable[[], Any], ticker: str, interval: Interval) -> NameBars | None:
        key = (ticker, interval.code)
        now = time.monotonic()
        with self._guard:
            kept = self._bars.get(key)
            expected = self._expected.get(key)
            if kept is not None and expected is None and now - kept[0] < _KEEP_SECONDS:
                self._bars.move_to_end(key)
                return kept[1]
        store = lake()
        frame = store.get_bars(ticker, interval, start=_HISTORY_START, end=datetime(2200, 1, 1))
        if frame is None or frame.empty:
            bars = None
        else:
            from stonks.store.corporate_actions import LakeCorporateActions

            events = LakeCorporateActions(store).load([ticker]).for_ticker(ticker)
            bars = NameBars.of(ticker, frame, events)
        with self._guard:
            if expected is not None:
                since, had = expected
                count = len(bars or ())
                if now - since >= _EXPECT_SECONDS or (had is not None and count > had):
                    self._expected.pop(key, None)
                elif had is None:
                    self._expected[key] = (since, count)
            self._bars[key] = (now, bars)
            while len(self._bars) > _KEEP_NAMES:
                self._bars.popitem(last=False)
        return bars


class ChoosableNames:
    """The names a strategy could choose, on any day (REQ-FLOW-LIVE-9): the
    typed list, or what the daily run reads on that day
    (:func:`stonks.production.universe.production_tickers`), later leavers
    included. What the lake says is read once, when a day first needs it, so
    a step to another day reads nothing (REQ-FLOW-TRACE-4)."""

    def __init__(self, document: Mapping[str, Any], production: str | Sequence[str]) -> None:
        choose = next(
            (b for b in document.get("blocks", []) if str(b.get("kind", "")).startswith("names.")),
            None,
        )
        settings = (choose or {}).get("set") or {}
        self._typed: list[str] | None = None
        if choose is None:
            self._typed = []
        elif choose["kind"] == "names.typed":
            self._typed = [str(t) for t in settings.get("tickers") or []]
        elif choose["kind"] == "names.stored":
            production = str(settings.get("universe") or "")
        self._classes = sorted(settings.get("asset_classes") or ["equity"])
        self._interval = str((document.get("decides") or {}).get("interval") or "1d")
        self._stored = production if isinstance(production, str) else tuple(production)
        self.key = json.dumps([self._typed, self._classes, self._interval, self._stored])
        #: ``(names sorted, first day in, first day out)`` of the stored universe
        self._spans: tuple[list[str], np.ndarray, np.ndarray] | None = None
        self._allowed: set[str] = set()
        self._first: dict[str, date] | None = None

    def on(self, day: date, lake: Callable[[], Any]) -> list[str]:
        """The names of ``day``. ``lake`` opens the lake, and is called only
        when something was not read yet."""
        if self._typed is not None:
            return list(self._typed)
        if self._spans is None:
            self._spans = self._read_spans(lake())
        names, since, until = self._spans
        at = np.datetime64(day, "D")
        members = [names[i] for i in np.flatnonzero((since <= at) & (at < until))]
        if members:
            allowed = self._allowed
            return [t for t in dict.fromkeys(members) if t in allowed]
        if self._first is None:
            self._first = first_days(lake(), self._classes, Interval.parse(self._interval))
        return [t for t, first in self._first.items() if first <= day]

    def _read_spans(self, lake: Any) -> tuple[list[str], np.ndarray, np.ndarray]:
        always, never = np.datetime64("0001-01-01", "D"), np.datetime64("9999-12-31", "D")
        if isinstance(self._stored, str):
            frame = lake.get_universe_membership(self._stored)
            frame = frame.sort_values(["ticker", "start_date"], kind="stable")
            names = [str(t) for t in frame["ticker"]]
            since = np.array(pd.to_datetime(frame["start_date"]), dtype="datetime64[D]")
            until = np.array(pd.to_datetime(frame["end_date"]), dtype="datetime64[D]")
            until = np.where(np.isnat(until), never, until)
        else:
            names = list(dict.fromkeys(t for t in self._stored if t))
            since, until = np.full(len(names), always), np.full(len(names), never)
        unique = sorted(set(names))
        known = lake.get_asset_classes(unique) if unique else {}
        self._allowed = {t for t in unique if (known.get(t) or "equity") in self._classes}
        return names, since, until


def first_days(lake: Any, classes: list[str], interval: Interval) -> dict[str, date]:
    """The day of the first ``interval`` bar of every name of ``classes``."""
    frame = lake.sql("SELECT id FROM instruments WHERE asset_class = ANY(?) ORDER BY id", [classes])
    if frame.empty:
        return {}
    names = [str(t) for t in frame["id"].tolist()]
    first = lake.bar_first_stamps(interval, tickers=names)
    return {t: first[t].date() for t in names if t in first}


def known_names(lake: Any, classes: list[str], day: date, interval: Interval) -> list[str]:
    """The names of ``classes`` known on ``day``: those with a bar of
    ``interval`` on or before it, names that left later included
    (REQ-FLOW-LIVE-9, P12). The fallback when no universe is stored."""
    return [t for t, first in first_days(lake, classes, interval).items() if first <= day]


def _has_upto(bars: NameBars | None, day: date) -> bool:
    """``bars`` has a bar on or before ``day``."""
    return bars is not None and bars.count_upto(day.isoformat()) > 0


_MIDNIGHT = datetime.min.time()


def naive_utc(at: datetime) -> datetime:
    """``at`` as the bars write their times: UTC without an offset."""
    return at if at.tzinfo is None else at.astimezone(UTC).replace(tzinfo=None)


def _decided(bars: NameBars | None, filled: datetime) -> datetime | None:
    """The candle of the decision a trade that filled at ``filled`` came
    from: the last one before it, since a test fills at the next open."""
    if bars is None:
        return None
    before = int(np.searchsorted(bars.timestamps, np.datetime64(filled, "us"), side="left"))
    if before == 0:
        return None
    return bars.timestamps[before - 1].astype("datetime64[us]").item()


def _gate_of(document: Mapping[str, Any]) -> RegimeGate | None:
    """The market filter of the flow's rules, or ``None``. Only a flow with a
    market block, or whose Hold block sets one, is compiled."""
    blocks = [b for b in document.get("blocks", []) if not b.get("off")]
    held = [b.get("set") or {} for b in blocks if b.get("kind") == DecideHold.kind]
    if not any(b.get("kind") == DecideMarket.kind for b in blocks) and not any(
        s.get("market_above_average") or s.get("calm_vix_at_most") is not None for s in held
    ):
        return None
    rules = check(dict(document)).rules
    return None if rules is None else rules.regime


def _reads_figures(document: Mapping[str, Any]) -> bool:
    """The flow holds a company figure block."""
    from stonks.strategies.flow.measure import CompanyFigure
    from stonks.strategies.flow.registry import get_block

    return any(
        isinstance(get_block(str(b.get("kind", ""))), CompanyFigure)
        for b in document.get("blocks", [])
    )


def _sample(universe: list[str], draft_id: str, most: int) -> list[str]:
    """Up to ``most`` names, the same ones for a draft every time."""
    return sample_names(universe, f"flow-values:{draft_id}", most)


def sample_names(universe: list[str], seed: str, most: int) -> list[str]:
    """Up to ``most`` of ``universe``, the same ones for the same ``seed``."""
    names = sorted(set(universe))
    if most <= 0:
        return []
    if len(names) <= most:
        return names
    number = int(hashlib.sha256(seed.encode()).hexdigest()[:12], 16)
    return sorted(random.Random(number).sample(names, most))


def _fingerprint(
    revision: str,
    ticker: str,
    until: str,
    names: list[ValueName],
    bars: list[NameBars],
    reports: Mapping[str, CompanyReports],
    later: bool = False,
    trade: str = "",
    market: GateDays | None = None,
) -> str:
    """The same question on the same bars and reports: any that came since make
    a new one."""
    seen = [[b.ticker, len(b), str(b.timestamps[-1])] for b in bars if len(b)]
    filed = [[t, r.fingerprint] for t, r in reports.items()]
    asked = [revision, ticker, until, [n.ticker for n in names], later, trade]
    shut = None if market is None else [sorted(map(str, market.shut)), len(market.signs)]
    raw = json.dumps([*asked, seen, filed, shut])
    return hashlib.sha256(raw.encode()).hexdigest()[:24]


def _answer(base: FlowValues, ticket: Ticket, wait: float) -> FlowValues:
    ticket.wait(wait)
    if ticket.state == "done" and ticket.result is not None:
        return _ready(base, ticket.result)
    if ticket.state == "failed":
        said = ticket.error or ""
        message = Words(said, FAILURES.get(said, said))
        return base.model_copy(update={"status": "failed", "message": Text.of(message)})
    # queued, running, paused or replaced by a newer edit: ask again
    return base.model_copy(update={"message": Text.of(_waiting_words(ticket.paused))})


def _waiting_words(paused: str | None) -> Words:
    reason = PAUSE_WORDS.get(paused or "")
    if reason is None:
        return WAITING
    return Words(f"{WAITING.en} {reason.en}", f"{WAITING.el} {reason.el}")


def _ready(base: FlowValues, result: dict[str, Any]) -> FlowValues:
    blocks = []
    for raw in result["blocks"]:
        reason = raw.get("reason")
        words = REASONS.get(reason) if reason else None
        scope = raw.get("scope")
        blocks.append(
            BlockValue(
                **{k: v for k, v in raw.items() if k not in ("scope", "value", "corrections")},
                corrections=Text.of(CORRECTIONS) if raw.get("corrections") else None,
                current=raw.get("value"),
                reason_text=Text.of(words) if words is not None else None,
                scope=Text.of(Words(scope["en"], scope["el"])) if scope else None,
            )
        )
    day = result.get("day")
    later = result.get("later")
    trace = result.get("trace")
    stopped = result.get("stopped_by")

    def text(raw: dict[str, str]) -> Text:
        return Text.of(Words(raw["en"], raw["el"]))

    def on(raw: str | None) -> date | None:
        return date.fromisoformat(raw) if raw else None

    return base.model_copy(
        update={
            "status": "ready",
            "day": date.fromisoformat(day) if day else None,
            "days": [date.fromisoformat(d) for d in result.get("days", [])],
            "blocks": blocks,
            "summary": ValuesSummary(**result["summary"]) if result.get("summary") else None,
            "prices": result.get("prices") or [],
            "later": None
            if later is None
            else LaterPrices(
                days=[date.fromisoformat(d) for d in later["days"]], prices=later["prices"]
            ),
            "previous_signal": on(result.get("previous_signal")),
            "next_signal": on(result.get("next_signal")),
            "next_day": on(result.get("next_day")),
            "trace": None
            if trace is None
            else FlowTrace(
                decision=trace["decision"],
                path=trace["path"],
                steps=[
                    TraceStep(
                        id=s["id"], name=text(s["name"]), said=s["said"], text=text(s["text"])
                    )
                    for s in trace["steps"]
                ],
                sentence=text(trace["sentence"]),
                first_no=trace.get("first_no"),
            ),
            "stopped_by": None
            if stopped is None
            else StoppedBy(id=stopped["id"], text=text(stopped["text"])),
        }
    )


def pause_reason(runner: Any, settings: Any) -> str | None:
    """``trading_run`` while a tick runs, ``low_memory`` while free memory is
    under the setting, else ``None`` (REQ-FLOW-LIVE-7)."""
    try:
        from stonks.app.ticks import TICK_JOB

        if any(job.kind == TICK_JOB for job, _r, _c in runner.running_local()):
            return "trading_run"
    except Exception:  # a store hiccup never stops values for good
        pass
    floor = float(settings().studio.values.min_free_memory_gb)
    if floor > 0:
        try:
            import psutil

            if psutil.virtual_memory().available < floor * 2**30:
                return "low_memory"
        except Exception:
            pass
    return None


__all__ = [
    "FlowValues",
    "FlowValuesRequest",
    "RunNames",
    "StudioValues",
    "naive_utc",
    "pause_reason",
    "sample_names",
]
