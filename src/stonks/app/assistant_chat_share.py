"""Read-only share links for one chat (CHAT-LIST-9). A mixin of
:class:`~stonks.app.assistant_chat.AssistantChatService`.

The owner makes a link. It opens only for people signed in to this Stonks,
any role from viewer up, and shows the chat's active path as it was when the
link was made: later messages never leak into it. Account numbers and IBANs
are masked with the export's ``mask_accounts`` (CHAT-PRIV-12). Tool names
always show, tool arguments and results only when the owner included them.

One link per chat: a new link replaces the old one, Stop sharing removes it,
and a chat in Recently deleted, or whose owner is disabled, opens no link.
Purging the chat deletes the row, and a restored backup closes every link
(:mod:`stonks.ops.after_restore`). A temporary chat gets no link, because it
is not kept (CHAT-PRIV-9). The row holds only the token's SHA-256, and the
answer that shows the token is never kept for a repeated ``Idempotency-Key``
(:mod:`stonks.app.idempotency`). Making and stopping a link each write an
``audit_log`` row, without the token."""

from __future__ import annotations

import hashlib
import json
import secrets
from datetime import datetime
from typing import TYPE_CHECKING, Any

from stonks.accounts.audit import AuditLog
from stonks.app.assistant_chat_admin import _masked, mask_accounts
from stonks.app.assistant_views import (
    ChatError,
    ChatShareCreate,
    ChatShareCreated,
    ChatShareView,
    SharedChatView,
)
from stonks.assistant.chat_store import MessageRow, now_iso
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal

#: The console path a link opens.
SHARE_PATH = "/assistant/shared/"


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _gone() -> ChatError:
    return ChatError(
        "This link no longer works. Ask the person who shared it for a new one.",
        code="not_found",
        status=404,
    )


def freeze(title: str, path: list[MessageRow], *, show_tool_data: bool) -> dict[str, Any]:
    """The shared copy of a chat's active path: masked, with tool data only
    when asked. Reasoning, attachments and chips never go in."""
    messages: list[dict[str, Any]] = []
    for m in path:
        if m.role == "tool":
            if show_tool_data:
                messages.append(
                    {
                        "role": "tool",
                        "content": mask_accounts(m.content),
                        "createdAt": m.created_at,
                        "toolName": m.tool_name,
                    }
                )
            continue
        if m.role not in ("user", "assistant"):
            continue
        if not m.content.strip() and not m.tool_calls:
            continue
        messages.append(
            {
                "role": m.role,
                "content": mask_accounts(m.content),
                "createdAt": m.created_at,
                "toolCalls": [
                    {
                        "name": c.name,
                        "arguments": _masked(c.arguments) if show_tool_data else None,
                    }
                    for c in m.tool_calls
                ],
            }
        )
    return {"title": mask_accounts(title), "messages": messages}


class ChatShareMixin:
    if TYPE_CHECKING:
        # The host is AssistantChatService: its attributes, typed loosely here.
        def __getattr__(self, name: str) -> Any: ...

    def share(
        self, principal: Principal, conversation_id: str, body: ChatShareCreate
    ) -> ChatShareCreated:
        """A new read-only link to one of your chats. Any earlier link of the
        chat stops working. The token is in this answer only."""
        conv = self._owned(principal, conversation_id)
        if conv.temporary:
            raise ChatError(
                "A temporary chat is not kept, so it cannot be shared.",
                code="temporary",
                status=409,
            )
        frozen = freeze(
            conv.title,
            self.store.path(conv.id, conv.active_leaf_id),
            show_tool_data=body.show_tool_data,
        )
        if not any(m["role"] in ("user", "assistant") for m in frozen["messages"]):
            raise ChatError(
                "There is nothing to share yet. Send a message first.",
                code="empty_chat",
                status=409,
            )
        token = secrets.token_urlsafe(24)
        created = now_iso()
        with self._ctx.state() as state, state.transaction():
            state.execute("DELETE FROM assistant_chat_shares WHERE conversation_id = ?", [conv.id])
            state.execute(
                "INSERT INTO assistant_chat_shares (id, conversation_id, owner_id, token_hash,"
                " show_tool_data, frozen_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                [
                    f"share_{secrets.token_hex(8)}",
                    conv.id,
                    conv.owner_id,
                    _hash(token),
                    int(body.show_tool_data),
                    json.dumps(frozen),
                    created,
                ],
            )
            AuditLog(state).record(
                principal.actor,
                "assistant.share",
                "assistant_conversation",
                conv.id,
                details={"tool_data": body.show_tool_data},
            )
        return ChatShareCreated(
            token=token,
            path=SHARE_PATH + token,
            created_at=datetime.fromisoformat(created),
            show_tool_data=body.show_tool_data,
            messages=len(frozen["messages"]),
        )

    def share_state(self, principal: Principal, conversation_id: str) -> ChatShareView | None:
        """Whether one of your chats has a working link, never its token."""
        conv = self._owned(principal, conversation_id)
        with self._ctx.state() as state:
            rows = state.sql(
                "SELECT show_tool_data, frozen_json, created_at FROM assistant_chat_shares"
                " WHERE conversation_id = ?",
                [conv.id],
            )
        if not rows:
            return None
        r = rows[0]
        return ChatShareView(
            created_at=datetime.fromisoformat(r["created_at"]),
            show_tool_data=bool(r["show_tool_data"]),
            messages=len(json.loads(r["frozen_json"]).get("messages") or []),
        )

    def unshare(self, principal: Principal, conversation_id: str) -> None:
        """Stop sharing: the link stops working at once. Idempotent."""
        conv = self._owned(principal, conversation_id, live=False)
        with self._ctx.state() as state, state.transaction():
            gone = state.execute(
                "DELETE FROM assistant_chat_shares WHERE conversation_id = ?", [conv.id]
            )
            if gone.rowcount:
                AuditLog(state).record(
                    principal.actor, "assistant.unshare", "assistant_conversation", conv.id
                )

    def shared(self, principal: Principal, token: str) -> SharedChatView:
        """A chat someone shared, read only. Anyone signed in may open it;
        a wrong, replaced or stopped link, a deleted chat and a disabled
        owner all answer the same 404."""
        require(principal, Permission.READ)
        with self._ctx.state() as state:
            rows = state.sql(
                "SELECT s.owner_id, s.show_tool_data, s.frozen_json, s.created_at"
                " FROM assistant_chat_shares s"
                " JOIN assistant_conversations c ON c.id = s.conversation_id"
                " WHERE s.token_hash = ? AND c.deleted_at IS NULL",
                [_hash(token)],
            )
        if not rows or not self.store.user_active(rows[0]["owner_id"]):
            raise _gone()
        r = rows[0]
        frozen = json.loads(r["frozen_json"])
        return SharedChatView.model_validate(
            {
                "title": frozen.get("title") or "",
                "sharedAt": r["created_at"],
                "showToolData": bool(r["show_tool_data"]),
                "messages": frozen.get("messages") or [],
            }
        )
