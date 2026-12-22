"""BriefingService: research-only briefings before the open and after the
close (roadmap 23.8). The rules live in :mod:`stonks.assistant.briefings`.

A briefing is one assistant turn per person, in a research-only
conversation of its own, as that person with the ``read`` scope only. The
answer (grounding-checked like any reply) stays in that conversation, and
the notification router sends a one-line teaser that opens it: the feed,
Web Push, email and Telegram never carry an amount (REQ-NOTIF-BRIEF-5).

When the model server does not answer, nobody gets a briefing and the
admins hear it once that day (REQ-NOTIF-BRIEF-9).

A person whose markets are all closed that day gets none (REQ-NOTIF-BRIEF-6):
their markets are the exchanges of what they hold or watch, or the US market
when they follow nothing. Each briefing has ``person_seconds`` (120 s by
default). One that runs out of time or fails leaves that person one feed note
instead of nothing (REQ-NOTIF-BRIEF-8)."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, date, datetime
from typing import Any
from urllib.parse import quote

import anyio
from pydantic import BaseModel

from stonks.accounts import PortfolioRepository, Scope
from stonks.accounts.users import UserRepository
from stonks.app.assistant import AssistantService
from stonks.app.context import AppContext
from stonks.assistant import briefings
from stonks.assistant.briefings import BriefingBook, BriefingKind, BriefingPrefs
from stonks.assistant.chat_store import ChatStore
from stonks.assistant.guard import Gate
from stonks.assistant.loop import AgentLoop
from stonks.assistant.store import ConversationStore
from stonks.auth import ApiScope, Permission, Principal, require
from stonks.logging import get_logger
from stonks.notify.events import Audience, Event
from stonks.production.live.stamp import BookStamps

_log = get_logger("stonks.app.briefings")

Publish = Callable[[Event], Any]

#: The run's ``skipped`` reason while the model server does not answer.
MODEL_DOWN = "the model is not reachable"
#: Longest wait for the model server's sign of life before a run.
PING_SECONDS = 15.0


class BriefingPrefsView(BaseModel):
    #: The install sends briefings (``[assistant.briefings] enabled`` and an
    #: assistant endpoint). Your switches only act when this is true.
    available: bool
    pre_open: bool
    post_close: bool


class BriefingPrefsUpdate(BaseModel):
    pre_open: bool
    post_close: bool


class BriefingRunRequest(BaseModel):
    kind: BriefingKind
    as_of: date | None = None


class BriefingRunView(BaseModel):
    kind: BriefingKind
    as_of: date
    #: Why nothing ran (off, no assistant endpoint), else null.
    skipped: str | None = None
    people: int = 0
    sent: int = 0
    failed: int = 0
    #: People skipped because all their markets are closed that day.
    closed: int = 0


class BriefingService:
    def __init__(
        self,
        context: AppContext,
        assistant: AssistantService,
        *,
        publish: Publish | None = None,
    ) -> None:
        self._ctx = context
        self._assistant = assistant
        self._publish = publish

    @property
    def available(self) -> bool:
        cfg = self._ctx.settings.assistant
        return cfg.enabled and cfg.briefings.enabled

    # ---- prefs ------------------------------------------------------------------

    def prefs(self, principal: Principal) -> BriefingPrefsView:
        require(principal, Permission.READ)
        with self._ctx.state() as state:
            p = briefings.get_prefs(state, principal.user_id)
        return BriefingPrefsView(
            available=self.available, pre_open=p.pre_open, post_close=p.post_close
        )

    def set_prefs(self, principal: Principal, body: BriefingPrefsUpdate) -> BriefingPrefsView:
        require(principal, Permission.NOTIFICATIONS_MANAGE)
        with self._ctx.state() as state:
            briefings.set_prefs(
                state, principal.user_id, BriefingPrefs(body.pre_open, body.post_close)
            )
        return self.prefs(principal)

    # ---- the run ------------------------------------------------------------------

    async def run(self, app: Any, kind: BriefingKind, as_of: date | None = None) -> BriefingRunView:
        """Every person who turned ``kind`` on gets one briefing."""
        day = as_of or datetime.now(UTC).date()
        view = BriefingRunView(kind=kind, as_of=day)
        if not self._ctx.settings.assistant.briefings.enabled:
            return view.model_copy(update={"skipped": "briefings are off"})
        if not self._ctx.settings.assistant.enabled:
            return view.model_copy(update={"skipped": "no assistant endpoint"})
        with self._ctx.state() as state:
            wanted = briefings.subscribers(state, kind)
            people = [uid for uid in wanted if markets_open(state, uid, day)]
            users = {uid: UserRepository(state).get(uid) for uid in people}
        closed = len(wanted) - len(people)
        view = view.model_copy(update={"closed": closed})
        if people and not await self._model_up():
            self._tell_admins(day)
            return view.model_copy(update={"people": len(people), "skipped": MODEL_DOWN})
        sent = failed = 0
        seconds = self._ctx.settings.assistant.briefings.person_seconds
        for uid, user in users.items():
            try:
                with anyio.fail_after(seconds):
                    conversation_id = await self._brief(app, user, kind, day)
                if conversation_id:
                    self._deliver(uid, kind, day, conversation_id)
                    sent += 1
                    continue
                failed += 1
                self._tell_person(uid, kind, day)
            except Exception as exc:  # one person's failure never stops the others
                failed += 1
                _log.warning("briefing.failed", user_id=uid, kind=kind, error=type(exc).__name__)
                self._tell_person(uid, kind, day)
            if not await self._model_up():  # it went away during the run
                self._tell_admins(day)
                failed = len(people) - sent
                break
        return view.model_copy(update={"people": len(people), "sent": sent, "failed": failed})

    async def _model_up(self) -> bool:
        """Whether the model server answers now."""
        try:
            with anyio.fail_after(PING_SECONDS):
                await self._assistant.model_factory(self._assistant.config).ping()
        except Exception as exc:  # any failure means no briefing can be written
            _log.warning("briefing.model_down", error=type(exc).__name__)
            return False
        return True

    def _tell_admins(self, day: date) -> None:
        """Once a day, whichever briefing finds the model down first."""
        self._send(
            Event(
                category="system",
                title="Briefings were not sent",
                body=(
                    "The assistant's model server does not answer, so nobody got a briefing."
                    " Start it and check the assistant's model address."
                ),
                audience=Audience.admins(),
                level="warning",
                dedupe_key=f"briefing_model_down:{day.isoformat()}",
                deep_link="/health",
            )
        )

    def _tell_person(self, user_id: str, kind: BriefingKind, day: date) -> None:
        """One feed note for a briefing that failed or ran out of time
        (REQ-NOTIF-BRIEF-8). It never stops the run."""
        try:
            self._send(
                Event(
                    category="briefing",
                    title=f"{briefings.TITLES[kind]}: no briefing this time",
                    body="Your briefing could not be written this time. The next one comes as usual.",
                    audience=Audience.users(user_id),
                    urgency="low",
                    dedupe_key=f"briefing_failed:{kind}:{day.isoformat()}",
                    deep_link="/assistant",
                )
            )
        except Exception as exc:  # the note is a side channel
            _log.warning("briefing.note_failed", user_id=user_id, error=type(exc).__name__)

    def _books(self, user: Any) -> list[BriefingBook]:
        """The person's portfolios with their PAPER or LIVE stamp."""
        with self._ctx.state() as state:
            stamps = BookStamps(state, self._ctx.settings)
            return [
                BriefingBook(" ".join(p.name.split()), stamps.get(p.id).label)
                for p in PortfolioRepository(state).list(Scope.for_user(user))
                if p.status != "archived"
            ]

    async def _brief(self, app: Any, user: Any, kind: BriefingKind, day: date) -> str | None:
        """Write the briefing. The id of its conversation, or ``None`` when
        the model gave no answer."""
        # the loaded model when the settings allow it: no switch (CHAT-MODEL-28)
        base = self._assistant.config
        cfg = self._assistant.scheduled_config(base, use_loaded=base.briefings.use_loaded_model)
        # read scope only and a research-only gate: no write can happen
        principal = Principal.create(
            user_id=user.id,
            kind=user.kind,
            role=user.role,
            scopes=[ApiScope.READ],
            mfa_fresh=False,
            via="assistant",
        )
        books = self._books(user)
        store = ConversationStore(self._ctx.state)
        title = f"{briefings.TITLES[kind]} {day.isoformat()}"
        conv = store.create(user.id, title, research_only=True)
        bridge = self._assistant.bridge_factory(app, principal)
        loop = AgentLoop(
            self._assistant.scheduled_model_factory(cfg),
            bridge,
            store,
            cfg,
            gate=Gate(research_only=True, order_tools=False, reason="briefing"),
            owner_id=user.id,
        )
        answered = True
        try:
            async for event in loop.send(conv.id, briefings.prompt_for(kind, books)):
                if event.kind == "error":  # out of time, out of steps, the model failed
                    answered = False
        finally:
            await bridge.aclose()
        answers = [m for m in store.messages(conv.id) if m.role == "assistant" and m.content]
        if not answered or not answers or not answers[-1].content.strip():
            return None
        text = briefings.with_stamps(answers[-1].content, books)
        if text != answers[-1].content:
            ChatStore(self._ctx.state).update_message(answers[-1].id, content=text)
        return conv.id

    def _deliver(self, user_id: str, kind: BriefingKind, day: date, conversation_id: str) -> None:
        """A teaser only: the briefing names holdings and amounts, so its text
        stays in the app, in its own conversation (REQ-NOTIF-BRIEF-5)."""
        event = Event(
            category="briefing",  # its own switches (REQ-NOTIF-ROUTE-14)
            title=f"{briefings.TITLES[kind]}: your briefing",
            body="Your briefing is ready. Open it to read it.",
            audience=Audience.users(user_id),
            dedupe_key=f"briefing:{kind}:{day.isoformat()}",
            deep_link=f"/assistant/{quote(conversation_id, safe='')}",
        )
        self._send(event)

    def _send(self, event: Event) -> None:
        if self._publish is not None:
            self._publish(event)
            return
        from stonks.notify.router import configured_router

        with self._ctx.state() as state:
            configured_router(state).publish(event)


def markets_open(state: Any, user_id: str, day: date) -> bool:
    """Whether any of the person's markets has a session on ``day``
    (REQ-NOTIF-BRIEF-6). Their markets are the exchanges of what they hold
    or watch, or the US market when none is known."""
    from stonks.calendars.tracking import tracked_tickers
    from stonks.scheduling.calendar import US_CALENDAR, calendar_for_ticker, get_calendar

    calendars: dict[int, Any] = {}  # by instance: calendars are cached
    try:
        tickers = tracked_tickers(state, user_id)
    except Exception as exc:  # not knowing the markets never holds a briefing back
        _log.warning("briefing.markets_unknown", user_id=user_id, error=type(exc).__name__)
        return True
    for ticker in tickers:
        try:
            cal = calendar_for_ticker(ticker)
        except Exception:  # an unknown exchange says nothing about the day
            continue
        calendars[id(cal)] = cal
    if not calendars:
        us = get_calendar(US_CALENDAR)
        calendars[id(us)] = us
    for cal in calendars.values():
        try:
            if cal.is_trading_day(day):
                return True
        except Exception:  # outside the calendar's range: do not hold the briefing back
            return True
    return False
