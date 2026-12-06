"""AssistantChatService: the agentic chat (design: docs/design/assistant-chat.md).

Phase 0 stub: every route exists with its final contract; the handlers are
filled in by the following phases.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from typing import Any

from stonks.app.assistant_views import (
    AssistantMetricsView,
    AssistantStatusView,
    AttachmentView,
    BranchImpactView,
    CaseView,
    ConversationCreate,
    ConversationDetailView,
    ConversationUpdate,
    ConversationView,
    FeedbackSet,
    MessageSend,
    MessageView,
    PrefsUpdate,
    PrefsView,
    QueueItemUpdate,
    QueueItemView,
    QueueSnapshotView,
    RegenerateRequest,
    ResumeRequest,
    SearchPage,
    SendResult,
    SkillVersionView,
    SkillView,
    SkillWrite,
    StarterView,
    ToolCatalogView,
    ToolResultView,
    TurnAccepted,
    TurnTraceView,
    not_implemented,
)
from stonks.app.context import AppContext
from stonks.app.pagination import Page
from stonks.auth.principal import Principal


class AssistantChatService:
    def __init__(self, context: AppContext, legacy: Any = None) -> None:
        self._ctx = context
        self._legacy = legacy

    async def status(self, principal: Principal) -> AssistantStatusView:
        raise not_implemented("status")

    async def warm(self, principal: Principal) -> None:
        raise not_implemented("warm")

    def starters(self, principal: Principal) -> list[StarterView]:
        raise not_implemented("starters")

    def tools(self, principal: Principal, conversation_id: str | None) -> ToolCatalogView:
        raise not_implemented("tools")

    def list(
        self,
        principal: Principal,
        *,
        q: str | None,
        archived: bool,
        deleted: bool,
        limit: int,
        offset: int,
    ) -> Page[ConversationView]:
        raise not_implemented("list")

    def create(self, principal: Principal, body: ConversationCreate) -> ConversationView:
        raise not_implemented("create")

    def detail(
        self,
        principal: Principal,
        conversation_id: str,
        *,
        before_id: int | None,
        limit: int,
        focus_message_id: int | None,
    ) -> ConversationDetailView:
        raise not_implemented("detail")

    def update(
        self, principal: Principal, conversation_id: str, body: ConversationUpdate
    ) -> ConversationView:
        raise not_implemented("update")

    def delete(self, principal: Principal, conversation_id: str, *, discard_orders: bool) -> None:
        raise not_implemented("delete")

    def restore(self, principal: Principal, conversation_id: str) -> ConversationView:
        raise not_implemented("restore")

    def mark_seen(self, principal: Principal, conversation_id: str, seq: int) -> None:
        raise not_implemented("seen")

    def search(self, principal: Principal, q: str, *, cursor: str | None) -> SearchPage:
        raise not_implemented("search")

    async def open_events(
        self,
        principal: Principal,
        conversation_id: str,
        *,
        after_seq: int | None,
        visible: bool,
        disconnected: Callable[[], Awaitable[bool]],
    ) -> AsyncIterator[str]:
        raise not_implemented("events")

    def send(self, principal: Principal, conversation_id: str, body: MessageSend) -> SendResult:
        raise not_implemented("send")

    def branch_impact(
        self, principal: Principal, conversation_id: str, from_message_id: int
    ) -> BranchImpactView:
        raise not_implemented("branch impact")

    def set_active_version(
        self, principal: Principal, conversation_id: str, message_id: int
    ) -> ConversationDetailView:
        raise not_implemented("versions")

    def regenerate(
        self, principal: Principal, message_id: int, body: RegenerateRequest
    ) -> TurnAccepted:
        raise not_implemented("regenerate")

    def branch_to_new(self, principal: Principal, message_id: int) -> ConversationView:
        raise not_implemented("branch")

    def feedback(self, principal: Principal, message_id: int, body: FeedbackSet) -> MessageView:
        raise not_implemented("feedback")

    def tool_result(self, principal: Principal, tool_call_id: str) -> ToolResultView:
        raise not_implemented("tool results")

    async def stop(self, principal: Principal, turn_id: str) -> None:
        raise not_implemented("stop")

    def follow_up(
        self, principal: Principal, turn_id: str, kind: str, client_message_id: str | None
    ) -> TurnAccepted:
        raise not_implemented(kind)

    def resume(self, principal: Principal, turn_id: str, body: ResumeRequest) -> TurnAccepted:
        raise not_implemented("resume")

    def trace(self, principal: Principal, turn_id: str) -> TurnTraceView:
        raise not_implemented("trace")

    def queue(self, principal: Principal, conversation_id: str) -> QueueSnapshotView:
        raise not_implemented("queue")

    def update_queue_item(
        self, principal: Principal, conversation_id: str, item_id: str, body: QueueItemUpdate
    ) -> QueueItemView:
        raise not_implemented("queue")

    def remove_queue_item(self, principal: Principal, conversation_id: str, item_id: str) -> None:
        raise not_implemented("queue")

    def return_queue(self, principal: Principal, conversation_id: str) -> list[QueueItemView]:
        raise not_implemented("queue")

    def release_queue(self, principal: Principal, conversation_id: str) -> None:
        raise not_implemented("queue")

    def summarize(self, principal: Principal, conversation_id: str) -> None:
        raise not_implemented("summaries")

    def export(
        self, principal: Principal, conversation_id: str, fmt: str
    ) -> tuple[bytes, str, str]:
        raise not_implemented("export")

    def export_all(self, principal: Principal) -> Iterator[bytes]:
        raise not_implemented("export")

    def skills(self, principal: Principal) -> list[SkillView]:
        raise not_implemented("skills")

    def create_skill(self, principal: Principal, body: SkillWrite) -> SkillView:
        raise not_implemented("skills")

    def import_skill(self, principal: Principal, text: str) -> SkillView:
        raise not_implemented("skills")

    def skill(self, principal: Principal, skill_id: str) -> SkillView:
        raise not_implemented("skills")

    def update_skill(self, principal: Principal, skill_id: str, body: SkillWrite) -> SkillView:
        raise not_implemented("skills")

    def delete_skill(self, principal: Principal, skill_id: str) -> None:
        raise not_implemented("skills")

    def skill_versions(self, principal: Principal, skill_id: str) -> list[SkillVersionView]:
        raise not_implemented("skills")

    def export_skill(self, principal: Principal, skill_id: str) -> tuple[str, str]:
        raise not_implemented("skills")

    async def upload(
        self, principal: Principal, file: Any, conversation_id: str | None
    ) -> AttachmentView:
        raise not_implemented("attachments")

    async def upload_video(
        self, principal: Principal, frames: list[Any], meta: str, conversation_id: str | None
    ) -> AttachmentView:
        raise not_implemented("attachments")

    def attachment_content(
        self, principal: Principal, attachment_id: str, variant: str
    ) -> tuple[bytes, str, str]:
        raise not_implemented("attachments")

    def delete_attachment(self, principal: Principal, attachment_id: str) -> None:
        raise not_implemented("attachments")

    def prefs(self, principal: Principal) -> PrefsView:
        raise not_implemented("prefs")

    def update_prefs(self, principal: Principal, body: PrefsUpdate) -> PrefsView:
        raise not_implemented("prefs")

    def accept_remote_model(self, principal: Principal, host: str) -> None:
        raise not_implemented("remote model")

    def metrics(self, principal: Principal) -> AssistantMetricsView:
        raise not_implemented("metrics")

    def cases(self, principal: Principal) -> list[CaseView]:
        raise not_implemented("cases")

    def promote_case(self, principal: Principal, case_id: str) -> CaseView:
        raise not_implemented("cases")

    def set_default_model(self, principal: Principal, model: str) -> None:
        raise not_implemented("default model")
