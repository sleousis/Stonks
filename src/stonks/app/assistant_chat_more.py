"""Skills, prefs, attachments and titles of the agentic chat (design 6.4, 6.5,
6.8). A mixin of :class:`~stonks.app.assistant_chat.AssistantChatService`,
kept apart so each file reads in one sitting."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from stonks.accounts.timezones import user_zone_name
from stonks.app.assistant_views import (
    AttachmentView,
    ChatError,
    MemoryCreate,
    MemoryUpdate,
    MemoryView,
    MentionPage,
    MentionView,
    PrefsUpdate,
    PrefsView,
    SkillDryRun,
    SkillDryRunView,
    SkillRefView,
    SkillToolOutView,
    SkillVersionView,
    SkillView,
    SkillWrite,
    ToolRefView,
)
from stonks.assistant import skills as skills_mod
from stonks.assistant import turn_context as turn_context_mod
from stonks.assistant import turn_facts
from stonks.assistant.attachments import Attachment, AttachmentError, AttachmentStore
from stonks.assistant.events import ChatEvent
from stonks.assistant.follow_ups import build_follow_ups
from stonks.assistant.markup import plain_label
from stonks.assistant.skills import Skill, SkillError, SkillStore
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal
from stonks.core.text import fold_search
from stonks.logging import get_logger

_log = get_logger("stonks.app.assistant_chat")

#: A person keeps at most this many memories.
MAX_MEMORIES = 50


def _memory_view(row: Any) -> MemoryView:
    return MemoryView(
        id=row.id,
        text=row.text,
        source_conversation_id=row.source_conversation_id,
        created_at=datetime.fromisoformat(row.created_at),
        updated_at=datetime.fromisoformat(row.updated_at),
    )


TITLE_PROMPT = (
    "Give this chat a title of at most six plain words, no quotes, no punctuation at the end. "
    "Answer with the title only."
)


def _dt(iso: str | None) -> datetime | None:
    return datetime.fromisoformat(iso) if iso else None


def skill_view(s: Skill, *, with_body: bool = True) -> SkillView:
    return SkillView(
        id=s.id,
        source=s.source,  # type: ignore[arg-type]
        name=s.name,
        description=s.description,
        body=s.body if with_body else None,
        allowed_tools=list(s.allowed_tools) if s.allowed_tools else None,
        version=s.version,
        read_only=s.read_only,
        deleted=s.deleted,
        updated_at=_dt(s.updated_at),
        owner=s.owner,
        argument_hint=s.argument_hint,
        steps=list(s.steps),
    )


def attachment_view(a: Attachment) -> AttachmentView:
    created = _dt(a.created_at)
    assert created is not None
    return AttachmentView(
        id=a.id,
        kind=a.kind,  # type: ignore[arg-type]
        name=a.name,
        mime=a.mime,
        size_bytes=a.size_bytes,
        width=a.width,
        height=a.height,
        meta=a.meta,
        created_at=created,
    )


def _skill_error(exc: SkillError) -> ChatError:
    status = {"not_found": 404, "skill_conflict": 409, "skill_exists": 409, "quota": 409}.get(
        exc.code, 422
    )
    return ChatError(str(exc), code=exc.code, status=status, extensions=exc.extra)


def _why_out(
    name: str,
    categories: tuple[str, ...],
    *,
    order_tools: bool,
    research_only: bool,
    known: bool,
    read_only: bool,
) -> tuple[Any, str | None]:
    """Why a turn would not offer a tool a skill names, as a code the
    console words (the same order of checks as ``catalog.why_not_offered``)."""
    from stonks.assistant import catalog

    if name in catalog.NEVER:
        return "never", None
    if name in catalog.ORDER_TOOLS and not order_tools:
        return "order_tools_off", None
    category = catalog.category_of(name)
    if not known and category is None and name not in catalog.DEFAULT_TOOLS:
        return "unknown", None
    if research_only and not read_only:
        return "research_only", None
    # the skill opens most tools by itself: only one that asks every time needs its category
    if category is not None and category not in categories and not catalog.skill_opens((name,)):
        return "category_off", category
    return "not_available", None


def _attachment_error(exc: AttachmentError) -> ChatError:
    return ChatError(str(exc), code=exc.code, status=exc.status)


class ChatExtrasMixin:
    if TYPE_CHECKING:
        # The host is AssistantChatService: its attributes, typed loosely here.
        def __getattr__(self, name: str) -> Any: ...

    # ---- follow-up chips (CHAT-CONV-17) --------------------------------------------------

    def _follow_ups(self, conversation_id: str, state: Any) -> list[dict[str, str]]:
        """The chips under a finished answer, from the tools it called. Any chip
        shown earlier in this chat is left out. A failure here never harms the
        answer: it just has no chips."""
        try:
            shown = [
                str(c.get("text", ""))
                for m in self.store.all_messages(conversation_id)
                for c in (m.meta.get("followUps") or [])
                if isinstance(c, dict)
            ]
            # every tool the answer called, in order, even one that failed:
            # the answer still speaks about that subject
            tools = [str(t.get("tool", "")) for t in state.trace]
            tools += [str(p.get("tool", "")) for p in state.tool_payloads]
            return [c.as_dict() for c in build_follow_ups(tools=tools, shown=shown)]
        except Exception as exc:
            _log.warning("assistant.follow_ups_failed", error=type(exc).__name__)
            return []

    # ---- skills -------------------------------------------------------------------------

    @property
    def skill_store(self) -> SkillStore:
        return SkillStore(self.store)

    def skills(self, principal: Principal) -> list[SkillView]:
        require(principal, Permission.READ)
        return [skill_view(s, with_body=False) for s in self.skill_store.list(principal.user_id)]

    def create_skill(
        self,
        principal: Principal,
        body: SkillWrite,
    ) -> SkillView:
        require(principal, Permission.READ)
        try:
            skill = self.skill_store.create(
                principal.user_id, body.name, body.description, body.body, body.allowed_tools
            )
        except SkillError as exc:
            raise _skill_error(exc) from None
        return skill_view(skill)

    def import_skill(self, principal: Principal, text: str) -> SkillView:
        require(principal, Permission.READ)
        try:
            name, description, body, tools = skills_mod.parse_markdown(text)
            skill = self.skill_store.create(principal.user_id, name, description, body, tools)
        except SkillError as exc:
            raise _skill_error(exc) from None
        return skill_view(skill)

    def _skill(self, principal: Principal, skill_id: str) -> Skill:
        require(principal, Permission.READ)
        skill = self.skill_store.get(principal.user_id, skill_id)
        if skill is None:
            raise ChatError("No such skill.", code="not_found", status=404)
        return skill

    def skill(self, principal: Principal, skill_id: str) -> SkillView:
        return skill_view(self._skill(principal, skill_id))

    def update_skill(
        self,
        principal: Principal,
        skill_id: str,
        body: SkillWrite,
    ) -> SkillView:
        require(principal, Permission.READ)
        try:
            skill = self.skill_store.update(
                principal.user_id,
                skill_id,
                body.name,
                body.description,
                body.body,
                body.allowed_tools,
                body.base_version,
            )
        except SkillError as exc:
            if exc.code == "skill_conflict":
                # the newer version itself, so the editor can show it (CHAT-SKILL-13)
                newer = self.skill_store.get(principal.user_id, skill_id)
                if newer is not None:
                    exc.extra["current"] = skill_view(newer).model_dump(mode="json")
            raise _skill_error(exc) from None
        return skill_view(skill)

    async def dry_run_skill(self, principal: Principal, body: SkillDryRun) -> SkillDryRunView:
        """The tools a skill would offer in a turn now, before it is saved
        (CHAT-SKILL-14). The same rule as the turn (``catalog.turn_tools``),
        against this person's gate and, with a chat, its categories and mode."""
        from stonks.assistant import catalog, guard

        require(principal, Permission.READ)
        with self._ctx.state() as state:
            gate = guard.gate_for(state, principal.user_id, self.config.envelope)
        categories: tuple[str, ...] = ()
        research_only = False
        if body.conversation_id:
            conv = self._owned(principal, body.conversation_id)
            # the categories a request carries now, after the schema budget
            categories = catalog.effective_categories(
                conv.tool_categories, order_tools=gate.order_tools
            )
            research_only = conv.research_only or conv.mode == "research"
        # a viewer's turn offers reads only (CHAT-SAFE-8)
        viewer = principal.role.value == "viewer"
        research_only = research_only or gate.research_only or viewer
        bridge = self._bridge(principal)
        try:
            import anyio

            with anyio.fail_after(10):
                infos = {i.name: i for i in await bridge.tools()}
        except Exception as exc:
            _log.warning("assistant.dry_run_tools_failed", error=type(exc).__name__)
            infos = {}
        finally:
            await bridge.aclose()
        infos = {n: i for n, i in infos.items() if n not in catalog.NEVER}
        read_only = {n: i.read_only for n, i in infos.items()}
        allowed = body.allowed_tools
        out = catalog.turn_tools(
            infos,
            categories,
            order_tools=gate.order_tools,
            research_only=research_only,
            allowed=allowed,
        )
        missing: list[SkillToolOutView] = []
        for name in dict.fromkeys(allowed or ()):
            if name in out:
                continue
            reason, category = _why_out(
                name,
                categories,
                order_tools=gate.order_tools,
                research_only=research_only,
                known=name in infos,
                read_only=read_only.get(name, True),
            )
            missing.append(
                SkillToolOutView(
                    tool=name, label=catalog.label(name), reason=reason, category=category
                )
            )
        return SkillDryRunView(
            offered=[ToolRefView(tool=n, label=catalog.label(n)) for n in sorted(out)],
            not_offered=missing,
            any_tool=allowed is None,
            research_only=research_only,
        )

    def delete_skill(self, principal: Principal, skill_id: str) -> None:
        skill = self._skill(principal, skill_id)
        if skill.read_only:
            raise ChatError("Built-in skills cannot be deleted.", code="read_only", status=409)
        if self.skill_store.delete(principal.user_id, skill_id):
            self._skill_deleted(principal.user_id, skill)

    def _skill_deleted(self, owner_id: str, skill: Skill) -> None:
        """Each chat that pins the skill stays usable (CHAT-SKILL-12): its
        chip turns to Skill deleted, its turns run with no skill, and the
        transcript says so once, on the last answer and live."""
        ref = {"id": skill.id, "name": skill.name, "deleted": True}
        for conv in self.store.pinned_to_skill(owner_id, skill.id):
            self.events.append(conv.id, ChatEvent("conversation", {"skill": ref}))
            leaf = self.store.message(conv.active_leaf_id) if conv.active_leaf_id else None
            if leaf is None or leaf.role != "assistant":
                continue
            notice = {"kind": "skill_deleted", "data": {"skill": skill.name}}
            self.store.update_message(leaf.id, meta={"notices": [notice]})
            self.events.append(conv.id, ChatEvent("notice", {**notice, "messageId": leaf.id}))

    def skill_ref(self, owner_id: str, skill_id: str) -> SkillRefView:
        """The chat's pinned skill for its chip: a deleted one shows as deleted."""
        skill = self.skill_store.get(owner_id, skill_id, include_deleted=True)
        if skill is None:
            return SkillRefView(id=skill_id, name=skill_id, deleted=True)
        return SkillRefView(id=skill.id, name=skill.name, deleted=skill.deleted)

    def skill_versions(
        self,
        principal: Principal,
        skill_id: str,
    ) -> list[SkillVersionView]:
        self._skill(principal, skill_id)
        return [
            SkillVersionView(version=v, description=d, created_at=datetime.fromisoformat(c))
            for v, d, c in self.skill_store.versions(principal.user_id, skill_id)
        ]

    def export_skill(
        self,
        principal: Principal,
        skill_id: str,
    ) -> tuple[str, str]:
        skill = self._skill(principal, skill_id)
        return skills_mod.to_markdown(skill), f"{skill.name}.md"

    # ---- prefs ---------------------------------------------------------------------------

    def _prefs_view(self, user_id: str) -> PrefsView:
        p = self.store.prefs(user_id)
        return PrefsView(
            instructions=p["instructions"],
            instructions_version=p["instructions_version"],
            first_visit_done=p["first_visit_done"],
            single_key_shortcuts=p["single_key_shortcuts"],
            notify_on_ready=p["notify_on_ready"],
            retention_days=p["retention_days"],
            time_zone=p["time_zone"] or self._user_time_zone(user_id),
        )

    def _user_time_zone(self, user_id: str) -> str:
        with self._ctx.state() as state:
            return user_zone_name(state, user_id)

    def prefs(self, principal: Principal) -> PrefsView:
        require(principal, Permission.READ)
        return self._prefs_view(principal.user_id)

    def update_prefs(
        self,
        principal: Principal,
        body: PrefsUpdate,
    ) -> PrefsView:
        require(principal, Permission.READ)
        current = self.store.prefs(principal.user_id)
        values: dict[str, Any] = {}
        if body.instructions is not None:
            base = body.base_instructions_version
            if base is not None and base != current["instructions_version"]:
                raise ChatError(
                    "Your instructions changed on another device.",
                    code="instructions_conflict",
                    status=409,
                    extensions={"current": current["instructions_version"]},
                )
            if body.instructions != current["instructions"]:
                values["instructions"] = body.instructions
                values["instructions_version"] = current["instructions_version"] + 1
        if body.time_zone is not None:
            try:
                ZoneInfo(body.time_zone)
            except (ZoneInfoNotFoundError, ValueError):
                raise ChatError("Unknown time zone.", code="invalid", status=422) from None
            values["time_zone"] = body.time_zone
        for key in (
            "first_visit_done",
            "single_key_shortcuts",
            "notify_on_ready",
            "retention_days",
        ):
            value = getattr(body, key)
            if value is not None:
                values[key] = value
        if values:
            self.store.save_prefs(principal.user_id, values)
        return self._prefs_view(principal.user_id)

    # ---- attachments --------------------------------------------------------------------------

    @property
    def attachments(self) -> AttachmentStore:
        root = Path(self._ctx.settings.state.path).parent
        return AttachmentStore(self.store, self.config.attachments, root)

    async def upload(
        self,
        principal: Principal,
        file: Any,
        conversation_id: str | None,
    ) -> AttachmentView:
        require(principal, Permission.READ)
        if conversation_id:
            self._owned(principal, conversation_id)
        limit = self.config.attachments.max_file_bytes
        data = await file.read(limit + 1)
        try:
            from anyio import to_thread

            att = await to_thread.run_sync(
                lambda: self.attachments.add(
                    principal.user_id,
                    conversation_id,
                    file.filename or "file",
                    file.content_type or "",
                    data,
                )
            )
        except AttachmentError as exc:
            raise _attachment_error(exc) from None
        return attachment_view(att)

    async def upload_video(
        self,
        principal: Principal,
        frames: list[Any],
        meta: str,
        conversation_id: str | None,
    ) -> AttachmentView:
        require(principal, Permission.READ)
        settings = self.config.attachments
        # count first, then read at most max_file_bytes in total: a request
        # with a thousand frames never lands in memory
        if not frames or len(frames) > settings.max_frames:
            raise ChatError(
                f"Send between 1 and {settings.max_frames} frames.", code="invalid", status=422
            )
        if conversation_id:
            self._owned(principal, conversation_id)
        try:
            info = json.loads(meta or "{}")
        except ValueError:
            raise ChatError("meta must be JSON.", code="invalid", status=422) from None
        if not isinstance(info, dict):
            raise ChatError("meta must be a JSON object.", code="invalid", status=422)
        limit = settings.max_file_bytes
        raw: list[bytes] = []
        total = 0
        for f in frames:
            chunk = await f.read(limit + 1 - total)
            total += len(chunk)
            if total > limit:
                raise ChatError(
                    f"The frames are larger than {limit // (1024 * 1024)} MB.",
                    code="too_large",
                    status=413,
                )
            raw.append(chunk)
        try:
            from anyio import to_thread

            att = await to_thread.run_sync(
                lambda: self.attachments.add_video(principal.user_id, conversation_id, raw, info)
            )
        except AttachmentError as exc:
            raise _attachment_error(exc) from None
        return attachment_view(att)

    def attachment_content(
        self,
        principal: Principal,
        attachment_id: str,
        variant: str,
    ) -> tuple[bytes, str, str]:
        require(principal, Permission.READ)
        att = self.attachments.get(principal.user_id, attachment_id)
        if att is None:
            raise ChatError("No such attachment.", code="not_found", status=404)
        rel = att.thumb_rel_path if variant == "thumb" and att.thumb_rel_path else att.rel_path
        if att.kind == "video":
            frames = self.attachments.frames(att)
            return frames[0], "image/jpeg", f"{att.name}.jpg"
        return self.attachments.path(rel).read_bytes(), att.mime, att.name

    def delete_attachment(
        self,
        principal: Principal,
        attachment_id: str,
    ) -> None:
        require(principal, Permission.READ)
        if not self.attachments.delete(principal.user_id, attachment_id):
            raise ChatError("No such attachment.", code="not_found", status=404)

    # ---- per-turn context ----------------------------------------------------------------------

    def turn_context(
        self,
        owner_id: str,
        skill_id: str | None,
        *,
        portfolio_id: str | None = None,
        memory: bool = True,
    ) -> tuple[str, str, Skill | None]:
        """The system prompt's per-chat and per-turn parts. The per-chat
        part: the data plan and the person's portfolios (CHAT-MEM-13,
        CHAT-MEM-14), the pinned portfolio (CHAT-MEM-10), saved memories as
        untrusted data (CHAT-MEM-12), then the person's instructions and the
        chat's skill, each marked as the person's words (CHAT-MEM-11). The
        per-turn part, apart: date, zone and market sessions (CHAT-MEM-9).
        It goes after everything stable, so two turns share the prompt
        prefix (CHAT-PERF-13)."""
        prefs = self._prefs_view(owner_id)
        cfg = self._ctx.settings.assistant
        zone = prefs.time_zone
        portfolio = self._pinned_portfolio(owner_id, portfolio_id) if portfolio_id else None
        memories = [m.text for m in self.store.memories(owner_id)] if memory else []
        now = datetime.now(UTC)
        tail_lines = [turn_context_mod.build(now=now, time_zone=zone, exchanges=())]
        tail_lines.extend(self.market_lines(owner_id, now, zone, cfg.context_exchanges))
        stable = turn_context_mod.build(
            now=now, time_zone=zone, exchanges=(), portfolio=portfolio, memories=memories
        )
        _, _, rest = stable.partition("\n")
        lines = [block for block in self._turn_facts(owner_id) if block]
        if rest:
            lines.append(rest)
        if prefs.instructions.strip():
            body = prefs.instructions.replace("</instructions", "&lt;/instructions")
            lines.append(f'<instructions trust="user">\n{body}\n</instructions>')
        store = self.skill_store
        skill = store.get(owner_id, skill_id) if skill_id else None
        # names and descriptions only; a body loads when picked or with
        # load_skill (CHAT-SKILL-6)
        index = skills_mod.index_block(store.list(owner_id), picked=skill.id if skill else None)
        if index:
            lines.append(index)
        if skill is not None:
            lines.append(skills_mod.prompt_block(skill))
        return "\n".join(lines), "\n".join(tail_lines), skill

    #: At most this many markets in the turn context.
    MAX_MARKETS = 5

    def market_lines(
        self, owner_id: str, now: datetime, zone: str, exchanges: Sequence[str] = ()
    ) -> list[str]:
        """The market's state today by its calendar, one line per market
        (CHAT-MEM-9, CHAT-MKT-6, CHAT-MKT-8): the live books' submit
        calendar, the markets of the person's open suggestions, then the
        exchanges named in ``[assistant] context_exchanges``. A calendar that
        fails is left out, never the turn."""
        from stonks.production import trading_moments as moments
        from stonks.scheduling.calendar import (
            UnknownCalendarError,
            calendar_for_exchange,
            get_calendar,
        )

        calendars: dict[str, Any] = {}
        try:
            cal = get_calendar(self._ctx.settings.production.live.submit.calendar)
            calendars[cal.name] = cal
        except UnknownCalendarError:
            pass
        with self._ctx.state() as state:
            rows = state.sql(
                "SELECT DISTINCT ticker FROM order_drafts WHERE owner_id = ?"
                " AND status IN ('pending', 'needs_recheck') ORDER BY ticker LIMIT 20",
                [owner_id],
            )
        for r in rows:
            cal = moments.ticker_calendar(str(r["ticker"]))
            if cal is not None:
                calendars.setdefault(cal.name, cal)
        for code in exchanges:
            try:
                cal = calendar_for_exchange(code)
            except UnknownCalendarError:
                continue
            calendars.setdefault(cal.name, cal)
        lines: list[str] = []
        for cal in list(calendars.values())[: self.MAX_MARKETS]:
            try:
                lines.append(moments.market_line(cal, now, zone))
            except Exception as exc:
                _log.warning("assistant_chat.market_line_failed", calendar=cal.name, error=str(exc))
        if lines:
            lines.append(
                'Answer questions about "today" and the next session from these lines,'
                " never from the weekday alone."
            )
        return lines

    def instructions_version(self, owner_id: str) -> int | None:
        """The version of the instructions a turn runs with; None when empty."""
        prefs = self._prefs_view(owner_id)
        return prefs.instructions_version if prefs.instructions.strip() else None

    def _pinned_portfolio(
        self, owner_id: str, portfolio_id: str
    ) -> tuple[str, str, str | None] | None:
        """Name, base currency and tax region of the chat's portfolio, when it
        is the person's own; None otherwise or when the read fails."""
        try:
            with self._ctx.state() as state:
                rows = state.sql(
                    "SELECT p.name, p.base_currency, t.jurisdiction FROM portfolios p"
                    " LEFT JOIN portfolio_tax_settings t ON t.portfolio_id = p.id"
                    " WHERE p.id = ? AND p.owner_id = ?",
                    [portfolio_id, owner_id],
                )
        except Exception as exc:  # the context never stops a turn
            _log.warning("assistant.pinned_portfolio_failed", error=type(exc).__name__)
            return None
        if not rows:
            return None
        r = rows[0]
        return str(r["name"]), str(r["base_currency"] or "USD"), r["jurisdiction"] or "us"

    # ---- memories (CHAT-MEM-12) ------------------------------------------------------------

    def memories(self, principal: Principal) -> list[MemoryView]:
        require(principal, Permission.READ)
        return [_memory_view(m) for m in self.store.memories(principal.user_id)]

    def save_memory(self, principal: Principal, body: MemoryCreate) -> MemoryView:
        """Keep a note only because the person asked: the /remember command
        or the settings sheet. The model has no tool that writes here."""
        require(principal, Permission.READ)
        if len(self.store.memories(principal.user_id)) >= MAX_MEMORIES:
            raise ChatError(
                f"You can keep up to {MAX_MEMORIES} memories. Delete one first.",
                code="quota",
                status=409,
            )
        cid = body.conversation_id
        if cid is not None and self._owned(principal, cid).temporary:
            # a temporary chat is never used for memory (CHAT-PRIV-9)
            raise ChatError(
                "A temporary chat is not kept, so nothing from it is saved to memory.",
                code="temporary",
                status=409,
            )
        row = self.store.add_memory(principal.user_id, body.text, conversation_id=cid)
        if cid is not None:
            self.events.append(
                cid, ChatEvent("notice", {"kind": "memory_saved", "data": {"id": row.id}})
            )
        return _memory_view(row)

    def update_memory(self, principal: Principal, memory_id: str, body: MemoryUpdate) -> MemoryView:
        require(principal, Permission.READ)
        row = self.store.update_memory(principal.user_id, memory_id, body.text)
        if row is None:
            raise ChatError("No such memory.", code="not_found", status=404)
        return _memory_view(row)

    def delete_memory(self, principal: Principal, memory_id: str) -> None:
        require(principal, Permission.READ)
        if not self.store.delete_memory(principal.user_id, memory_id):
            raise ChatError("No such memory.", code="not_found", status=404)

    def skill_loader(self, owner_id: str) -> Callable[[str], str | None]:
        """``load_skill`` for one person's turn: a body by name, built-in or
        their own, as their words (CHAT-SKILL-6, CHAT-SKILL-7), then where
        the tools it names are (CHAT-SKILL-15)."""
        from stonks.assistant import catalog

        store = self.skill_store

        def load(name: str) -> str | None:
            for found in store.list(owner_id):
                if found.name == name:
                    note = catalog.skill_tools_note(found.allowed_tools)
                    return "\n".join(x for x in (skills_mod.prompt_block(found), note) if x)
            return None

        return load

    def _turn_facts(self, owner_id: str) -> list[str]:
        """The data plan limits (CHAT-MEM-14) and the person's portfolios
        with PAPER or LIVE, live stage and base currency, never holdings
        (CHAT-MEM-13). Each is left out when it cannot be read: a turn never
        fails for its context."""
        out: list[str] = []
        try:
            from stonks.ingest.ensure import vendor_limits

            ensure = self._ctx.settings.ensure
            plans = [
                turn_facts.PlanFact.of(
                    source, plan, vendor_limits(source, plan, ensure.history_days)
                )
                for source, plan in sorted(ensure.plans.items())
            ]
            out.append(turn_facts.data_plan_block(plans))
        except Exception as exc:
            _log.warning("assistant_chat.plan_facts_failed", error=str(exc))
        try:
            out.append(turn_facts.portfolios_block(self._portfolio_facts(owner_id)))
        except Exception as exc:
            _log.warning("assistant_chat.portfolio_facts_failed", error=str(exc))
        return out

    def _portfolio_facts(self, owner_id: str) -> list[turn_facts.PortfolioFact]:
        """The person's own open portfolios, oldest first, without the paper
        twins of broker books. PAPER or LIVE comes from the one stamp every
        view uses, which reads LIVE when unsure."""
        from stonks.production.live.stages import DEFAULT_STAGE, STAGES, stages_enabled
        from stonks.production.live.stamp import BookStamps

        with self._ctx.state() as state:
            staged = stages_enabled(state)
            stage_col = "live_stage" if staged else "NULL AS live_stage"
            rows = state.sql(
                f"SELECT id, name, base_currency, {stage_col} FROM portfolios"
                " WHERE owner_id = ? AND status != 'archived' AND paper_of IS NULL"
                " ORDER BY created_at, id",
                [owner_id],
            )
            stamps = BookStamps(state, self._ctx.settings)
            return [
                turn_facts.PortfolioFact(
                    id=str(r["id"]),
                    name=str(r["name"]),
                    live=stamps.live(str(r["id"])),
                    stage=str(r["live_stage"]) if r["live_stage"] in STAGES else DEFAULT_STAGE,
                    base_currency=str(r["base_currency"] or "USD"),
                )
                for r in rows
            ]

    # ---- titles ------------------------------------------------------------------------------

    def maybe_title(self, conversation_id: str, owner_id: str) -> None:
        """After the first answer, a short model title (lowest priority). It
        gives way the moment a person's turn waits for the model, and the
        first words of the first message stay the title (CHAT-FAIL-29)."""
        conv = self.store.conversation(conversation_id)
        if (
            not self.config.auto_titles
            or conv is None
            or conv.title_source != "fallback"
            or not self.runtime.started
        ):
            return

        @asynccontextmanager
        async def slot() -> AsyncIterator[None]:
            async with self.runtime.scheduler.slot("title", owner=owner_id):
                yield

        async def job() -> None:
            import anyio

            from stonks.assistant.model import ChatMessage, ModelTurn

            path = self.store.path(conversation_id, conv.active_leaf_id)
            text = "\n".join(
                f"{m.role}: {m.content[:500]}" for m in path if m.role in ("user", "assistant")
            )
            model = await self._model(False, self.side_config(conv))
            parts: list[str] = []
            scheduler = self.runtime.scheduler

            async def write() -> None:
                async for chunk in model.stream(
                    [ChatMessage("system", TITLE_PROMPT), ChatMessage("user", text[:4000])],
                    [],
                    max_tokens=24,
                    temperature=0.2,
                ):
                    if isinstance(chunk, str):
                        parts.append(chunk)
                    elif isinstance(chunk, ModelTurn) and not parts:
                        parts.append(chunk.text)

            with anyio.fail_after(60):
                async with slot(), anyio.create_task_group() as tg:

                    async def give_way() -> None:
                        # a person's turn never waits for a title (CHAT-FAIL-29)
                        await scheduler.until_interactive_waits()
                        parts.clear()
                        tg.cancel_scope.cancel()

                    async def title_then_stop() -> None:
                        await write()
                        tg.cancel_scope.cancel()

                    tg.start_soon(give_way)
                    tg.start_soon(title_then_stop)
            # plain words only, never markdown or HTML (CHAT-MSG-12)
            title = plain_label("".join(parts), 60)
            fresh = self.store.conversation(conversation_id)
            if not title or fresh is None or fresh.title_source != "fallback":
                return  # the person renamed it meanwhile: theirs wins
            self.store.update(conversation_id, title=title, title_source="auto")
            self.events.append(conversation_id, ChatEvent("conversation", {"title": title}))

        self.runtime.spawn(job, "title")


#: What the @ picker finds (CHAT-CONV-11).
MENTION_KINDS = (
    "ticker",
    "portfolio",
    "strategy",
    "lab_run",
    "universe",
    "screen",
    "watchlist",
    "factor",
    "chat",
)
#: What a message may reference: the picker's kinds, and ``run`` for a lab run.
REF_KINDS = (*MENTION_KINDS, "run")


class MentionsMixin:
    if TYPE_CHECKING:
        # The host is AssistantChatService: its attributes, typed loosely here.
        def __getattr__(self, name: str) -> Any: ...

    def resolve_refs(
        self, principal: Principal, refs: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """The @ chips of a message, resolved here with an owner check
        (CHAT-CONV-11): each gets the server's label, and one the person
        cannot see (another person's portfolio, a deleted watchlist) is kept
        as a gone chip with its id only, so its name and data never reach
        the model. An unknown kind is refused."""
        out: list[dict[str, Any]] = []
        for ref in refs:
            kind, ref_id = str(ref.get("kind", "")), str(ref.get("id", ""))
            if kind not in REF_KINDS:
                raise ChatError(f"Unknown reference kind {kind!r}.", code="invalid", status=422)
            try:
                label = self._ref_label(principal, "lab_run" if kind == "run" else kind, ref_id)
            except Exception as exc:  # fails closed: unreadable means not shown
                _log.warning("assistant_chat.ref_failed", kind=kind, error=str(exc))
                label = None
            out.append(
                {"kind": kind, "id": ref_id, "label": label or ref_id, "gone": label is None}
            )
        return out

    def _ref_label(self, principal: Principal, kind: str, ref_id: str) -> str | None:
        """The label of one thing the person may name, or None."""
        uid = principal.user_id
        owned = {
            "portfolio": (
                "SELECT name FROM portfolios WHERE id = ? AND owner_id = ? AND status != 'archived'"
            ),
            "watchlist": "SELECT name FROM watchlists WHERE id = ? AND owner_id = ?",
            "screen": "SELECT name FROM screens WHERE id = ? AND owner_id = ?",
            "chat": (
                "SELECT CASE WHEN title = '' THEN 'New chat' ELSE title END"
                " FROM assistant_conversations WHERE id = ? AND owner_id = ?"
                " AND deleted_at IS NULL"
            ),
        }
        shared = {
            "strategy": "SELECT id FROM strategies WHERE id = ?",
            "lab_run": "SELECT id FROM lab_runs WHERE id = ?",
        }
        if kind in owned or kind in shared:
            sql = owned.get(kind) or shared[kind]
            args = [ref_id, uid] if kind in owned else [ref_id]
            with self._ctx.state() as state:
                rows = state.sql(sql, args)
            return str(rows[0][0]) if rows else None
        if kind == "ticker":
            from stonks.app.market import MarketDataService

            page = MarketDataService(self._ctx).instruments(
                q=ref_id, include_delisted=True, limit=1, offset=0
            )
            hit = next((i for i in page.items if i.id.upper() == ref_id.upper()), None)
            return hit.id if hit is not None else None
        if kind == "factor":
            from stonks.factors.registry import factor_catalog

            return ref_id if ref_id in factor_catalog() else None
        if kind == "universe":
            from stonks.app.universe_access import UniverseAccess
            from stonks.universes.store import UniverseStore

            if ref_id not in set(UniverseAccess(self._ctx).visible_ids(principal, [ref_id])):
                return None
            with self._ctx.lake() as lake:
                found = next((d for d in UniverseStore(lake).list() if d.id == ref_id), None)
            return (found.name or found.id) if found is not None else None
        return None

    def mentions(
        self,
        principal: Principal,
        q: str,
        kinds: list[str] | None = None,
        limit: int = 5,
    ) -> MentionPage:
        """Things the person can name in a message, each lookup bounded and
        failing alone (a lake that is busy still lets portfolios answer)."""
        require(principal, Permission.READ)
        text = q.strip()
        wanted = [k for k in (kinds or MENTION_KINDS) if k in MENTION_KINDS]
        like = f"%{fold_search(text).replace('!', '!!').replace('%', '!%').replace('_', '!_')}%"
        items: list[MentionView] = []
        skipped: list[str] = []
        for kind in wanted:
            try:
                found = self._mention_lookup(principal, kind, text, like, limit)
            except Exception as exc:  # one source failing never fails the picker
                _log.warning("assistant_chat.mention_failed", kind=kind, error=str(exc))
                skipped.append(kind)
                continue
            items.extend(MentionView(kind=kind, id=i, label=label) for i, label in found)  # type: ignore[arg-type]
        return MentionPage(items=items, skipped=skipped)

    def _mention_lookup(
        self,
        principal: Principal,
        kind: str,
        text: str,
        like: str,
        limit: int,
    ) -> list[tuple[str, str]]:
        uid = principal.user_id
        state_queries = {
            "portfolio": (
                "SELECT id, name FROM portfolios WHERE owner_id = ? AND status != 'archived'"
                " AND (fold(name) LIKE ? ESCAPE '!' OR fold(id) LIKE ? ESCAPE '!') ORDER BY name LIMIT ?",
                [uid, like, like, limit],
            ),
            "watchlist": (
                "SELECT id, name FROM watchlists WHERE owner_id = ?"
                " AND fold(name) LIKE ? ESCAPE '!' ORDER BY name LIMIT ?",
                [uid, like, limit],
            ),
            "screen": (
                "SELECT id, name FROM screens WHERE owner_id = ?"
                " AND fold(name) LIKE ? ESCAPE '!' ORDER BY name LIMIT ?",
                [uid, like, limit],
            ),
            "strategy": (
                "SELECT id, id || ' (' || status || ')' FROM strategies"
                " WHERE fold(id) LIKE ? ESCAPE '!' ORDER BY id LIMIT ?",
                [like, limit],
            ),
            "lab_run": (
                "SELECT id, strategy_class FROM lab_runs WHERE fold(id) LIKE ? ESCAPE '!'"
                " OR fold(strategy_class) LIKE ? ESCAPE '!' ORDER BY id DESC LIMIT ?",
                [like, like, limit],
            ),
        }
        state_queries["chat"] = (
            "SELECT id, CASE WHEN title = '' THEN 'New chat' ELSE title END"
            " FROM assistant_conversations WHERE owner_id = ? AND deleted_at IS NULL"
            " AND (fold(title) LIKE ? ESCAPE '!' OR fold(id) LIKE ? ESCAPE '!')"
            " ORDER BY updated_at DESC LIMIT ?",
            [uid, like, like, limit],
        )
        if kind in state_queries:
            sql, args = state_queries[kind]
            with self._ctx.state() as state:
                return [(str(r[0]), str(r[1])) for r in state.sql(sql, args)]
        if kind == "ticker":
            from stonks.app.market import MarketDataService

            page = MarketDataService(self._ctx).instruments(q=text or None, limit=limit, offset=0)
            return [(i.id, f"{i.id} {i.name or ''}".strip()) for i in page.items]
        if kind == "factor":
            from stonks.factors.registry import factor_catalog

            needle = fold_search(text)
            return [
                (f.id, f"{f.id} {f.description}".strip()[:80])
                for f in factor_catalog().values()
                if needle in fold_search(f"{f.id}\n{f.description}")
            ][:limit]
        if kind == "universe":
            from stonks.app.universe_access import UniverseAccess
            from stonks.universes.store import UniverseStore

            needle = fold_search(text)
            with self._ctx.lake() as lake:
                found = [
                    (d.id, d.name or d.id)
                    for d in UniverseStore(lake).list()
                    if needle in fold_search(f"{d.id}\n{d.name or ''}")
                ]
            seen = set(UniverseAccess(self._ctx).visible_ids(principal, [i for i, _ in found]))
            return [f for f in found if f[0] in seen][:limit]
        return []
