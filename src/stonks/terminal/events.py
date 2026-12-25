"""The app's chat events, read into what a person sees.

The event contract is ``web/src/app/api/assistant-events.ts``, and the
golden frames under ``tests/fixtures/assistant/agui`` test the server, the
console and this module alike. :class:`TurnReader` takes one event at a
time and returns the items to show. Every text is cleaned here, so no
control code gets past this module.

An event this version does not know, or cannot read, is skipped: a newer
server never breaks an older command.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal
from urllib.parse import urlencode

from stonks.terminal.clean import Cleaner, clean, clean_line

EndState = Literal["answered", "incomplete", "stopped", "failed", "waiting", "paused"]


@dataclass(frozen=True)
class Started:
    turn_id: str


@dataclass(frozen=True)
class Said:
    """The next piece of the answer."""

    text: str


@dataclass(frozen=True)
class SaidEnd:
    """This part of the answer is written. Tool steps may follow."""


@dataclass(frozen=True)
class Step:
    """One tool call that is over."""

    id: str
    tool: str
    label: str
    detail: str
    status: str
    reason: str
    result: str
    seconds: float | None
    changes: bool


@dataclass(frozen=True)
class Found:
    """What a tool read, as a table, with the console page that shows it."""

    kind: str
    markdown: str
    link: str
    stamp: str
    total: int | None
    shown: int | None
    title: str
    closes: tuple[float, ...] = ()


@dataclass(frozen=True)
class Order:
    """An order the assistant suggests. It is not placed."""

    draft_id: str
    stamp: str
    side: str
    quantity: str
    ticker: str
    name: str
    #: ``limit`` or ``market``. Empty when the app did not say.
    kind: str
    limit: str
    last_close: str
    value: str
    portfolio: str
    expires_at: int | None
    status: str
    #: ``none``, ``halted``, or ``unknown`` when no feed answered.
    halt: str
    #: The checks before the trade. ``None`` when the app sent none.
    passed: bool | None
    failed: tuple[str, ...]


@dataclass(frozen=True)
class OrderChanged:
    draft_id: str
    status: str


@dataclass(frozen=True)
class Person:
    """A message of yours, typed here or on another device."""

    text: str
    client_id: str
    files: int = 0


@dataclass(frozen=True)
class Note:
    text: str
    strong: bool = False


@dataclass(frozen=True)
class Choice:
    id: str
    label: str
    detail: str


@dataclass(frozen=True)
class Card:
    """What the assistant waits for: a confirmation or a question."""

    id: str
    turn_id: str
    kind: Literal["confirm", "question"]
    title: str
    lines: tuple[tuple[str, str], ...] = ()
    choices: tuple[Choice, ...] = ()
    form: bool = False
    expires_at: int | None = None


@dataclass(frozen=True)
class Figures:
    """How the answer holds up against the data the turn read."""

    checked: int
    unchecked: tuple[str, ...] = ()
    timed_out: bool = False
    #: "Prices as of 2026-12-10 close, 2 sessions old." or empty.
    stale: str = ""
    #: What the answer says was done, and no tool did.
    not_done: tuple[str, ...] = ()


@dataclass(frozen=True)
class Ended:
    state: EndState
    ending: str = ""
    note: str = ""
    code: str = ""
    cards: tuple[Card, ...] = ()
    changes: tuple[str, ...] = ()
    figures: Figures | None = None
    follow_ups: tuple[str, ...] = ()
    seconds: float | None = None


@dataclass(frozen=True)
class QueueItem:
    id: str
    client_id: str
    text: str
    state: str
    other: str = ""


@dataclass(frozen=True)
class Queue:
    items: tuple[QueueItem, ...]
    hold: str


@dataclass(frozen=True)
class Titled:
    title: str


@dataclass(frozen=True)
class Changed:
    """The chat's model, skill or portfolio was changed. Read it again."""


@dataclass(frozen=True)
class Reset:
    """The missed part is no longer kept, or the chat was deleted."""

    reason: str


Item = (
    Started
    | Said
    | SaidEnd
    | Step
    | Found
    | Order
    | OrderChanged
    | Person
    | Note
    | Ended
    | Queue
    | Titled
    | Changed
    | Reset
)

#: What :class:`Changed` stands for in a ``stonks.conversation``.
_SETTINGS = frozenset({"model", "skill", "portfolio"})
_OVER = frozenset({"done", "failed", "timed_out", "cancelled", "not_run"})

#: Endings that are not a full answer, in the console's own words.
_INCOMPLETE = {
    "length": "Cut off at the length limit.",
    "empty_reasoning": "The model ran out of room before answering.",
    "max_steps": "Stopped after the most steps one answer may take.",
    "loop_detected": "Stopped: the same step repeated three times.",
    "repetition_stopped": "Stopped: the model repeated itself.",
    "deadline": "This answer took longer than 5 minutes and was stopped.",
}
_FAILED = {
    "interrupted": "Interrupted when Stonks restarted.",
    "refused": "This answer was not allowed to run.",
}

_NOTICES: dict[str, Callable[[Mapping[str, Any]], str]] = {
    "disclaimer": lambda d: "This is not financial advice. You approve every order yourself.",
    "order_claim": lambda d: "No order was placed. The assistant cannot place orders.",
    "portfolio_changed": lambda d: (
        f"Portfolio changed to {_line(d, 'portfolio')} {_line(d, 'stamp')}".rstrip() + "."
    ),
    "skill_deleted": lambda d: "Skill deleted. This chat now runs without a skill.",
    "model_fallback": lambda d: (
        f"Model {_line(d, 'requested')} is not installed, using {_line(d, 'used')}."
    ),
    "across_users": lambda d: (
        f"Acting across users: {_line(d, 'name')}'s data. This is recorded in the audit log."
    ),
    "standing_changes": lambda d: (
        f"{count(_int(d.get('count')) or 0, 'change')} from the earlier version still stand."
    ),
    "memory_saved": lambda d: "Saved to memory.",
    "tools_trimmed": lambda d: "Some tool groups were turned off to keep the request small.",
    "after_cutoff": lambda d: (
        f"This test uses data after the model's training cutoff ({_line(d, 'date')})."
    ),
    "context_dropped": lambda d: "Earlier messages are no longer sent to the model.",
    "context_truncated": lambda d: "Earlier messages are no longer sent to the model.",
    "summarized": lambda d: "Earlier messages are summarized and no longer sent to the model.",
}


def _line(value: Mapping[str, Any], key: str, limit: int | None = 200) -> str:
    return clean_line(value.get(key), limit)


def _int(value: Any) -> int | None:
    return int(value) if isinstance(value, int | float) and not isinstance(value, bool) else None


def _seconds(value: Any) -> float | None:
    ms = _int(value)
    return None if ms is None else ms / 1000


def _maps(value: Any) -> list[Mapping[str, Any]]:
    return [v for v in value if isinstance(v, Mapping)] if isinstance(value, list) else []


def amount(value: Any, currency: str = "") -> str:
    """``1,905.00 USD``. Empty when there is no number, never a guess."""
    if not isinstance(value, int | float) or isinstance(value, bool):
        return ""
    return f"{value:,.2f} {currency}".strip()


def count(n: int, one: str, many: str | None = None) -> str:
    return f"{n:,} {one if n == 1 else many or one + 's'}"


@dataclass
class TurnReader:
    """Reads the events of one chat, in order."""

    #: What runs now, for the live line. ``None`` when nothing does.
    status: str | None = None
    #: The server time the running phase started, and the running turn.
    since: int | None = None
    turn_id: str | None = None
    #: The number of the last event, for a reconnect.
    seq: int = 0
    _cleaner: Cleaner = field(default_factory=Cleaner)
    _changes: tuple[str, ...] = ()
    _figures: Figures | None = None
    _follow_ups: tuple[str, ...] = ()

    @property
    def running(self) -> bool:
        return self.turn_id is not None

    def read(self, event: Mapping[str, Any]) -> list[Item]:
        seq = _int(event.get("seq"))
        if seq is not None:
            if seq <= self.seq:
                return []  # sent again after a reconnect
            self.seq = seq
        name = event.get("name") if event.get("type") == "CUSTOM" else event.get("type")
        handler = _HANDLERS.get(str(name))
        if handler is None:
            return []
        value = event.get("value") if event.get("type") == "CUSTOM" else event
        try:
            return handler(self, value if isinstance(value, Mapping) else {}, event)
        except (KeyError, TypeError, ValueError, AttributeError):
            return []  # not the shape this version knows

    # ---- the turn ---------------------------------------------------------------------

    def _run_started(self, v: Mapping[str, Any], event: Mapping[str, Any]) -> list[Item]:
        self.turn_id = str(v["runId"])
        self.status, self.since = "Starting the answer", _int(event.get("timestamp"))
        self._changes, self._figures, self._follow_ups = (), None, ()
        self._cleaner = Cleaner()
        return [Started(self.turn_id)]

    def _end(self, state: EndState, event: Mapping[str, Any], **values: Any) -> list[Item]:
        usage = event.get("usage") or (event.get("result") or {}).get("usage") or {}
        self.status = self.since = self.turn_id = None
        return [
            Ended(
                state,
                changes=self._changes,
                figures=self._figures,
                follow_ups=self._follow_ups,
                seconds=_seconds(usage.get("elapsedMs")),
                **values,
            )
        ]

    def _run_finished(self, v: Mapping[str, Any], event: Mapping[str, Any]) -> list[Item]:
        result = v.get("result")
        ending = str(result.get("ending", "")) if isinstance(result, Mapping) else ""
        if v.get("outcome") == "interrupt":
            cards = tuple(card_of(i, str(v.get("runId", ""))) for i in _maps(v.get("interrupts")))
            return self._end("waiting", event, ending=ending, cards=cards)
        if ending == "stopped":
            return self._end("stopped", event, ending=ending, note=self._stopped())
        if ending == "paused_update":
            note = "Paused for an update, continues by itself."
            return self._end("paused", event, ending=ending, note=note)
        if ending in _INCOMPLETE:
            return self._end("incomplete", event, ending=ending, note=_INCOMPLETE[ending])
        if ending in _FAILED:
            return self._end("failed", event, ending=ending, note=_FAILED[ending])
        return self._end("answered", event, ending=ending)

    def _stopped(self) -> str:
        if not self._changes:
            return "Stopped. Nothing changed."
        n = len(self._changes)
        stand = "1 change stands" if n == 1 else f"{n} changes stand"
        return f"Stopped. {stand}: {', '.join(self._changes)}."

    def _run_error(self, v: Mapping[str, Any], event: Mapping[str, Any]) -> list[Item]:
        note = _line(v, "message", 400) or "The answer failed."
        return self._end("failed", event, ending="error", note=note, code=_line(v, "code"))

    # ---- the answer -------------------------------------------------------------------

    def _text(self, v: Mapping[str, Any], _: Mapping[str, Any]) -> list[Item]:
        text = self._cleaner.feed(str(v["delta"]))
        return [Said(text)] if text else []

    def _text_end(self, v: Mapping[str, Any], _: Mapping[str, Any]) -> list[Item]:
        self._cleaner = Cleaner()
        return [SaidEnd()]

    def _phase(self, v: Mapping[str, Any], _: Mapping[str, Any]) -> list[Item]:
        self.status, self.since = _status(v), _int(v.get("startedAt"))
        return []

    def _progress(self, v: Mapping[str, Any], _: Mapping[str, Any]) -> list[Item]:
        if message := _line(v, "message", 80):
            self.status = message
        return []

    def _stop_ack(self, v: Mapping[str, Any], _: Mapping[str, Any]) -> list[Item]:
        writing = v.get("writeRunning")
        self.status = "Finishing a change before it stops" if writing else "Stopping"
        return []

    def _tool(self, v: Mapping[str, Any], _: Mapping[str, Any]) -> list[Item]:
        label, status = _line(v, "label", 80), str(v["status"])
        if status not in _OVER:
            if status == "running" and label:
                self.status = label
            return []
        return [
            Step(
                id=str(v["toolCallId"]),
                tool=_line(v, "tool", 80),
                label=label or _line(v, "tool", 80),
                detail=_line(v, "argsSummary", 80),
                status=status,
                reason=_line(v, "reason"),
                result=_line(v, "resultSummary", 80),
                seconds=_seconds(v.get("durationMs")),
                changes=v.get("badge") == "changes",
            )
        ]

    def _widget(self, v: Mapping[str, Any], _: Mapping[str, Any]) -> list[Item]:
        page = v.get("openInStonks")
        data = v.get("data")
        data = data if isinstance(data, Mapping) else {}
        kind = _line(v, "kind")
        closes = [p.get("close") for p in _maps(data.get("points"))]
        words = [_line(data, k, 40) for k in ("ticker", "interval")]
        return [
            Found(
                kind=kind,
                markdown=clean(v.get("fallbackMarkdown") or ""),
                link=link_of(page) if isinstance(page, Mapping) else "",
                stamp=stamp_of(v.get("mode")),
                total=_int(v.get("totalRows")),
                shown=_int(v.get("shownRows")),
                title=" ".join(w for w in words if w),
                closes=tuple(float(c) for c in closes if isinstance(c, int | float)),
            )
        ]

    def _grounding(self, v: Mapping[str, Any], _: Mapping[str, Any]) -> list[Item]:
        figures = _maps(v.get("figures"))
        checked = sum(f.get("status") == "verified" for f in figures)
        rest = [_line(f, "text", 40) for f in figures if f.get("status") != "verified"]
        found = Figures(
            checked,
            tuple(dict.fromkeys(rest)),
            timed_out=v.get("state") == "timed_out",
            stale=_stale(v.get("stale")),
            not_done=tuple(_line(c, "text") for c in _maps(v.get("claims"))),
        )
        self._figures = found if found != Figures(0) else None
        return []

    def _outcome(self, v: Mapping[str, Any], _: Mapping[str, Any]) -> list[Item]:
        self._changes = tuple(_line(c, "summary") for c in _maps(v.get("changes")))
        return []

    def _next(self, v: Mapping[str, Any], _: Mapping[str, Any]) -> list[Item]:
        self._follow_ups = tuple(
            text for i in _maps(v.get("items"))[:4] if (text := _line(i, "text", 300))
        )
        return []

    def _notice(self, v: Mapping[str, Any], _: Mapping[str, Any]) -> list[Item]:
        kind, data = str(v["kind"]), v.get("data")
        words = _NOTICES.get(kind)
        if words is None:
            return []
        text = words(data if isinstance(data, Mapping) else {})
        note = Note(text, strong=kind == "order_claim")
        return [note, Changed()] if kind == "portfolio_changed" else [note]

    # ---- orders, messages, the queue --------------------------------------------------

    def _order(self, v: Mapping[str, Any], _: Mapping[str, Any]) -> list[Item]:
        return [order_of(v)]

    def _order_status(self, v: Mapping[str, Any], _: Mapping[str, Any]) -> list[Item]:
        return [OrderChanged(str(v["draftId"]), _line(v, "status", 40))]

    def _person(self, v: Mapping[str, Any], _: Mapping[str, Any]) -> list[Item]:
        files = v.get("attachmentIds")
        return [
            Person(
                clean(v["text"]).strip(),
                str(v.get("clientMessageId") or ""),
                len(files) if isinstance(files, list) else 0,
            )
        ]

    def _queue(self, v: Mapping[str, Any], _: Mapping[str, Any]) -> list[Item]:
        if "items" not in v:
            return []
        return [queue_of(v)]

    def _conversation(self, v: Mapping[str, Any], _: Mapping[str, Any]) -> list[Item]:
        titled: list[Item] = [Titled(_line(v, "title", 80))] if v.get("title") else []
        return [*titled, Changed()] if _SETTINGS & v.keys() else titled

    def _reset(self, v: Mapping[str, Any], _: Mapping[str, Any]) -> list[Item]:
        return [Reset(_line(v, "reason", 40))]


_Handler = Callable[[TurnReader, Mapping[str, Any], Mapping[str, Any]], list[Item]]

# pyright: reportPrivateUsage=false
_HANDLERS: dict[str, _Handler] = {
    "RUN_STARTED": TurnReader._run_started,
    "RUN_FINISHED": TurnReader._run_finished,
    "RUN_ERROR": TurnReader._run_error,
    "TEXT_MESSAGE_CONTENT": TurnReader._text,
    "TEXT_MESSAGE_END": TurnReader._text_end,
    "stonks.status": TurnReader._phase,
    "stonks.tool_progress": TurnReader._progress,
    "stonks.stop_ack": TurnReader._stop_ack,
    "stonks.tool_meta": TurnReader._tool,
    "stonks.widget": TurnReader._widget,
    "stonks.grounding": TurnReader._grounding,
    "stonks.outcome": TurnReader._outcome,
    "stonks.follow_ups": TurnReader._next,
    "stonks.notice": TurnReader._notice,
    "stonks.suggested_order": TurnReader._order,
    "stonks.order_status": TurnReader._order_status,
    "stonks.user_message": TurnReader._person,
    "stonks.queue": TurnReader._queue,
    "stonks.conversation": TurnReader._conversation,
    "stonks.reset": TurnReader._reset,
}


def _status(v: Mapping[str, Any]) -> str:
    match v.get("phase"):
        case "queued":
            ahead = _int(v.get("ahead"))
            return f"Waiting for the model, {ahead} ahead" if ahead else "Waiting for the model"
        case "loading_model":
            model = _line(v, "model", 60)
            return f"Loading {model} into memory" if model else "Loading the model"
        case "tool":
            return _line(v, "label", 80) or _line(v, "toolLabel", 80) or "Running a tool"
        case "writing":
            return "Writing"
        case "checking_figures":
            return "Checking figures"
        case "idle_wait":
            return "Waiting, no new text for a while"
        case "stopping":
            return "Stopping"
        case "finishing_write":
            return "Finishing a change before it stops"
        case _:
            return "Thinking"


def _stale(value: Any) -> str:
    if not isinstance(value, Mapping):
        return ""
    if value.get("kind") == "broker_sync":
        return "The last sync with the broker is old or failed."
    day, old = _line(value, "day", 20), _int(value.get("sessions"))
    if not day:
        return "The prices are older than the last market close."
    return f"Prices as of {day} close" + (f", {count(old, 'session')} old." if old else ".")


def stamp_of(value: Any) -> str:
    stamp = str(value or "").upper()
    return stamp if stamp in ("PAPER", "LIVE") else ""


def link_of(page: Mapping[str, Any]) -> str:
    """The console path of an ``openInStonks`` link. Only a path of the
    console counts, so no text can point somewhere else."""
    path = clean_line(page.get("path"))
    if not path.startswith("/") or path.startswith("//"):
        return ""
    query = page.get("query")
    pairs = {k: str(v) for k, v in query.items()} if isinstance(query, Mapping) else {}
    return f"{path}?{urlencode(pairs)}" if pairs else path


def order_of(v: Mapping[str, Any]) -> Order:
    currency = _line(v, "instrumentCurrency", 8)
    base = _line(v, "baseCurrency", 8)
    quantity, risk = v.get("quantity"), v.get("risk")
    value = amount(v.get("notional"), currency)
    if base != currency and (own := amount(v.get("convertedNotional"), base)):
        value = f"{value} ({own})"
    checks = _maps(risk.get("checks")) if isinstance(risk, Mapping) else []
    return Order(
        draft_id=clean_line(v["draftId"], 80),
        stamp=stamp_of(v.get("stamp")),
        side="sell" if v.get("side") == "sell" else "buy",
        quantity=f"{quantity:,.10g}" if isinstance(quantity, int | float) else "",
        ticker=_line(v, "ticker", 40),
        name=_line(v, "instrumentName", 80),
        kind=_line(v, "orderType", 20),
        limit=amount(v.get("limit"), currency),
        last_close=amount(v.get("lastClose"), currency),
        value=value,
        portfolio=_line(v, "portfolioName", 80),
        expires_at=_int(v.get("expiresAt")),
        status=_line(v, "status", 40),
        halt=_line(v, "haltStatus", 20) or "unknown",
        passed=bool(risk.get("passed")) if isinstance(risk, Mapping) else None,
        failed=tuple(_line(c, "reason") or _line(c, "name") for c in checks if not c.get("ok")),
    )


def card_of(v: Mapping[str, Any], turn_id: str = "") -> Card:
    """An open card, from the event or from the chat's ``pendingInterrupt``."""
    payload = v.get("payload")
    payload = payload if isinstance(payload, Mapping) else {}
    question = v.get("reason") == "question"
    # a card is answered here by its choices, so only a question may have any
    choices = _maps(payload.get("choices")) if question else []
    return Card(
        id=str(v["id"]),
        turn_id=str(v.get("turnId") or turn_id),
        kind="question" if question else "confirm",
        title=(_line(payload, "prompt", 1000) if question else _line(payload, "label", 200))
        or ("The assistant asks something" if question else "A change"),
        lines=tuple(
            (_line(i, "label", 60), _line(i, "value", 300)) for i in _maps(payload.get("lines"))
        ),
        choices=tuple(
            Choice(str(c["id"]), _line(c, "label"), _line(c, "detail"))
            for c in choices
            if "id" in c
        ),
        form=payload.get("kind") == "form",
        expires_at=_int(v.get("expiresAt")),
    )


def queue_of(v: Mapping[str, Any]) -> Queue:
    items: list[QueueItem] = []
    for i in _maps(v.get("items")):
        other = i.get("otherConversation")
        items.append(
            QueueItem(
                id=str(i.get("id", "")),
                client_id=str(i.get("clientMessageId", "")),
                text=clean(i.get("text", "")).strip(),
                state=str(i.get("state", "")),
                other=_line(other, "title", 80) if isinstance(other, Mapping) else "",
            )
        )
    return Queue(tuple(items), str(v.get("hold") or ""))
