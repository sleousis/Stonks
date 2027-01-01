"""What the chat's active branch says: the tool data of the turn, the person's
own words, the listings found so far."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from typing import Any

from stonks.assistant import catalog, conduct, instruments, listings
from stonks.assistant.chat_grounding import ToolData, asked_date
from stonks.assistant.chat_store import MessageRow
from stonks.assistant.turn.context import TurnContext, log


class Branch:
    """Reads the stored branch. It never writes."""

    def __init__(self, ctx: TurnContext) -> None:
        self.ctx = ctx

    def turn_data(self) -> tuple[list[ToolData], list[str]]:
        """The tool rows the model saw in this turn (and the first half of a
        paused one), with their arguments, and the person's messages."""
        ids = {self.ctx.input.turn_id}
        current: str | None = self.ctx.input.turn_id
        for _ in range(8):
            row = self.ctx.store.turn(current) if current else None
            current = row.parent_turn_id if row is not None else None
            if not current or current in ids:
                break
            ids.add(current)
        return self._data([m for m in self._path() if m.turn_id in ids])

    def all_data(self) -> list[ToolData]:
        """The tool rows of the whole branch, for a question about figures
        an earlier turn read."""
        return self._data(self._path())[0]

    def _path(self) -> list[MessageRow]:
        return self.ctx.store.path(self.ctx.input.conversation_id, self.ctx.state.leaf_id)

    def _data(self, path: list[MessageRow]) -> tuple[list[ToolData], list[str]]:
        arguments = {c.id: c.arguments for m in path for c in m.tool_calls}
        tools: list[ToolData] = []
        for m in path:
            if m.role != "tool" or not m.tool_call_id:
                continue
            try:
                content: Any = json.loads(m.content)
            except ValueError:
                content = m.content
            if isinstance(content, dict) and content.get("ok") is False:  # pyright: ignore[reportUnknownMemberType]
                continue
            tools.append(
                ToolData(
                    m.tool_call_id,
                    m.tool_name or "",
                    dict(arguments.get(m.tool_call_id) or {}),
                    content,
                )
            )
        users = [m.content for m in path if m.role == "user"]
        return tools, users

    def own_words(self) -> list[str]:
        try:
            path = self.ctx.store.path(self.ctx.input.conversation_id, self.ctx.state.leaf_id)
        except Exception as exc:  # unreadable: no request (fails closed)
            log.warning("assistant.own_words_failed", error=type(exc).__name__)
            return []
        users = [m for m in path if m.role == "user"]
        mine = [m.content for m in users if m.turn_id == self.ctx.input.turn_id]
        if not mine and users:
            mine = [users[-1].content]
        if len(users) >= 2 and mine and all(conduct.is_short_yes(t) for t in mine):
            mine.append(users[-len(mine) - 1].content)
        return mine

    def asked_for_trade(self) -> bool:
        """Whether the person's own words in this turn ask for a trade
        (CHAT-SAFE-27): the user messages of the turn (with those sent while
        it ran), else the newest one on the branch. A short "yes" to the
        assistant's question counts the message before it. Text from tools,
        attachments, skills or the model never counts. Read each time, so a
        message sent while the turn runs counts at once."""
        return any(conduct.asked_for_trade(t) for t in self.own_words())

    def asked_date(self) -> date | None:
        """The past day the person's message asks about (CHAT-GRND-9)."""
        mid = self.ctx.input.user_message_id
        row = self.ctx.store.message(mid) if mid is not None else None
        if row is None or row.role != "user":
            return None
        today = datetime.fromtimestamp(self.ctx.wall_ms() / 1000, UTC).date()
        return asked_date(row.content, today)

    def recent_run_id(self) -> str | None:
        """The run id of the latest result in this turn, so a registry
        refusal links the run the person just saw (CHAT-GENUI-14)."""
        for p in reversed(self.ctx.state.tool_payloads):
            result = p.get("result")
            if isinstance(result, dict):
                inner: Any = result.get("job")  # pyright: ignore[reportUnknownMemberType]
                for source in (result, inner):  # pyright: ignore[reportUnknownVariableType]
                    if isinstance(source, dict) and source.get("run_id"):  # pyright: ignore[reportUnknownMemberType]
                        return str(source["run_id"])  # pyright: ignore[reportUnknownArgumentType]
        return None

    def resolved(self, arguments: dict[str, Any]) -> bool:
        """Whether draft_order's ticker came from a resolver result or an @
        ticker chip on this chat's branch (CHAT-SAFE-4, CHAT-CONV-12)."""
        ticker = str(arguments.get("ticker", "")).strip().upper()
        if not ticker:
            return False
        for p in self.ctx.state.tool_payloads:  # this turn's results, whole
            if p.get("tool") in catalog.RESOLVERS and ticker in catalog.instrument_ids(
                p.get("result")
            ):
                return True
        for message in self.ctx.store.path(self.ctx.input.conversation_id, self.ctx.state.leaf_id):
            if message.role == "user":
                for ref in message.context_refs:
                    if (
                        ref.get("kind") == "ticker"
                        and not ref.get("gone")
                        and str(ref.get("id", "")).upper() == ticker
                    ):
                        return True
                continue
            if message.role != "tool" or message.tool_name not in catalog.RESOLVERS:
                continue
            try:
                payload = json.loads(message.content)
            except ValueError:
                continue
            if not isinstance(payload, dict) or not payload.get("ok"):
                continue
            if ticker in catalog.instrument_ids(payload.get("result")):  # pyright: ignore[reportUnknownMemberType, reportUnknownArgumentType]
                return True
        return False

    def unknown_instruments(self, tool: str, arguments: dict[str, Any]) -> list[str]:
        """The instruments a call names that nobody gave (CHAT-SAFE-35): not
        the person's messages, chips and picks, and no Stonks result on this
        chat's branch."""
        wanted = instruments.named(tool, arguments)
        if not wanted:
            return []
        path = self.ctx.store.path(self.ctx.input.conversation_id, self.ctx.state.leaf_id)
        own = [m for m in path if m.role == "user" or m.tool_name == "ask_user"]
        chips = {
            str(ref.get("id", "")).upper()
            for m in own
            for ref in m.context_refs
            if ref.get("kind") == "ticker" and not ref.get("gone")
        }
        given = instruments.said(m.content for m in own) | chips | set(self.ctx.state.listings)
        asked = {c.id: c.arguments for m in path for c in m.tool_calls}
        results = (
            (m.tool_name or "", asked.get(m.tool_call_id or "", {}), self._tool_payload(m))
            for m in reversed(path)
            if m.role == "tool"
        )
        return instruments.unknown(wanted, given, results)

    def _tool_payload(self, m: MessageRow) -> dict[str, Any]:
        """A tool row's whole result, also when the model saw a short one."""
        full = self.ctx.store.tool_result(m.tool_call_id) if m.tool_call_id else None
        payload: Any = full[1] if full is not None else None
        if payload is None:
            try:
                payload = json.loads(m.content)
            except ValueError:
                return {}
        return payload if isinstance(payload, dict) else {}  # pyright: ignore[reportUnknownVariableType]

    def listings(self) -> tuple[list[dict[str, Any]], set[str]]:
        """``(shown, chosen)`` on this chat's branch: the listings resolver
        tools returned, and those the person named in a message, attached as
        an @ chip or picked from a question."""
        shown: list[dict[str, Any]] = []
        texts: list[str] = []
        chosen = set(self.ctx.state.listings)
        for m in self.ctx.store.path(self.ctx.input.conversation_id, self.ctx.state.leaf_id):
            if m.role == "user":
                texts.append(m.content)
                chosen.update(
                    str(ref.get("id", "")).upper()
                    for ref in m.context_refs
                    if ref.get("kind") == "ticker" and not ref.get("gone")
                )
            elif m.role != "tool":
                continue
            elif m.tool_name == "ask_user":
                texts.append(m.content)
            elif m.tool_name in catalog.RESOLVERS:
                payload = self._tool_payload(m)
                if payload.get("ok"):
                    shown.extend(listings.listings_in(payload.get("result")))
            elif "chosenListings" in m.content:
                # only the picks: the rest of the result names other listings
                picks = self._tool_payload(m).get("chosenListings")
                if isinstance(picks, list):
                    chosen.update(str(x).upper() for x in picks)  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]
        return shown, listings.chosen_in(texts) | chosen

    def message_of(self, tool_call_id: str) -> int | None:
        """The assistant message that made the call, in this run or before."""
        return self.ctx.calls.parent.get(tool_call_id) or self.caller_of(tool_call_id)

    def caller_of(self, tool_call_id: str) -> int | None:
        for m in reversed(
            self.ctx.store.path(self.ctx.input.conversation_id, self.ctx.state.leaf_id)
        ):
            if any(c.id == tool_call_id for c in m.tool_calls):
                return m.id
        return None
