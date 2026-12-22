"""Save to journal (CHAT-MSG-10). A mixin of
:class:`~stonks.app.assistant_chat.AssistantChatService`: an answer becomes
a journal note on a ticker or one of your playbooks, with the sources its
figures were checked against and the as-of time of that data. The note is
written by :class:`~stonks.app.journal.JournalService`, which owns the
journal's rules (who may write, whose playbook)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from stonks.app.assistant_views import ChatError, JournalSave, JournalSavedView
from stonks.app.journal import JournalService
from stonks.assistant.journal_note import answer_note
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal


class ChatJournalMixin:
    if TYPE_CHECKING:
        # The host is AssistantChatService: its attributes, typed loosely here.
        def __getattr__(self, name: str) -> Any: ...

    def save_to_journal(
        self, principal: Principal, message_id: int, body: JournalSave
    ) -> JournalSavedView:
        """The whole answer this message belongs to, as one journal note."""
        message = self.store.message(message_id)
        if message is None or message.role != "assistant":
            raise ChatError("No such answer.", code="not_found", status=404)
        self._owned(principal, message.conversation_id, live=False)
        require(principal, Permission.PORTFOLIO_MANAGE)
        if (body.ticker is None) == (body.playbook_id is None):
            raise ChatError("Pick one ticker or one playbook.", code="invalid", status=422)
        rows = (
            [
                m
                for m in self.store.all_messages(message.conversation_id)
                if m.turn_id == message.turn_id and m.role in ("assistant", "tool")
            ]
            if message.turn_id
            else [message]
        )
        note = answer_note(rows)
        if note is None:
            raise ChatError("This answer has no text to save.", code="empty", status=422)
        saved = JournalService(self._ctx).add_note(
            principal,
            ticker=body.ticker,
            playbook_id=body.playbook_id,
            body=note.body,
            sources=note.sources,
            as_of=note.as_of,
            conversation_id=message.conversation_id,
            message_id=message.id,
        )
        return JournalSavedView(
            note_id=saved.id,
            subject_kind=saved.subject_kind,
            subject=saved.subject,
            subject_name=saved.subject_name,
        )
