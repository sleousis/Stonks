"""A call's answer: the row the model reads, its events, its audit line."""

from __future__ import annotations

import json
from typing import Any

from stonks.assistant import catalog, instruments, widgets
from stonks.assistant.chat_store import CARDS_KEY
from stonks.assistant.context import shorten_result
from stonks.assistant.injection import looks_like_injection
from stonks.assistant.model import ToolCall
from stonks.assistant.privacy import arguments_hash
from stonks.assistant.tools import ToolOutcome
from stonks.assistant.turn.arguments import subjects
from stonks.assistant.turn.branch import Branch
from stonks.assistant.turn.context import TurnContext
from stonks.assistant.turn.rules import Rules
from stonks.assistant.turn.types import Suggest
from stonks.assistant.turn.words import (
    LOOK_UP_REASON,
    NOT_CHECKED_HINT,
    NOT_CHECKED_WORDS,
    NOT_RUN,
    STORE_BUSY,
    STORE_BUSY_REASON,
)


def _partial_hint(widget: dict[str, Any] | None) -> str | None:
    """Tell the model the person sees only part of a long list (CHAT-GENUI-5)."""
    if widget is None:
        return None
    shown, total = widget.get("shownRows"), widget.get("totalRows")
    if not isinstance(shown, int) or not isinstance(total, int) or total <= shown:
        return None
    return (
        f"The person sees this list as a table showing {shown} of {total} rows, so the list"
        " on screen is partial. Say so when you refer to it, and do not say they can see every row."
    )


class Results:
    """Stores and shows what became of a call."""

    def __init__(
        self, ctx: TurnContext, *, rules: Rules, branch: Branch, suggest: Suggest | None
    ) -> None:
        self.ctx = ctx
        self._rules = rules
        self._branch = branch
        self._suggest = suggest

    def answer(
        self,
        call: ToolCall,
        payload: dict[str, Any],
        *,
        status: str,
        reason: str | None = None,
        badge: str = "reads",
        duration_ms: int = 0,
        writes: bool = False,
        change: dict[str, Any] | None = None,
        result_summary: str | None = None,
    ) -> None:
        """The tool row the model sees, its events, the audit row."""
        s = self.ctx.state
        short = shorten_result(call.name, payload, self.ctx.cfg.max_tool_result_chars)
        mid = self.ctx.store.add_message(
            self.ctx.input.conversation_id,
            "tool",
            short.text,
            parent_id=s.leaf_id,
            turn_id=self.ctx.input.turn_id,
            tool_call_id=call.id,
            tool_name=call.name,
        )
        s.leaf_id = mid
        s.open_calls.pop(call.id, None)
        self.ctx.calls.status[call.id] = status
        if short.trimmed:
            self.ctx.store.save_tool_result(
                call.id, self.ctx.input.conversation_id, payload, short.shown_chars
            )
        self.ctx.emit(
            "tool_result", {"messageId": mid, "toolCallId": call.id, "content": short.text}
        )
        meta: dict[str, Any] = {
            "toolCallId": call.id,
            "tool": call.name,
            "label": catalog.label(call.name),
            "badge": badge,
            "status": status,
            "durationMs": duration_ms,
        }
        if reason:
            # The console says "Not run: {reason}" itself (C-TOOL-6); the model
            # still reads the whole sentence in the tool row above.
            meta["reason"] = reason.removeprefix(NOT_RUN) if status == "not_run" else reason
        args_text = catalog.args_summary(call.name, call.arguments)
        if args_text:
            meta["argsSummary"] = args_text
        if result_summary:
            meta["resultSummary"] = result_summary
        if short.trimmed:
            meta["trimmed"] = {"shownChars": short.shown_chars, "totalChars": short.total_chars}
        if catalog.is_external(call.name):
            meta["external"] = True
        if change:
            meta["change"] = change
        self.ctx.emit("tool_meta", meta)
        holder = self._holder(call)
        if holder is not None:
            # kept on the message, so a reload shows the same tool rows
            stored = {k: v for k, v in meta.items() if k != "toolCallId"}
            self.ctx.store.update_message(
                holder, meta={"tools": [{"toolCallId": call.id, **stored}]}
            )
        self.ctx.store.audit(
            user_id=self.ctx.input.owner_id,
            conversation_id=self.ctx.input.conversation_id,
            turn_id=self.ctx.input.turn_id,
            tool_call_id=call.id,
            tool=call.name,
            arguments_sha256=arguments_hash(call.arguments),
            status=status,
            duration_ms=duration_ms,
            write=writes,
            across_users=self._rules.across_users(call),
            change_summary=(change or {}).get("summary"),
            injection_flag=looks_like_injection(short.text),
        )
        s.trace.append(
            {
                "tool": call.name,
                "argumentsSha256": arguments_hash(call.arguments),
                "status": status,
                "durationMs": duration_ms,
            }
        )

    def outcome(
        self,
        call: ToolCall,
        outcome: ToolOutcome,
        *,
        badge: str,
        duration_ms: int,
        writes: bool = False,
    ) -> None:
        summary: str | None = None
        widget: dict[str, Any] | None = None
        if outcome.ok:
            payload: dict[str, Any] = {"ok": True}
            picks = sorted(set(self.ctx.state.listings) & subjects(call.arguments))
            if picks:
                # kept in the row, before the result so a shortened one still
                # has it: a later turn never asks again (CHAT-TOOL-21)
                payload["chosenListings"] = picks
            payload["result"] = outcome.content
            widget = self._shape(call, outcome.content)
            hints = [catalog.result_hint(call.name, outcome.content), _partial_hint(widget)]
            hint = " ".join(h for h in hints if h)
            if hint:
                payload["hint"] = hint
            status = "done"
            reason = None
            summary = catalog.result_summary(call.name, outcome.content)
            self._checked_after_all(call)
        else:
            payload = {"ok": False, "error": outcome.error, "hint": NOT_CHECKED_HINT}
            status = "timed_out" if outcome.content == "timed_out" else "failed"
            reason = STORE_BUSY_REASON if outcome.error == STORE_BUSY else outcome.error
            self.not_checked(call, status)
        if outcome.ok:
            created = catalog.created_object(call.name, outcome.content)
            if created is not None:
                self.ctx.store.record_created(
                    user_id=self.ctx.input.owner_id,
                    conversation_id=self.ctx.input.conversation_id,
                    tool_call_id=call.id,
                    kind=created[0],
                    object_id=created[1],
                )
        change = None
        if writes and outcome.ok:
            change = catalog.change_summary(call.name, call.arguments, outcome.content)
            if change:
                self.ctx.state.changes.append({**change, "toolCallId": call.id})
            if call.name == "draft_order" and isinstance(outcome.content, dict):
                draft_id = outcome.content.get("id")
                if draft_id:
                    self.ctx.state.draft_ids.append(str(draft_id))
        if outcome.ok:
            self.ctx.state.tool_payloads.append(
                {"toolCallId": call.id, "tool": call.name, "result": outcome.content}
            )
            if catalog.is_external(call.name, outcome.content):
                self.ctx.state.external_seen = True
        self.answer(
            call,
            payload,
            status=status,
            reason=reason,
            badge=badge,
            duration_ms=duration_ms,
            writes=writes,
            change=change,
            result_summary=summary,
        )
        if widget is not None:
            self._widget(call, widget)
        if call.name == "draft_order" and outcome.ok and isinstance(outcome.content, dict):
            self._suggested(call, str(outcome.content.get("id") or ""))

    def not_checked(self, call: ToolCall, status: str) -> None:
        """Name the call in the line that opens the answer."""
        entry = {"what": catalog.label(call.name), "reason": NOT_CHECKED_WORDS.get(status, status)}
        self.ctx.state.not_checked.append({**entry, "about": sorted(subjects(call.arguments))})

    def _checked_after_all(self, call: ToolCall) -> None:
        """A later call of the same tool about the same things worked: its
        line goes. One about another ticker or portfolio leaves it."""
        what, about = catalog.label(call.name), subjects(call.arguments)
        self.ctx.state.not_checked[:] = [
            n
            for n in self.ctx.state.not_checked
            if n.get("what") != what or not set(n.get("about") or ()) <= about
        ]

    def _suggested(self, call: ToolCall, draft_id: str) -> None:
        """The draft as a card: linked to this chat, built from the stored row."""
        if not draft_id or self._suggest is None:
            return
        holder = self._holder(call)
        card = self._suggest(draft_id, call.id, holder, self._sources(call))
        if card is None:
            return
        self.ctx.emit("suggested_order", card)
        if holder is not None:
            self.ctx.store.update_message(holder, meta={CARDS_KEY: [card]})

    def _sources(self, call: ToolCall, *, most: int = 4) -> list[str]:
        """The earlier steps of this turn whose results name the drafted
        ticker (a quote, a chart, a holding), then the draft itself: the
        card links each one (CHAT-GENUI-9)."""
        ticker = str(call.arguments.get("ticker") or "").strip().upper()
        # the ticker as a whole JSON value, so "A" never matches every result
        needle = json.dumps(ticker)
        found: list[str] = []
        if ticker:
            for p in self.ctx.state.tool_payloads:
                cid = str(p.get("toolCallId") or "")
                if not cid or cid == call.id or cid in found:
                    continue
                try:
                    text = json.dumps(p.get("result"), default=str).upper()
                except (TypeError, ValueError):
                    continue
                if needle in text:
                    found.append(cid)
        return [*found[-most:], call.id]

    def _shape(self, call: ToolCall, content: Any) -> dict[str, Any] | None:
        """A widget for the result, when a shaper knows it (D15)."""
        return widgets.shape(
            call.name, call.arguments, content, tool_call_id=call.id, rows=self.ctx.cfg.widget_rows
        )

    def _widget(self, call: ToolCall, widget: dict[str, Any]) -> None:
        self.ctx.emit("widget", widget)
        holder = self._holder(call)
        if holder is not None:
            self.ctx.store.update_message(holder, meta={"widgets": [widget]})

    def _holder(self, call: ToolCall) -> int | None:
        """The assistant message that made the call."""
        return self._branch.message_of(call.id)

    def refuse(
        self,
        call: ToolCall,
        msg: str,
        *,
        reason: str | None = None,
        badge: str = "reads",
        writes: bool = False,
    ) -> None:
        """Answer a call that did not run. The reason is the sentence itself
        unless a code is given."""
        self.answer(
            call,
            {"ok": False, "error": msg},
            status="not_run",
            reason=reason or (LOOK_UP_REASON if instruments.is_refusal(msg) else msg),
            badge=badge,
            writes=writes,
        )
