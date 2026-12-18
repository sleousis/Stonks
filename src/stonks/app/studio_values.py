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
from datetime import UTC, date, datetime
from typing import Any, Literal

import numpy as np
from pydantic import BaseModel, Field

from stonks.app.context import AppContext
from stonks.app.errors import ValidationError
from stonks.app.fair_tests import FairTests
from stonks.app.studio_flow import StudioFlow, Text
from stonks.auth.principal import Principal
from stonks.core.interval import Interval
from stonks.logging import get_logger
from stonks.strategies.flow.values import REASONS, ValuesRequest
from stonks.strategies.flow.words import Words
from stonks.strategies.rules.series import NameBars
from stonks.values import Ticket, ValuesSettings, ValuesWorker

_log = get_logger(__name__)

#: Bars kept per name in the app between previews.
_KEEP_SECONDS = 300.0
_KEEP_NAMES = 400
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
YOU_CHOSE = Words("You chose these", "Τις επιλέξατε εσείς")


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
    weight: float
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
        "not_published, stale, missing, not_member. About the flow: unfinished, upstream, error, "
        "no_series.",
    )
    reason_text: Text | None = None
    value: float | bool | None = None
    chart: list[float | bool | None] | None = Field(
        default=None, description="One value per day of `days`, for the chosen stock."
    )
    count: ValueCount | None = None
    rows: list[LimitRow] | None = None
    not_used: bool = False
    scope: Text | None = Field(
        default=None, description="Said with a value that compares the names shown."
    )
    holdings: HoldingsValue | None = None


class ValuesSummary(BaseModel):
    buy: int
    of: int
    ticker_says_buy: bool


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


# ---- the service ----------------------------------------------------------------------


class StudioValues:
    def __init__(self, context: AppContext, flow: StudioFlow, *, paused: Any = None) -> None:
        self._ctx = context
        self._flow = flow
        self._paused = paused or (lambda: None)
        self._worker: ValuesWorker | None = None
        self._guard = threading.Lock()
        self._bars: OrderedDict[tuple[str, str], tuple[float, NameBars | None]] = OrderedDict()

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
        flow = self._flow.get(draft_id, principal)
        settings = self.settings
        own = list(dict.fromkeys(t.strip() for t in request.own if t.strip()))
        if len(own) > settings.own_names:
            raise ValidationError(
                f"Add at most {settings.own_names} names of your own, you added {len(own)}."
            )
        with self._ctx.state() as state:
            fair = FairTests(self._ctx.settings, state)
            end = fair.practice_end_of(draft_id) or fair.latest_practice_end()
        today = datetime.now(UTC).date()
        latest = min(end, today) if end is not None else today
        day = min(request.day, latest) if request.day is not None else latest
        document = flow.document.as_json()
        interval = Interval.parse(flow.document.decides.interval)
        with self._ctx.lake() as lake:
            universe = self._universe(lake, document, day)
            sample = _sample(universe, draft_id, settings.sample_names)
            chosen = [t for t in own if t not in sample]
            tickers = [*sample, *chosen]
            bars = {t: self._name_bars(lake, t, interval, day) for t in tickers}
        ticker = request.ticker or (own[0] if own else (sample[0] if sample else None))
        if ticker is not None and ticker not in bars:
            with self._ctx.lake() as lake:
                bars[ticker] = self._name_bars(lake, ticker, interval, day)
            chosen.append(ticker)
        names = [
            ValueName(
                ticker=t,
                chosen_by="you" if t in chosen else "stonks",
                has_bars=bars[t] is not None,
            )
            for t in [*sample, *chosen]
        ]
        base = FlowValues(
            status="waiting",
            revision=flow.revision,
            ticker=ticker,
            practice_end=end,
            names=names,
            shown=len(names),
            total=max(len(universe), len(sample)),
            missing=[n.ticker for n in names if not n.has_bars],
        )
        if ticker is None:
            return base.model_copy(update={"status": "ready", "day": day})
        present = [b for b in bars.values() if b is not None]
        figures = None
        if _reads_figures(document):
            with self._ctx.lake() as lake:
                figures = self._figures(lake, ticker, day)
        job = ValuesRequest(
            document,
            present,
            ticker,
            settings.shown_bars,
            day=day.isoformat(),
            members=frozenset(universe) if universe else None,
            figures=figures,
        )
        owner = principal.user_id if principal is not None else "local"
        ticket = self.worker().submit(
            owner or "local", draft_id, _fingerprint(flow.revision, ticker, day, names), job
        )
        return _answer(base, ticket, settings.wait_seconds)

    # ---- names and bars ------------------------------------------------------------------

    def _universe(self, lake: Any, document: dict[str, Any], day: date) -> list[str]:
        """The names the strategy could choose on ``day`` (REQ-FLOW-LIVE-9)."""
        choose = next(
            (b for b in document.get("blocks", []) if str(b.get("kind", "")).startswith("names.")),
            None,
        )
        if choose is None:
            return []
        settings = choose.get("set") or {}
        if choose["kind"] == "names.typed":
            return [str(t) for t in settings.get("tickers") or []]
        classes = list(settings.get("asset_classes") or ["equity"])
        from stonks.production.universe import EmptyUniverseError, production_tickers

        try:
            names = production_tickers(lake, self._ctx.settings.production.universe, day)
        except (EmptyUniverseError, KeyError):
            names = []
        if names:
            known = lake.get_asset_classes(names)
            return [t for t in names if (known.get(t) or "equity") in classes]
        frame = lake.sql(
            "SELECT id FROM instruments WHERE asset_class = ANY(?) ORDER BY id", [classes]
        )
        return [str(t) for t in frame["id"].tolist()] if not frame.empty else []

    def _figures(self, lake: Any, ticker: str, day: date) -> dict[str, float | None]:
        """The company figures of ``ticker`` as known on ``day`` (P12). Empty
        when no report was out yet, so each figure says "not published yet"."""
        from stonks.strategies._fundamentals import FundamentalsReader

        try:
            return dict(FundamentalsReader().metrics(ticker, day, lake))
        except Exception:  # a soft fail: the figure says why it has no value
            _log.warning("flow_values_figures_failed", ticker=ticker, exc_info=True)
            return {}

    def _name_bars(self, lake: Any, ticker: str, interval: Interval, day: date) -> NameBars | None:
        """``ticker``'s bars up to ``day``, adjusted exactly as a backtest's bar
        cache adjusts them: the whole history with its corporate actions, then
        cut. ``None`` when there is none."""
        whole = self._history(lake, ticker, interval)
        if whole is None:
            return None
        cutoff = np.datetime64(datetime.combine(day, datetime.max.time()), "us")
        end = int(np.searchsorted(whole.timestamps, cutoff, side="right"))
        if end == 0:
            return None
        adjustment = whole.adjustment
        cut = type(adjustment)(
            price=None if adjustment.price is None else adjustment.price[:end],
            volume=None if adjustment.volume is None else adjustment.volume[:end],
        )
        return NameBars(
            ticker,
            whole.timestamps[:end],
            {k: v[:end] for k, v in whole.raw.items()},
            cut,
        )

    def _history(self, lake: Any, ticker: str, interval: Interval) -> NameBars | None:
        key = (ticker, interval.code)
        now = time.monotonic()
        with self._guard:
            kept = self._bars.get(key)
            if kept is not None and now - kept[0] < _KEEP_SECONDS:
                self._bars.move_to_end(key)
                return kept[1]
        frame = lake.get_bars(ticker, interval, start=_HISTORY_START, end=datetime(2200, 1, 1))
        if frame is None or frame.empty:
            bars = None
        else:
            from stonks.store.corporate_actions import LakeCorporateActions

            events = LakeCorporateActions(lake).load([ticker]).for_ticker(ticker)
            bars = NameBars.of(ticker, frame, events)
        with self._guard:
            self._bars[key] = (now, bars)
            while len(self._bars) > _KEEP_NAMES:
                self._bars.popitem(last=False)
        return bars


def _reads_figures(document: dict[str, Any]) -> bool:
    """The flow holds a company figure block."""
    from stonks.strategies.flow.measure import CompanyFigure
    from stonks.strategies.flow.registry import get_block

    return any(
        isinstance(get_block(str(b.get("kind", ""))), CompanyFigure)
        for b in document.get("blocks", [])
    )


def _sample(universe: list[str], draft_id: str, most: int) -> list[str]:
    """Up to ``most`` names, the same ones for a draft every time."""
    names = sorted(set(universe))
    if len(names) <= most:
        return names
    seed = int(hashlib.sha256(f"flow-values:{draft_id}".encode()).hexdigest()[:12], 16)
    return sorted(random.Random(seed).sample(names, most))


def _fingerprint(revision: str, ticker: str, day: date, names: list[ValueName]) -> str:
    raw = json.dumps([revision, ticker, day.isoformat(), [n.ticker for n in names]])
    return hashlib.sha256(raw.encode()).hexdigest()[:24]


def _answer(base: FlowValues, ticket: Ticket, wait: float) -> FlowValues:
    ticket.wait(wait)
    if ticket.state == "done" and ticket.result is not None:
        return _ready(base, ticket.result)
    if ticket.state == "failed":
        message = Words(ticket.error or "", ticket.error or "")
        return base.model_copy(update={"status": "failed", "message": Text.of(message)})
    # queued, running, paused or replaced by a newer edit: ask again
    reason = PAUSE_WORDS.get(ticket.paused or "")
    words = (
        WAITING
        if reason is None
        else Words(f"{WAITING.en} {reason.en}", f"{WAITING.el} {reason.el}")
    )
    return base.model_copy(update={"message": Text.of(words)})


def _ready(base: FlowValues, result: dict[str, Any]) -> FlowValues:
    blocks = []
    for raw in result["blocks"]:
        reason = raw.get("reason")
        words = REASONS.get(reason) if reason else None
        scope = raw.get("scope")
        blocks.append(
            BlockValue(
                **{k: v for k, v in raw.items() if k not in ("scope",)},
                reason_text=Text.of(words) if words is not None else None,
                scope=Text.of(Words(scope["en"], scope["el"])) if scope else None,
            )
        )
    day = result.get("day")
    return base.model_copy(
        update={
            "status": "ready",
            "day": date.fromisoformat(day) if day else None,
            "days": [date.fromisoformat(d) for d in result.get("days", [])],
            "blocks": blocks,
            "summary": ValuesSummary(**result["summary"]) if result.get("summary") else None,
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
    "StudioValues",
    "pause_reason",
]
