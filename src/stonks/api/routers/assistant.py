"""The in-app AI assistant (roadmap 20.4). Conversations are yours only.
Sending a message or deciding a pending action answers a server-sent event
stream of :class:`~stonks.app.assistant.AssistantEventView`. The chat
itself needs ``data.read``: each tool the assistant calls checks its own
route's permission, as the signed-in person, and never passes step-up."""

from __future__ import annotations

from collections.abc import AsyncIterable, AsyncIterator
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.sse import EventSourceResponse, ServerSentEvent

from stonks.api.deps import PageDep, PrincipalDep, ServicesDep, needs
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.mounts import Mount
from stonks.api.routers._jobs_common import JOB_CREATED, accepted
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.assistant import (
    ActionDecision,
    AssistantEventView,
    ConversationChoice,
    ConversationChoiceView,
    MessageCreate,
    TurnView,
    event_view,
)
from stonks.app.assistant_models import (
    ModelAdminAction,
    ModelSlotView,
    SwitchRequest,
    SwitchView,
)
from stonks.app.assistant_research import (
    ResearchSessionDetailView,
    ResearchSessionView,
    ResearchStart,
)
from stonks.app.briefings import (
    BriefingPrefsUpdate,
    BriefingPrefsView,
    BriefingRunRequest,
    BriefingRunView,
)
from stonks.app.jobs import Job
from stonks.app.pagination import Page, page_of
from stonks.app.reasons import Reason
from stonks.app.serialize import UtcInput
from stonks.assistant.loop import AssistantEvent
from stonks.auth import Permission

router = APIRouter(
    route_class=SafeJSONRoute,
    prefix="/api/assistant",
    tags=["assistant"],
    responses=PROBLEM_RESPONSES,
)

Events = AsyncIterator[AssistantEvent]


@router.get(
    "/conversations/{conversation_id}/turns",
    response_model=Page[TurnView],
    operation_id="listAssistantTurns",
)
def list_turns(
    conversation_id: str, services: ServicesDep, principal: PrincipalDep, page: PageDep
) -> Page[TurnView]:
    """The trace of one of your conversations: each turn's model, prompt
    version, tool calls and results, and the order drafts it made."""
    return page_of(services.assistant.turns(principal, conversation_id), page)


@router.delete(
    "/freeze",
    status_code=204,
    response_class=Response,
    operation_id="clearAssistantFreeze",
    dependencies=needs(Permission.KILLSWITCH_RESUME),
)
def clear_freeze(
    services: ServicesDep,
    principal: PrincipalDep,
    reason: Annotated[Reason, Query(description="Why, kept in the audit log.")],
) -> Response:
    """Unfreeze your assistant after a burst of writes. Needs a ``reason``
    and a fresh second factor."""
    services.assistant.clear_freeze(principal, reason=reason)
    return Response(status_code=204)


@router.get("/briefings/prefs", response_model=BriefingPrefsView, operation_id="getBriefingPrefs")
def get_briefing_prefs(services: ServicesDep, principal: PrincipalDep) -> BriefingPrefsView:
    """Your research-only briefings before the open and after the close,
    and whether this install sends them at all."""
    return services.briefings.prefs(principal)


@router.put(
    "/briefings/prefs",
    response_model=BriefingPrefsView,
    operation_id="setBriefingPrefs",
    dependencies=needs(Permission.NOTIFICATIONS_MANAGE),
)
def set_briefing_prefs(
    body: BriefingPrefsUpdate, services: ServicesDep, principal: PrincipalDep
) -> BriefingPrefsView:
    """Turn your briefings on or off. They come through your notification
    channels (the feed, push, email, Telegram)."""
    return services.briefings.set_prefs(principal, body)


@router.post(
    "/briefings/run",
    response_model=BriefingRunView,
    operation_id="runBriefings",
    dependencies=needs(Permission.OPERATIONS_RUN),
)
async def run_briefings(
    body: BriefingRunRequest, request: Request, services: ServicesDep
) -> BriefingRunView:
    """Send one kind of briefing to everyone who turned it on now (the
    scheduler runs this before the open and after the close). Research
    only: each briefing runs with read tools only."""
    return await services.briefings.run(request.app, body.kind, body.as_of)


def _message_turn(
    conversation_id: str,
    body: MessageCreate,
    request: Request,
    services: ServicesDep,
    principal: PrincipalDep,
) -> Events:
    # Checked before the stream starts, so a refusal is a normal problem.
    events = services.assistant.open_message(principal, request.app, conversation_id, body)
    return _pausable(events, services.chat_streams, conversation_id)


def _decision_turn(
    conversation_id: str,
    action_id: str,
    body: ActionDecision,
    request: Request,
    services: ServicesDep,
    principal: PrincipalDep,
) -> Events:
    events = services.assistant.open_decision(
        principal, request.app, conversation_id, action_id, body
    )
    return _pausable(events, services.chat_streams, conversation_id)


class _Paused:
    """The stream ends here because the app prepares to restart (CD-53)."""

    def __init__(self, conversation_id: str) -> None:
        self.conversation_id = conversation_id


async def _pausable(events: Events, streams: Any, conversation_id: str) -> Events:
    """Pass the turn's events through; once the drain's grace period is
    over, end the stream after the next event with a ``paused`` marker, so
    the turn stops between steps and never inside a tool call."""
    sid, pause = streams.open(conversation_id)
    try:
        async for event in events:
            yield event
            if pause.is_set():
                yield _Paused(conversation_id)  # type: ignore[misc]
                return
    finally:
        streams.close(sid)
        aclose = getattr(events, "aclose", None)
        if aclose is not None:
            await aclose()


async def _sse(events: Events) -> AsyncIterator[ServerSentEvent]:
    seq = 0
    async for event in events:
        seq += 1
        if isinstance(event, _Paused):
            yield ServerSentEvent(
                data={
                    "conversation_id": event.conversation_id,
                    "resume_after": "update",
                    "text": "Paused for an update. Send your message again after it.",
                },
                event="paused",
                id=str(seq),
            )
            return
        yield ServerSentEvent(data=event_view(event), event=event.kind, id=str(seq))


@router.post(
    "/conversations/{conversation_id}/legacy-messages",
    response_class=EventSourceResponse,
    operation_id="sendAssistantMessageLegacy",
    dependencies=needs(Permission.READ),
    deprecated=True,
)
async def send_message(
    events: Annotated[Events, Depends(_message_turn)],
) -> AsyncIterable[AssistantEventView]:
    """Deprecated: use ``POST /conversations/{id}/messages`` and the event
    stream. Send a message. The answer streams as events (text pieces, tool
    calls and results) and ends with ``done``. A write action stops the
    turn with ``confirm_required``: approve or reject it with the actions
    route."""
    async for item in _sse(events):
        yield item  # type: ignore[misc]  # ServerSentEvent wraps the typed payload


@router.post(
    "/conversations/{conversation_id}/actions/{action_id}",
    response_class=EventSourceResponse,
    operation_id="decideAssistantAction",
    dependencies=needs(Permission.READ),
    deprecated=True,
)
async def decide_action(
    events: Annotated[Events, Depends(_decision_turn)],
) -> AsyncIterable[AssistantEventView]:
    """Deprecated: answer cards with ``POST /turns/{id}/resume``. Approve (run) or reject a write action the assistant asked for. The
    turn then continues as a new event stream."""
    async for item in _sse(events):
        yield item  # type: ignore[misc]


@router.post(
    "/conversations/{conversation_id}/answer-now",
    status_code=204,
    response_class=Response,
    operation_id="answerAssistantNow",
    dependencies=needs(Permission.READ),
)
def answer_now(conversation_id: str, services: ServicesDep, principal: PrincipalDep) -> Response:
    """Stop the running turn's thinking and ask for the answer at once
    (within about 2 s). Nothing happens when the chat is not thinking."""
    services.assistant.answer_now(principal, conversation_id)
    return Response(status_code=204)


@router.put(
    "/conversations/{conversation_id}/choice",
    response_model=ConversationChoiceView,
    operation_id="setAssistantConversationChoice",
    dependencies=needs(Permission.READ),
)
def set_choice(
    conversation_id: str, body: ConversationChoice, services: ServicesDep, principal: PrincipalDep
) -> ConversationChoiceView:
    """Keep this chat's model and thinking choice, so it holds across a
    reload and another device. Null: the defaults."""
    return services.assistant.set_choice(principal, conversation_id, body)


# ---- the model slot (model switching) ---------------------------------------------


@router.get("/model", response_model=ModelSlotView, operation_id="getAssistantModelSlot")
def model_slot(services: ServicesDep, principal: PrincipalDep) -> ModelSlotView:
    """The models a chat may pick with each one's state ("Loaded", "About
    9 s to load", "Not installed", ...), the switch running now, the queue,
    the model server's health, and for admins the model block."""
    return services.assistant_models.status(principal)


@router.post(
    "/model/switches",
    response_model=SwitchView,
    status_code=202,
    operation_id="switchAssistantModel",
    dependencies=needs(Permission.READ),
)
def switch_model(body: SwitchRequest, services: ServicesDep, principal: PrincipalDep) -> SwitchView:
    """Load a model. Only one fits the GPU, so this unloads the other. The
    switch answers at once; follow its phases on the events stream or by
    id. A newer pick of yours replaces a waiting or loading one."""
    return services.assistant_models.switch(principal, body)


@router.post(
    "/model/warm",
    response_model=SwitchView | None,
    operation_id="warmAssistantModelSlot",
    dependencies=needs(Permission.READ),
)
def warm_model(
    body: SwitchRequest, services: ServicesDep, principal: PrincipalDep
) -> SwitchView | None:
    """Warm a chat's model as it opens, only when the model server is idle.
    Null when skipped."""
    return services.assistant_models.warm(principal, body)


@router.get(
    "/model/switches",
    response_model=Page[SwitchView],
    operation_id="listAssistantModelSwitches",
)
def list_switches(
    services: ServicesDep,
    principal: PrincipalDep,
    page: PageDep,
    since: Annotated[
        UtcInput | None, Query(description="Only switches asked for since then.")
    ] = None,
) -> Page[SwitchView]:
    """Your recent switches, newest first: what happened while you were away."""
    return services.assistant_models.list_switches(principal, since=since, window=page)


@router.get(
    "/model/switches/{switch_id}",
    response_model=SwitchView,
    operation_id="getAssistantModelSwitch",
)
def get_switch(switch_id: str, services: ServicesDep, principal: PrincipalDep) -> SwitchView:
    """One of your switches: its phase now, or how it ended."""
    return services.assistant_models.get_switch(principal, switch_id)


@router.post(
    "/model/switches/{switch_id}/cancel",
    response_model=SwitchView,
    operation_id="cancelAssistantModelSwitch",
    dependencies=needs(Permission.READ),
)
def cancel_switch(switch_id: str, services: ServicesDep, principal: PrincipalDep) -> SwitchView:
    """Cancel your switch. If the old model was already unloaded it loads
    back, with its own progress."""
    return services.assistant_models.cancel(principal, switch_id)


@router.post(
    "/model/switches/{switch_id}/retry",
    response_model=SwitchView,
    operation_id="retryAssistantModelSwitch",
    dependencies=needs(Permission.READ),
)
def retry_switch(switch_id: str, services: ServicesDep, principal: PrincipalDep) -> SwitchView:
    """Retry a failed switch now, as a new switch."""
    return services.assistant_models.retry(principal, switch_id)


@router.post(
    "/model/admin",
    response_model=ModelSlotView,
    operation_id="adminAssistantModel",
    dependencies=needs(Permission.SETTINGS_MANAGE),
)
def admin_model(
    body: ModelAdminAction, services: ServicesDep, principal: PrincipalDep
) -> ModelSlotView:
    """Load the default model, unload every model, lock or unlock every
    chat to the default model, or clear failed loads. Written to the audit
    log with the reason."""
    return services.assistant_models.admin(principal, body)


def _model_events(services: ServicesDep, principal: PrincipalDep) -> AsyncIterator[dict[str, Any]]:
    # Checked before the stream starts, so a refusal is a normal problem.
    services.assistant_models._slot()
    return services.assistant_models.events(principal)


@router.get(
    "/model/events",
    response_class=EventSourceResponse,
    operation_id="streamAssistantModelEvents",
)
async def model_events(
    events: Annotated[AsyncIterator[dict[str, Any]], Depends(_model_events)],
) -> AsyncIterable[dict[str, Any]]:
    """Every model switch phase as it starts, for all your open chats:
    ``slot`` first (the state now), then ``switch`` events with a switch
    view, and ``keepalive`` every 15 s. Closing the stream never cancels a
    switch."""
    seq = 0
    async for item in events:
        seq += 1
        yield ServerSentEvent(data=item, event=item["kind"], id=str(seq))  # type: ignore[misc]


# ---- the research loop (roadmap 22.9) ---------------------------------------------


@router.post(
    "/research",
    **JOB_CREATED,
    operation_id="startAssistantResearch",
    dependencies=needs(Permission.LAB_RUN),
)
def start_research(
    body: ResearchStart, services: ServicesDep, principal: PrincipalDep, response: Response
) -> Job:
    """Start a research session: the assistant proposes lab trials for your
    goal and runs them under the session's budgets. Every proposal is
    recorded with its hypothesis before it runs, every trial is counted in
    the trial ledger, and validation windows start after the model's
    training cutoff. It never registers or promotes a strategy. Follow the
    job, then read the session."""
    return accepted(services.research.start(principal, body), response)


@router.get(
    "/research",
    response_model=Page[ResearchSessionView],
    operation_id="listAssistantResearch",
)
def list_research(
    services: ServicesDep, principal: PrincipalDep, page: PageDep
) -> Page[ResearchSessionView]:
    """Your research sessions, newest first."""
    return services.research.list(principal, limit=page.limit, offset=page.offset)


@router.get(
    "/research/{session_id}",
    response_model=ResearchSessionDetailView,
    operation_id="getAssistantResearch",
)
def get_research(
    session_id: str, services: ServicesDep, principal: PrincipalDep
) -> ResearchSessionDetailView:
    """One of your research sessions with every proposal: its hypothesis,
    whether it ran or why not, and its lab run in the trial ledger."""
    return services.research.get(principal, session_id)


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (Mount(router),)
