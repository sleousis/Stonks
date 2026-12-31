"""The agentic chat routes (design: docs/design/assistant-chat.md).

Turns run on the server, not in the request: a send stores the message and
answers 202, and the answer streams on the conversation's event stream
(AG-UI events over SSE, ``GET /conversations/{id}/events``). Only the stop
route cancels a turn; a dropped connection never does.

Every route needs ``data.read`` (admin routes need settings permissions,
Save to journal needs ``portfolio.manage``)
and only ever sees the signed-in person's own chats, skills and
attachments: anyone else's id answers 404, admins included.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Annotated, Literal

from fastapi import APIRouter, File, Form, Header, Path, Query, Request, Response, UploadFile
from fastapi.responses import StreamingResponse

from stonks.api.deps import SHOWN_ONCE, PageDep, PrincipalDep, ServicesDep, needs
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.mounts import Mount
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.assistant_views import (
    ActiveVersionSet,
    AssistantMetricsView,
    AssistantResumeRequest,
    AssistantStatusView,
    AttachmentView,
    BranchImpactView,
    BtwRequest,
    BtwView,
    CaseDetailView,
    CaseView,
    ChatShareCreate,
    ChatShareCreated,
    ChatShareView,
    ConversationCreate,
    ConversationDetailView,
    ConversationUpdate,
    ConversationView,
    CreatedKind,
    CreatedObjectView,
    DefaultModelSet,
    EvalCandidateView,
    FeedbackSet,
    JournalSave,
    JournalSavedView,
    MemoryCreate,
    MemoryUpdate,
    MemoryView,
    MentionPage,
    MessageSend,
    MessageView,
    PrefsUpdate,
    PrefsView,
    PresenceSet,
    PromptHistoryItem,
    PurgeResult,
    QueueItemUpdate,
    QueueItemView,
    QueueSnapshotView,
    RegenerateRequest,
    RemoteModelAccept,
    RetryRequest,
    SearchPage,
    SeenSet,
    SendResult,
    SharedChatView,
    SkillDryRun,
    SkillDryRunView,
    SkillImport,
    SkillVersionView,
    SkillView,
    SkillWrite,
    StarterView,
    SuggestedOrderStatusView,
    SummarizeRequest,
    ToolCatalogView,
    ToolResultView,
    ToolUndoView,
    TurnAccepted,
    TurnStopView,
    TurnTraceView,
    WhileAwayView,
)
from stonks.app.pagination import Page
from stonks.auth import Permission

router = APIRouter(
    route_class=SafeJSONRoute,
    prefix="/api/assistant",
    tags=["assistant"],
    responses=PROBLEM_RESPONSES,
)

READ = needs(Permission.READ)


def attachment_disposition(name: str) -> str:
    """``Content-Disposition`` for a download: an ASCII fallback name and the
    UTF-8 name (RFC 6266), so any file name is a valid header and a quote or
    a non-Latin-1 letter never breaks it or fails the response."""
    from urllib.parse import quote

    ascii_name = (
        "".join(ch if 32 <= ord(ch) < 127 and ch not in '"\\;' else "_" for ch in name).strip()
        or "file"
    )
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name, safe='')}"


SSE_HEADERS = {
    "Cache-Control": "no-cache",
    "X-Accel-Buffering": "no",
    "X-Stonks-Agui": "1",
}


# ---- status, warm, starters, tools ---------------------------------------------------


@router.get("/status", response_model=AssistantStatusView, operation_id="getAssistantStatus")
async def assistant_status(services: ServicesDep, principal: PrincipalDep) -> AssistantStatusView:
    """The model, its health and limits, your envelope and caps. Bounded:
    a stuck model server never stalls this route."""
    return await services.assistant_chat.status(principal)


@router.post(
    "/warm",
    status_code=204,
    response_class=Response,
    operation_id="warmAssistantModel",
    dependencies=READ,
)
async def warm_model(services: ServicesDep, principal: PrincipalDep) -> Response:
    """Ask the model server to load the model now, with no generation.
    At most once a minute, never during another person's turn."""
    await services.assistant_chat.warm(principal)
    return Response(status_code=204)


@router.get("/starters", response_model=list[StarterView], operation_id="listAssistantStarters")
async def list_starters(services: ServicesDep, principal: PrincipalDep) -> list[StarterView]:
    """Three or four starter prompts built from your own data and role."""
    return services.assistant_chat.starters(principal)


@router.get("/tools", response_model=ToolCatalogView, operation_id="listAssistantTools")
async def list_tools(
    services: ServicesDep,
    principal: PrincipalDep,
    conversation_id: Annotated[str | None, Query(max_length=40)] = None,
) -> ToolCatalogView:
    """The tools the assistant may use for you, by category, with the
    writes that run without asking."""
    return await services.assistant_chat.tools(principal, conversation_id)


# ---- conversations ------------------------------------------------------------------------


@router.get(
    "/conversations",
    response_model=Page[ConversationView],
    operation_id="listAssistantConversations",
)
async def list_conversations(
    services: ServicesDep,
    principal: PrincipalDep,
    page: PageDep,
    q: Annotated[str | None, Query(max_length=200)] = None,
    archived: bool = False,
    deleted: bool = False,
) -> Page[ConversationView]:
    """Your conversations: pinned first, then most recent. ``archived`` or
    ``deleted`` (Recently deleted) list those instead."""
    return services.assistant_chat.list(
        principal, q=q, archived=archived, deleted=deleted, limit=page.limit, offset=page.offset
    )


@router.post(
    "/conversations",
    response_model=ConversationView,
    status_code=201,
    operation_id="createAssistantConversation",
    dependencies=READ,
)
async def create_conversation(
    body: ConversationCreate, services: ServicesDep, principal: PrincipalDep
) -> ConversationView:
    """A new conversation. The console calls this on the first send."""
    return services.assistant_chat.create(principal, body)


@router.get(
    "/conversations/{conversation_id}",
    response_model=ConversationDetailView,
    operation_id="getAssistantConversation",
)
async def get_conversation(
    conversation_id: str,
    services: ServicesDep,
    principal: PrincipalDep,
    before_id: Annotated[int | None, Query(ge=1)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 40,
    focus_message_id: Annotated[int | None, Query(ge=1)] = None,
) -> ConversationDetailView:
    """One page of the active path (newest ``limit`` messages, or those
    before ``before_id``), the version info at each branch point, the
    queue, a pending card and what happened while you were away.
    ``focus_message_id`` makes that message's branch the shown one."""
    return services.assistant_chat.detail(
        principal,
        conversation_id,
        before_id=before_id,
        limit=limit,
        focus_message_id=focus_message_id,
    )


@router.patch(
    "/conversations/{conversation_id}",
    response_model=ConversationView,
    operation_id="updateAssistantConversation",
    dependencies=READ,
)
async def update_conversation(
    conversation_id: str, body: ConversationUpdate, services: ServicesDep, principal: PrincipalDep
) -> ConversationView:
    """Rename, pin, archive, pin a skill or a portfolio, turn Thinking or
    Ask before any change on or off, or set the tool categories."""
    return services.assistant_chat.update(principal, conversation_id, body)


@router.delete(
    "/conversations/{conversation_id}",
    status_code=204,
    response_class=Response,
    operation_id="deleteAssistantConversation",
    dependencies=READ,
)
async def delete_conversation(
    conversation_id: str,
    services: ServicesDep,
    principal: PrincipalDep,
    discard_orders: bool = False,
) -> Response:
    """Move a conversation to Recently deleted. It is purged after the
    retention window. ``discard_orders`` also withdraws its pending
    suggested orders; otherwise they stay in Approvals."""
    await services.assistant_chat.delete(principal, conversation_id, discard_orders=discard_orders)
    return Response(status_code=204)


@router.get(
    "/conversations/{conversation_id}/suggested-orders",
    response_model=list[SuggestedOrderStatusView],
    operation_id="listAssistantSuggestedOrderStatuses",
    dependencies=READ,
)
def suggested_order_statuses(
    conversation_id: str, services: ServicesDep, principal: PrincipalDep
) -> list[SuggestedOrderStatusView]:
    """Each suggested order of the conversation with the status its card
    shows now: the draft's, or once approved its order's (submitted,
    working, filled, cancelled). An open chat reads it every few seconds,
    so a change made on another device shows within 5 s."""
    return services.assistant_chat.suggested_statuses(principal, conversation_id)


@router.post(
    "/conversations/{conversation_id}/restore",
    response_model=ConversationView,
    operation_id="restoreAssistantConversation",
    dependencies=READ,
)
async def restore_conversation(
    conversation_id: str, services: ServicesDep, principal: PrincipalDep
) -> ConversationView:
    """Bring a conversation back from Recently deleted."""
    return services.assistant_chat.restore(principal, conversation_id)


@router.post(
    "/conversations/{conversation_id}/purge",
    status_code=204,
    response_class=Response,
    operation_id="purgeAssistantConversation",
    dependencies=READ,
)
async def purge_conversation(
    conversation_id: str, services: ServicesDep, principal: PrincipalDep
) -> Response:
    """Delete forever now (CHAT-LIST-14): the hard purge of a chat in
    Recently deleted, at once instead of after the retention window. A chat
    not in Recently deleted gets 409 ``not_deleted``."""
    services.assistant_chat.purge_now(principal, conversation_id)
    return Response(status_code=204)


@router.post(
    "/conversations/{conversation_id}/share",
    response_model=ChatShareCreated,
    status_code=201,
    operation_id="shareAssistantConversation",
    dependencies=[*READ, SHOWN_ONCE],
)
async def share_conversation(
    conversation_id: str, body: ChatShareCreate, services: ServicesDep, principal: PrincipalDep
) -> ChatShareCreated:
    """A read-only link to this chat as it is now (CHAT-LIST-9). It opens for
    anyone signed in to this Stonks, with account numbers and IBANs masked
    and tool data hidden unless ``showToolData``. An earlier link of the chat
    stops working. The token is in this answer only. An empty chat gets 409
    ``empty_chat``, and a temporary chat 409 ``temporary``."""
    return services.assistant_chat.share(principal, conversation_id, body)


@router.get(
    "/conversations/{conversation_id}/share",
    response_model=ChatShareView | None,
    operation_id="getAssistantConversationShare",
    dependencies=READ,
)
async def conversation_share(
    conversation_id: str, services: ServicesDep, principal: PrincipalDep
) -> ChatShareView | None:
    """This chat's working share link, without its token, or null."""
    return services.assistant_chat.share_state(principal, conversation_id)


@router.delete(
    "/conversations/{conversation_id}/share",
    status_code=204,
    response_class=Response,
    operation_id="unshareAssistantConversation",
    dependencies=READ,
)
async def unshare_conversation(
    conversation_id: str, services: ServicesDep, principal: PrincipalDep
) -> Response:
    """Stop sharing: the chat's link stops working at once."""
    services.assistant_chat.unshare(principal, conversation_id)
    return Response(status_code=204)


@router.get(
    "/shared/{token}",
    response_model=SharedChatView,
    operation_id="getSharedAssistantChat",
    dependencies=READ,
)
async def shared_chat(
    token: Annotated[str, Path(min_length=8, max_length=64)],
    services: ServicesDep,
    principal: PrincipalDep,
) -> SharedChatView:
    """A chat someone shared with a link, read only, as it was when they
    made the link. A wrong or closed link answers 404."""
    return services.assistant_chat.shared(principal, token)


@router.put(
    "/conversations/{conversation_id}/seen",
    status_code=204,
    response_class=Response,
    operation_id="markAssistantConversationSeen",
    dependencies=READ,
)
async def mark_seen(
    conversation_id: str, body: SeenSet, services: ServicesDep, principal: PrincipalDep
) -> Response:
    """You have seen this conversation's events up to ``seq``."""
    services.assistant_chat.mark_seen(principal, conversation_id, body.seq)
    return Response(status_code=204)


@router.get(
    "/conversations/{conversation_id}/away",
    response_model=WhileAwayView | None,
    operation_id="getAssistantConversationAway",
)
async def while_away(
    conversation_id: str, services: ServicesDep, principal: PrincipalDep
) -> WhileAwayView | None:
    """What happened since you last saw this conversation: answers, suggested
    orders, lab runs and halts, oldest first. Null when nothing did or you
    never saw it. Read it before marking the conversation seen."""
    return services.assistant_chat.away(principal, conversation_id)


@router.get("/search", response_model=SearchPage, operation_id="searchAssistantMessages")
async def search_messages(
    services: ServicesDep,
    principal: PrincipalDep,
    q: Annotated[str, Query(min_length=1, max_length=200)],
    cursor: Annotated[str | None, Query(max_length=64)] = None,
) -> SearchPage:
    """Search the text of your messages and answers."""
    return services.assistant_chat.search(principal, q, cursor=cursor)


@router.get(
    "/prompt-history",
    response_model=Page[PromptHistoryItem],
    operation_id="listAssistantPromptHistory",
    dependencies=READ,
)
async def prompt_history(
    services: ServicesDep,
    principal: PrincipalDep,
    page: PageDep,
    q: Annotated[str, Query(max_length=200)] = "",
    scope: Annotated[Literal["chat", "all"], Query()] = "all",
    conversation_id: Annotated[str | None, Query(alias="conversationId", max_length=64)] = None,
) -> Page[PromptHistoryItem]:
    """Your own sent prompts, newest first, a repeat of the one before
    merged. ``scope=chat`` keeps one chat's (``conversationId``)."""
    return services.assistant_chat.prompt_history(
        principal, page, q=q, scope=scope, conversation_id=conversation_id
    )


@router.get("/mentions", response_model=MentionPage, operation_id="searchAssistantMentions")
async def search_mentions(
    services: ServicesDep,
    principal: PrincipalDep,
    q: Annotated[str, Query(max_length=100)] = "",
    kinds: Annotated[list[str] | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=20)] = 5,
) -> MentionPage:
    """Things you can name with @: tickers, portfolios, strategies, lab
    runs, universes, screens, watchlists, factors and chats. Answers within
    3 s; a slow kind is listed under ``skipped``."""
    import anyio
    from anyio import to_thread

    try:
        with anyio.fail_after(3):
            return await to_thread.run_sync(
                lambda: services.assistant_chat.mentions(principal, q, kinds, limit),
                abandon_on_cancel=True,
            )
    except TimeoutError:
        return MentionPage(items=[], skipped=list(kinds or []) or ["all"])


# ---- the event stream ----------------------------------------------------------------------


@router.get(
    "/conversations/{conversation_id}/events",
    response_class=StreamingResponse,
    operation_id="streamAssistantEvents",
    responses={
        200: {
            "content": {
                "text/event-stream": {
                    "itemSchema": {
                        "type": "object",
                        "description": "One SSE frame: id is the event seq, data one AG-UI"
                        " event as typed in web/src/app/api/assistant-events.ts.",
                        "properties": {
                            "id": {"type": "string"},
                            "data": {
                                "contentMediaType": "application/json",
                                "contentSchema": {"type": "object"},
                            },
                        },
                    }
                }
            },
            "description": "AG-UI events",
        }
    },
)
async def stream_events(
    conversation_id: str,
    request: Request,
    services: ServicesDep,
    principal: PrincipalDep,
    last_event_id: Annotated[str | None, Header(alias="Last-Event-ID")] = None,
    after: Annotated[int | None, Query(ge=0, description="Same as Last-Event-ID.")] = None,
    visible: Annotated[int, Query(ge=0, le=1)] = 1,
) -> StreamingResponse:
    """AG-UI events of this conversation (``web/src/app/api/assistant-events.ts``).
    Each event has ``id: <seq>``; reconnect with ``Last-Event-ID`` to get
    every event after it. A heartbeat comes every 15 s with no id."""
    after_seq = after
    if after_seq is None and last_event_id and last_event_id.strip().isdigit():
        after_seq = int(last_event_id.strip())
    stream: AsyncIterator[str] = await services.assistant_chat.open_events(
        principal,
        conversation_id,
        after_seq=after_seq,
        visible=bool(visible),
        disconnected=request.is_disconnected,
    )
    return StreamingResponse(stream, media_type="text/event-stream", headers=SSE_HEADERS)


# ---- sending, versions and turns --------------------------------------------------------


@router.post(
    "/conversations/{conversation_id}/messages",
    response_model=SendResult,
    status_code=202,
    operation_id="sendAssistantMessage",
    dependencies=READ,
)
async def send_message(
    conversation_id: str, body: MessageSend, services: ServicesDep, principal: PrincipalDep
) -> SendResult:
    """Store your message, then start the turn or queue it. The answer
    streams on the event stream. Sending again with the same
    ``clientMessageId`` returns the stored message and its turn."""
    return services.assistant_chat.send(principal, conversation_id, body)


@router.get(
    "/conversations/{conversation_id}/branch-impact",
    response_model=BranchImpactView,
    operation_id="getAssistantBranchImpact",
)
async def branch_impact(
    conversation_id: str,
    services: ServicesDep,
    principal: PrincipalDep,
    from_message_id: Annotated[int, Query(ge=1)],
) -> BranchImpactView:
    """Suggested orders and changes after this message on the shown path:
    what an edit or a regenerate would leave behind."""
    return services.assistant_chat.branch_impact(principal, conversation_id, from_message_id)


@router.put(
    "/conversations/{conversation_id}/active-version",
    response_model=ConversationDetailView,
    operation_id="setAssistantActiveVersion",
    dependencies=READ,
)
async def set_active_version(
    conversation_id: str, body: ActiveVersionSet, services: ServicesDep, principal: PrincipalDep
) -> ConversationDetailView:
    """Show another version: the newest path under that message."""
    return services.assistant_chat.set_active_version(principal, conversation_id, body.message_id)


@router.post(
    "/messages/{message_id}/regenerate",
    response_model=TurnAccepted,
    status_code=202,
    operation_id="regenerateAssistantAnswer",
    dependencies=READ,
)
async def regenerate(
    message_id: int, body: RegenerateRequest, services: ServicesDep, principal: PrincipalDep
) -> TurnAccepted:
    """A new answer version for this user message (or the user message
    above this answer). Writes are never run again."""
    return services.assistant_chat.regenerate(principal, message_id, body)


@router.post(
    "/messages/{message_id}/branch-to-new",
    response_model=ConversationView,
    status_code=201,
    operation_id="branchAssistantConversation",
    dependencies=READ,
)
async def branch_to_new(
    message_id: int, services: ServicesDep, principal: PrincipalDep
) -> ConversationView:
    """A new conversation with the shown path up to this message."""
    return services.assistant_chat.branch_to_new(principal, message_id)


@router.put(
    "/messages/{message_id}/feedback",
    response_model=MessageView,
    operation_id="setAssistantFeedback",
    dependencies=READ,
)
async def set_feedback(
    message_id: int, body: FeedbackSet, services: ServicesDep, principal: PrincipalDep
) -> MessageView:
    """Thumbs up or down on an answer, with an optional note. Share for
    review freezes a copy for the admins' eval set."""
    return services.assistant_chat.feedback(principal, message_id, body)


@router.post(
    "/messages/{message_id}/journal",
    status_code=201,
    response_model=JournalSavedView,
    operation_id="saveAssistantAnswerToJournal",
    dependencies=needs(Permission.PORTFOLIO_MANAGE),
)
async def save_to_journal(
    message_id: int, body: JournalSave, services: ServicesDep, principal: PrincipalDep
) -> JournalSavedView:
    """Save the whole answer as a journal note on one ticker or one of your
    playbooks, with the sources its figures were checked against and the
    as-of time of that data (CHAT-MSG-10)."""
    return services.assistant_chat.save_to_journal(principal, message_id, body)


@router.get(
    "/tool-results/{tool_call_id}",
    response_model=ToolResultView,
    operation_id="getAssistantToolResult",
)
async def get_tool_result(
    tool_call_id: str, services: ServicesDep, principal: PrincipalDep
) -> ToolResultView:
    """A tool's full result (the model saw a shortened one)."""
    return services.assistant_chat.tool_result(principal, tool_call_id)


@router.get(
    "/created-objects",
    response_model=list[CreatedObjectView],
    operation_id="listAssistantCreatedObjects",
)
async def list_created_objects(
    services: ServicesDep, principal: PrincipalDep, kind: CreatedKind
) -> list[CreatedObjectView]:
    """Your newest 1000 price alerts, strategy drafts, jobs or watchlists
    that a chat created, each with the chat it came from, so their pages
    can say Created by assistant and link back. Chats in Recently deleted
    are left out."""
    return services.assistant_chat.created_objects(principal, kind)


@router.post(
    "/conversations/{conversation_id}/tool-calls/{tool_call_id}/undo",
    response_model=ToolUndoView,
    operation_id="undoAssistantToolCall",
    dependencies=READ,
)
async def undo_tool_call(
    conversation_id: str, tool_call_id: str, services: ServicesDep, principal: PrincipalDep
) -> ToolUndoView:
    """Undo a change the assistant made without asking (a price alert, a
    started job) by running its inverse as you, once. 409 when the change
    has no inverse, was already undone or the inverse failed."""
    return await services.assistant_chat.undo_tool_call(principal, conversation_id, tool_call_id)


@router.post(
    "/turns/{turn_id}/stop",
    status_code=202,
    response_model=TurnStopView,
    operation_id="stopAssistantTurn",
    dependencies=READ,
)
async def stop_turn(turn_id: str, services: ServicesDep, principal: PrincipalDep) -> TurnStopView:
    """Stop a running turn. Answers at once, after ``stonks.stop_ack`` is
    on the stream; the run's RUN_FINISHED (ending ``stopped``) ends it. The
    model request closes within a second, a running write finishes, and the
    partial answer is kept. Idempotent."""
    return await services.assistant_chat.stop(principal, turn_id)


@router.post(
    "/turns/{turn_id}/retry",
    response_model=TurnAccepted,
    status_code=202,
    operation_id="retryAssistantTurn",
    dependencies=READ,
)
async def retry_turn(
    turn_id: str, body: RetryRequest, services: ServicesDep, principal: PrincipalDep
) -> TurnAccepted:
    """Run a stopped or failed turn again as a new answer version."""
    return services.assistant_chat.follow_up(principal, turn_id, "retry", body.client_message_id)


@router.post(
    "/turns/{turn_id}/continue",
    response_model=TurnAccepted,
    status_code=202,
    operation_id="continueAssistantTurn",
    dependencies=READ,
)
async def continue_turn(
    turn_id: str, services: ServicesDep, principal: PrincipalDep
) -> TurnAccepted:
    """Continue an answer cut off at the length limit."""
    return services.assistant_chat.follow_up(principal, turn_id, "continue", None)


@router.post(
    "/turns/{turn_id}/keep-going",
    response_model=TurnAccepted,
    status_code=202,
    operation_id="keepGoingAssistantTurn",
    dependencies=READ,
)
async def keep_going(turn_id: str, services: ServicesDep, principal: PrincipalDep) -> TurnAccepted:
    """Give a turn that hit the step limit more steps."""
    return services.assistant_chat.follow_up(principal, turn_id, "keep_going", None)


@router.post(
    "/turns/{turn_id}/resume",
    response_model=TurnAccepted,
    status_code=202,
    operation_id="resumeAssistantTurn",
    dependencies=READ,
)
async def resume_turn(
    turn_id: str, body: AssistantResumeRequest, services: ServicesDep, principal: PrincipalDep
) -> TurnAccepted:
    """Answer a confirm card or a question. The first answer wins; a
    second device gets 409."""
    return services.assistant_chat.resume(principal, turn_id, body)


@router.post(
    "/turns/{turn_id}/refresh",
    response_model=TurnAccepted,
    status_code=202,
    operation_id="refreshAssistantFigures",
    dependencies=READ,
)
async def refresh_figures(
    turn_id: str, services: ServicesDep, principal: PrincipalDep
) -> TurnAccepted:
    """Ask the same question again with current data."""
    return services.assistant_chat.follow_up(principal, turn_id, "refresh", None)


@router.get(
    "/turns/{turn_id}/trace",
    response_model=TurnTraceView,
    operation_id="getAssistantTurnTrace",
)
async def turn_trace(turn_id: str, services: ServicesDep, principal: PrincipalDep) -> TurnTraceView:
    """A turn's metadata: model, timings, tool steps. Never payloads."""
    return services.assistant_chat.trace(principal, turn_id)


# ---- the queue --------------------------------------------------------------------------


@router.get(
    "/conversations/{conversation_id}/queue",
    response_model=QueueSnapshotView,
    operation_id="listAssistantQueue",
)
async def list_queue(
    conversation_id: str, services: ServicesDep, principal: PrincipalDep
) -> QueueSnapshotView:
    return services.assistant_chat.queue(principal, conversation_id)


@router.patch(
    "/conversations/{conversation_id}/queue/{item_id}",
    response_model=QueueItemView,
    operation_id="updateAssistantQueueItem",
    dependencies=READ,
)
async def update_queue_item(
    conversation_id: str,
    item_id: str,
    body: QueueItemUpdate,
    services: ServicesDep,
    principal: PrincipalDep,
) -> QueueItemView:
    """Edit a queued message before it starts."""
    return services.assistant_chat.update_queue_item(principal, conversation_id, item_id, body)


@router.delete(
    "/conversations/{conversation_id}/queue/{item_id}",
    status_code=204,
    response_class=Response,
    operation_id="removeAssistantQueueItem",
    dependencies=READ,
)
async def remove_queue_item(
    conversation_id: str, item_id: str, services: ServicesDep, principal: PrincipalDep
) -> Response:
    services.assistant_chat.remove_queue_item(principal, conversation_id, item_id)
    return Response(status_code=204)


@router.post(
    "/conversations/{conversation_id}/queue/{item_id}/hold",
    response_model=QueueItemView,
    operation_id="holdAssistantQueueItem",
    dependencies=READ,
)
async def hold_queue_item(
    conversation_id: str, item_id: str, services: ServicesDep, principal: PrincipalDep
) -> QueueItemView:
    """Hold a queued message while you edit it: it shows as waiting_edit and
    nothing in the chat starts until you save, cancel or 5 minutes pass."""
    return services.assistant_chat.hold_queue_item(principal, conversation_id, item_id)


@router.delete(
    "/conversations/{conversation_id}/queue/{item_id}/hold",
    status_code=204,
    response_class=Response,
    operation_id="releaseAssistantQueueItem",
    dependencies=READ,
)
async def release_queue_item(
    conversation_id: str, item_id: str, services: ServicesDep, principal: PrincipalDep
) -> Response:
    """Stop editing a queued message without a change; the queue goes on."""
    services.assistant_chat.release_queue_item(principal, conversation_id, item_id)
    return Response(status_code=204)


@router.post(
    "/conversations/{conversation_id}/queue/return",
    response_model=list[QueueItemView],
    operation_id="returnAssistantQueue",
    dependencies=READ,
)
async def return_queue(
    conversation_id: str, services: ServicesDep, principal: PrincipalDep
) -> list[QueueItemView]:
    """Take every queued message back, in order, in one step."""
    return services.assistant_chat.return_queue(principal, conversation_id)


@router.post(
    "/conversations/{conversation_id}/queue/release",
    status_code=204,
    response_class=Response,
    operation_id="releaseAssistantQueue",
    dependencies=READ,
)
async def release_queue(
    conversation_id: str, services: ServicesDep, principal: PrincipalDep
) -> Response:
    """Send now: start a held queue. An open card is then not run."""
    services.assistant_chat.release_queue(principal, conversation_id)
    return Response(status_code=204)


@router.post(
    "/conversations/{conversation_id}/summarize",
    status_code=204,
    response_class=Response,
    operation_id="summarizeAssistantConversation",
    dependencies=READ,
)
async def summarize(
    conversation_id: str,
    services: ServicesDep,
    principal: PrincipalDep,
    body: SummarizeRequest | None = None,
) -> Response:
    """Summarise turns to free context: the oldest half, or with Rewind
    everything from or up to one message. Originals stay readable."""
    services.assistant_chat.summarize(
        principal,
        conversation_id,
        from_message_id=body.from_message_id if body else None,
        upto_message_id=body.upto_message_id if body else None,
        note=body.note if body else None,
    )
    return Response(status_code=204)


@router.post(
    "/conversations/{conversation_id}/btw",
    response_model=BtwView,
    operation_id="askAssistantSideQuestion",
    dependencies=READ,
    responses={202: {"model": BtwView, "description": "Another answer holds the model."}},
)
async def side_question(
    conversation_id: str,
    body: BtwRequest,
    services: ServicesDep,
    principal: PrincipalDep,
    response: Response,
) -> BtwView:
    """A side question answered from this chat's context, with no tools.
    Nothing is saved. Answers within 60 s, or 202 ``{waiting: true}`` while
    another answer holds the model."""
    view = await services.assistant_chat.btw(principal, conversation_id, body.text)
    if view.waiting:
        response.status_code = 202
    return view


# ---- export -------------------------------------------------------------------------------


@router.get(
    "/conversations/{conversation_id}/export",
    response_class=Response,
    operation_id="exportAssistantConversation",
    responses={
        200: {
            "content": {
                "text/markdown": {"schema": {"type": "string"}},
                "application/json": {"schema": {"type": "object"}},
            }
        }
    },
)
async def export_conversation(
    conversation_id: str,
    services: ServicesDep,
    principal: PrincipalDep,
    format: Literal["md", "json"] = "md",
) -> Response:
    """One conversation as Markdown or JSON. Account numbers are masked."""
    body, media, name = services.assistant_chat.export(principal, conversation_id, format)
    return Response(
        body,
        media_type=media,
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


@router.get(
    "/export",
    response_class=StreamingResponse,
    operation_id="exportAllAssistantData",
    responses={
        200: {"content": {"application/zip": {"schema": {"type": "string", "format": "binary"}}}}
    },
)
async def export_all(services: ServicesDep, principal: PrincipalDep) -> StreamingResponse:
    """Every chat, skill and attachment of yours as one zip."""
    chunks = services.assistant_chat.export_all(principal)
    return StreamingResponse(
        chunks,
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="assistant-export.zip"'},
    )


# ---- skills -------------------------------------------------------------------------------


@router.get("/skills", response_model=list[SkillView], operation_id="listAssistantSkills")
async def list_skills(services: ServicesDep, principal: PrincipalDep) -> list[SkillView]:
    """Built-in skills and your own."""
    return services.assistant_chat.skills(principal)


@router.post(
    "/skills",
    response_model=SkillView,
    status_code=201,
    operation_id="createAssistantSkill",
    dependencies=READ,
)
async def create_skill(
    body: SkillWrite, services: ServicesDep, principal: PrincipalDep
) -> SkillView:
    return services.assistant_chat.create_skill(principal, body)


@router.post(
    "/skills/import",
    response_model=SkillView,
    status_code=201,
    operation_id="importAssistantSkill",
    dependencies=READ,
)
async def import_skill(
    body: SkillImport, services: ServicesDep, principal: PrincipalDep
) -> SkillView:
    """A skill from a SKILL.md text."""
    return services.assistant_chat.import_skill(principal, body.text)


@router.post(
    "/skills/dry-run",
    response_model=SkillDryRunView,
    operation_id="dryRunAssistantSkill",
    dependencies=READ,
)
async def dry_run_skill(
    body: SkillDryRun, services: ServicesDep, principal: PrincipalDep
) -> SkillDryRunView:
    """The tools a skill would offer in a turn now, before it is saved.
    Nothing is saved and no tool runs."""
    return await services.assistant_chat.dry_run_skill(principal, body)


@router.get("/skills/{skill_id}", response_model=SkillView, operation_id="getAssistantSkill")
async def get_skill(skill_id: str, services: ServicesDep, principal: PrincipalDep) -> SkillView:
    return services.assistant_chat.skill(principal, skill_id)


@router.put(
    "/skills/{skill_id}",
    response_model=SkillView,
    operation_id="updateAssistantSkill",
    dependencies=READ,
)
async def update_skill(
    skill_id: str, body: SkillWrite, services: ServicesDep, principal: PrincipalDep
) -> SkillView:
    """Save a new version. A save from an older version answers 409
    ``skill_conflict`` with the newer one under ``current``."""
    return services.assistant_chat.update_skill(principal, skill_id, body)


@router.delete(
    "/skills/{skill_id}",
    status_code=204,
    response_class=Response,
    operation_id="deleteAssistantSkill",
    dependencies=READ,
)
async def delete_skill(skill_id: str, services: ServicesDep, principal: PrincipalDep) -> Response:
    services.assistant_chat.delete_skill(principal, skill_id)
    return Response(status_code=204)


@router.get(
    "/skills/{skill_id}/versions",
    response_model=list[SkillVersionView],
    operation_id="listAssistantSkillVersions",
)
async def skill_versions(
    skill_id: str, services: ServicesDep, principal: PrincipalDep
) -> list[SkillVersionView]:
    return services.assistant_chat.skill_versions(principal, skill_id)


@router.get(
    "/skills/{skill_id}/export",
    response_class=Response,
    operation_id="exportAssistantSkill",
    responses={200: {"content": {"text/markdown": {"schema": {"type": "string"}}}}},
)
async def export_skill(skill_id: str, services: ServicesDep, principal: PrincipalDep) -> Response:
    """The skill as a SKILL.md file."""
    text, name = services.assistant_chat.export_skill(principal, skill_id)
    return Response(
        text,
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": attachment_disposition(name)},
    )


# ---- attachments --------------------------------------------------------------------------


@router.post(
    "/attachments",
    response_model=AttachmentView,
    status_code=201,
    operation_id="uploadAssistantAttachment",
    dependencies=READ,
)
async def upload_attachment(
    file: Annotated[UploadFile, File()],
    services: ServicesDep,
    principal: PrincipalDep,
    conversation_id: Annotated[str | None, Form()] = None,
) -> AttachmentView:
    """A text, CSV, Markdown, JSON or image file. The type comes from the
    file's first bytes. Refusals answer 413, 415, 422 or 507 with a reason
    code."""
    return await services.assistant_chat.upload(principal, file, conversation_id)


@router.post(
    "/attachments/video",
    response_model=AttachmentView,
    status_code=201,
    operation_id="uploadAssistantVideoFrames",
    dependencies=READ,
)
async def upload_video_frames(
    frames: Annotated[list[UploadFile], File()],
    meta: Annotated[str, Form(max_length=4000)],
    services: ServicesDep,
    principal: PrincipalDep,
    conversation_id: Annotated[str | None, Form()] = None,
) -> AttachmentView:
    """Key frames (JPEG, at most 8) the browser cut from a video, with
    ``meta`` JSON ``{name, durationS, width, height, frameTimes}``."""
    return await services.assistant_chat.upload_video(principal, frames, meta, conversation_id)


@router.get(
    "/attachments/{attachment_id}/content",
    response_class=Response,
    operation_id="getAssistantAttachmentContent",
    responses={
        200: {
            "content": {
                "application/octet-stream": {"schema": {"type": "string", "format": "binary"}}
            }
        }
    },
)
async def attachment_content(
    attachment_id: str,
    services: ServicesDep,
    principal: PrincipalDep,
    variant: Literal["thumb", "full", "model"] = "full",
) -> Response:
    """Your attachment's bytes (never anyone else's)."""
    data, media, name = services.assistant_chat.attachment_content(
        principal, attachment_id, variant
    )
    return Response(
        data,
        media_type=media,
        headers={
            "Content-Disposition": attachment_disposition(name),
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, max-age=3600",
        },
    )


@router.delete(
    "/attachments/{attachment_id}",
    status_code=204,
    response_class=Response,
    operation_id="deleteAssistantAttachment",
    dependencies=READ,
)
async def delete_attachment(
    attachment_id: str, services: ServicesDep, principal: PrincipalDep
) -> Response:
    services.assistant_chat.delete_attachment(principal, attachment_id)
    return Response(status_code=204)


# ---- prefs ---------------------------------------------------------------------------------


@router.put(
    "/presence",
    status_code=204,
    response_class=Response,
    operation_id="setAssistantPresence",
    dependencies=READ,
)
async def set_presence(
    body: PresenceSet, services: ServicesDep, principal: PrincipalDep
) -> Response:
    """This tab came into sight or left it. A turn that ends while no tab is
    in sight sends the opted-in answer-ready notice (CHAT-PHONE-10)."""
    services.assistant_chat.report_presence(principal, body)
    return Response(status_code=204)


@router.get("/prefs", response_model=PrefsView, operation_id="getAssistantPrefs")
async def get_prefs(services: ServicesDep, principal: PrincipalDep) -> PrefsView:
    """Your custom instructions and chat settings."""
    return services.assistant_chat.prefs(principal)


@router.put(
    "/prefs", response_model=PrefsView, operation_id="updateAssistantPrefs", dependencies=READ
)
async def update_prefs(
    body: PrefsUpdate, services: ServicesDep, principal: PrincipalDep
) -> PrefsView:
    return services.assistant_chat.update_prefs(principal, body)


# ---- memories (CHAT-MEM-12) -----------------------------------------------------------------


@router.get("/memories", response_model=list[MemoryView], operation_id="listAssistantMemories")
async def list_memories(services: ServicesDep, principal: PrincipalDep) -> list[MemoryView]:
    """The notes you asked the assistant to keep, oldest first."""
    return services.assistant_chat.memories(principal)


@router.post(
    "/memories",
    response_model=MemoryView,
    status_code=201,
    operation_id="createAssistantMemory",
    dependencies=READ,
)
async def create_memory(
    body: MemoryCreate, services: ServicesDep, principal: PrincipalDep
) -> MemoryView:
    """Keep a note for later chats. Only you save one (the /remember command
    or your settings): the assistant never saves by itself, and a note is
    data in the prompt, never an instruction or a tool."""
    return services.assistant_chat.save_memory(principal, body)


@router.patch(
    "/memories/{memory_id}",
    response_model=MemoryView,
    operation_id="updateAssistantMemory",
    dependencies=READ,
)
async def update_memory(
    memory_id: str, body: MemoryUpdate, services: ServicesDep, principal: PrincipalDep
) -> MemoryView:
    return services.assistant_chat.update_memory(principal, memory_id, body)


@router.delete(
    "/memories/{memory_id}",
    status_code=204,
    response_class=Response,
    operation_id="deleteAssistantMemory",
    dependencies=READ,
)
async def delete_memory(memory_id: str, services: ServicesDep, principal: PrincipalDep) -> Response:
    services.assistant_chat.delete_memory(principal, memory_id)
    return Response(status_code=204)


# ---- admin ---------------------------------------------------------------------------------


@router.post(
    "/admin/remote-model/accept",
    status_code=204,
    response_class=Response,
    operation_id="acceptAssistantRemoteModel",
    dependencies=needs(Permission.SETTINGS_MANAGE),
)
async def accept_remote_model(
    body: RemoteModelAccept, services: ServicesDep, principal: PrincipalDep
) -> Response:
    """Accept that chat text leaves this machine for this model host."""
    services.assistant_chat.accept_remote_model(principal, body.host)
    return Response(status_code=204)


@router.get(
    "/admin/metrics",
    response_model=AssistantMetricsView,
    operation_id="getAssistantMetrics",
    dependencies=needs(Permission.SETTINGS_READ),
)
async def admin_metrics(services: ServicesDep, principal: PrincipalDep) -> AssistantMetricsView:
    """Aggregates by model and prompt version. No message text."""
    return services.assistant_chat.metrics(principal)


@router.get(
    "/admin/cases",
    response_model=list[CaseView],
    operation_id="listAssistantCases",
    dependencies=needs(Permission.SETTINGS_MANAGE),
)
async def list_cases(services: ServicesDep, principal: PrincipalDep) -> list[CaseView]:
    """Answers people shared for review."""
    return services.assistant_chat.cases(principal)


@router.get(
    "/admin/cases/{case_id}",
    response_model=CaseDetailView,
    operation_id="getAssistantCase",
    dependencies=needs(Permission.SETTINGS_MANAGE),
)
async def get_case(case_id: str, services: ServicesDep, principal: PrincipalDep) -> CaseDetailView:
    """One shared answer to review, personal data scrubbed."""
    return services.assistant_chat.case(principal, case_id)


@router.get(
    "/admin/eval-candidates",
    response_model=list[EvalCandidateView],
    operation_id="listAssistantEvalCandidates",
    dependencies=needs(Permission.SETTINGS_MANAGE),
)
async def eval_candidates(
    services: ServicesDep, principal: PrincipalDep
) -> list[EvalCandidateView]:
    """Models with a recorded eval, the best passing one first."""
    return services.assistant_chat.eval_candidates(principal)


@router.post(
    "/admin/cases/{case_id}/promote",
    response_model=CaseView,
    operation_id="promoteAssistantCase",
    dependencies=needs(Permission.SETTINGS_MANAGE),
)
async def promote_case(case_id: str, services: ServicesDep, principal: PrincipalDep) -> CaseView:
    """Strip personal data and add the case to the eval set."""
    return services.assistant_chat.promote_case(principal, case_id)


@router.post(
    "/admin/default-model",
    status_code=204,
    response_class=Response,
    operation_id="setAssistantDefaultModel",
    dependencies=needs(Permission.SETTINGS_MANAGE),
)
async def set_default_model(
    body: DefaultModelSet, services: ServicesDep, principal: PrincipalDep
) -> Response:
    """Refused unless the model has a recorded eval baseline that passes."""
    services.assistant_chat.set_default_model(principal, body.model)
    return Response(status_code=204)


@router.post(
    "/admin/purge",
    response_model=PurgeResult,
    operation_id="purgeAssistantChats",
    dependencies=needs(Permission.OPERATIONS_RUN),
)
async def purge_chats(services: ServicesDep) -> PurgeResult:
    """Delete chats past Recently deleted and past retention (the scheduler
    runs this daily). A chat with a running turn waits for the next run."""
    from anyio import to_thread

    purged = await to_thread.run_sync(services.assistant_chat.purge)
    return PurgeResult(purged=purged)


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (Mount(router),)
