"""The assistant's model slot over the service layer (docs/assistant.md,
Model switching; CHAT-MODEL-*).

One model fits the GPU at a time. A person picks a model per chat; the
slot (:mod:`stonks.assistant.slot`) unloads the old one and loads the new
one as a tracked switch. This service shows the slot's state, starts,
cancels and retries switches, streams every phase to open chats, and gives
admins the model block of the status page with its three actions, each
written to the audit log.
"""

from __future__ import annotations

import statistics
from collections.abc import AsyncIterator
from datetime import datetime, timedelta
from typing import Any, Literal

import anyio
from pydantic import BaseModel, ConfigDict, Field

from stonks.accounts.audit import AuditLog
from stonks.accounts.timezones import user_zone_name
from stonks.app.assistant import AssistantService
from stonks.app.context import AppContext
from stonks.app.errors import ConfigurationError, ConflictError, FieldError, NotFoundError
from stonks.app.pagination import Page, PageWindow, page_of
from stonks.app.serialize import UtcDatetime
from stonks.app.system_settings import Reason
from stonks.assistant.settings import MODEL_ID_PATTERN, AssistantConfig, AssistantModelSpec
from stonks.assistant.slot import ModelSlot, SwitchRefused
from stonks.assistant.switch_store import SwitchRecord, SwitchStore
from stonks.auth.policy import Permission, allowed, require
from stonks.auth.principal import Principal
from stonks.config_overrides.store import OverrideStore
from stonks.core.clock import SYSTEM_CLOCK
from stonks.core.zones import clock_text
from stonks.logging import get_logger

_log = get_logger("stonks.app.assistant_models")

#: The most switches the list route reads: a person's recent history.
MAX_LISTED = 200

#: How often the event stream looks for news, and sends a keep-alive.
_EVENT_POLL_SECONDS = 0.2
_KEEPALIVE_SECONDS = 15.0

SwitchStatusName = Literal[
    "waiting", "unloading", "loading", "warming", "ready", "failed", "cancelled", "interrupted"
]
ModelState = Literal["loaded", "loadable", "first_load", "not_installed", "load_failed", "locked"]


class ModelSwitchRefused(ConflictError):
    """The slot will not take this switch (locked, not managed, ...)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code  # type: ignore[misc]  # instance code per refusal


class SwitchView(BaseModel):
    """One model switch with the time of each phase (CHAT-MODEL-2)."""

    id: str
    reason: Literal["pick", "turn", "warm", "fallback", "admin", "scheduled"]
    mine: bool = Field(description="You asked for this switch.")
    from_model: str | None = Field(description="The catalog id of the model before, if any.")
    from_label: str | None
    to_model: str | None = Field(description="The catalog id of the target; null: none (unload).")
    to_label: str
    status: SwitchStatusName
    phases: dict[str, UtcDatetime] = Field(description="When each phase started.")
    phase_started_at: UtcDatetime | None
    created_at: UtcDatetime
    finished_at: UtcDatetime | None
    elapsed_seconds: float = Field(description="Since the switch was asked for.")
    load_elapsed_seconds: float | None = Field(
        description="Seconds in the loading phase so far (while loading)."
    )
    load_seconds: float | None = Field(description="How long the load took (when ready).")
    estimate_seconds: float | None = Field(
        description="Median of the last loads of this model; null before 3 loads."
    )
    first_loads: bool = Field(description="Too few loads for an estimate: up to a minute.")
    slow: bool = Field(description="The load passed twice the estimate (at least 30 s).")
    queue_position: int | None = Field(description="Place in the model queue while waiting.")
    wait_seconds: float | None = Field(description="Estimated wait before it starts.")
    waiting_for_other_chat: bool = Field(description="Another chat holds the model now.")
    placement: Literal["gpu", "partial", "cpu"] | None
    error_code: str | None
    error: str | None = Field(description="A plain sentence for the chat.")
    notice: str | None = Field(description="A line beside the phase, e.g. going back.")
    retry_at: UtcDatetime | None = Field(description="When the server retries by itself.")
    error_detail: str | None = Field(default=None, description="The raw cause (admins only).")
    admin_hint: str | None = Field(default=None, description="The fix (admins only).")


class ModelStateView(BaseModel):
    id: str
    label: str
    model: str = Field(description="The name the model server serves.")
    hint: str = Field(default="", description="One line the picker shows under the name.")
    state: ModelState
    state_text: str = Field(
        description='What the picker shows: "Loaded", "About 9 s to load", "Not installed", '
        '"Load failed, try again at 15:42 Berlin time", "Locked by your admin".'
    )
    estimate_seconds: float | None
    last_load_seconds: float | None
    failed_until: UtcDatetime | None
    supports_thinking: bool
    supports_vision: bool
    research: bool = Field(description="The research loop can run with it (it has a cutoff).")
    thinking_first_answer_seconds: float | None = Field(
        description="Median seconds to the first answer token with thinking on, from recent turns."
    )


class HealthItemView(BaseModel):
    code: str
    message: str


class ModelSlotAdminView(BaseModel):
    """The admin's model block (CHAT-MODEL-33)."""

    version: str | None = Field(description="The Ollama version.")
    size_bytes: int | None = Field(description="The loaded model's size in memory.")
    vram_bytes: int | None = Field(description="Of which on the GPU.")
    gpu_share: float | None = Field(description="vram / size, 1.0 is all on the GPU.")
    stuck: str | None
    two_models: bool
    down_seconds: float | None
    median_turn_seconds: float
    last_24h: dict[str, Any] = Field(
        description="Switches by outcome and failures by reason in the last 24 hours."
    )


class ModelSlotView(BaseModel):
    managed: bool = Field(
        description="The app loads and unloads models (Ollama); false: the server does it."
    )
    loaded: str | None = Field(description="The catalog id of the loaded model, if known.")
    loaded_label: str | None
    placement: Literal["gpu", "partial", "cpu"] | None
    switching: SwitchView | None = Field(description="The switch running now.")
    queue_length: int
    running_turns: int
    others_using: bool = Field(description="Another chat uses or waits for the model now.")
    busy: bool = Field(description="Many switches lately: each one makes everyone wait.")
    busy_message: str | None
    paused_until: UtcDatetime | None
    lock_to_default: bool
    thinking_allowed: bool
    default_model: str | None = Field(
        default=None, description="The catalog id of the default model."
    )
    models: list[ModelStateView]
    health: list[HealthItemView]
    admin: ModelSlotAdminView | None = Field(default=None, description="Admins only.")


class SwitchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model: str = Field(pattern=MODEL_ID_PATTERN, description="A model id from the catalog.")


class ModelAdminAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["load_default", "unload_all", "lock", "unlock", "clear_failures"] = Field(
        description="load_default: load the default model now. unload_all: free the GPU. "
        "lock / unlock: every chat on the default model. clear_failures: lift a pause and "
        "let models that failed to load be tried again."
    )
    reason: Reason = Field(description="Why, kept in the audit log.")


class ModelSlotService:
    def __init__(self, context: AppContext, assistant: AssistantService) -> None:
        self._ctx = context
        self._assistant = assistant
        self._store = SwitchStore(context.state)

    # ---- helpers -------------------------------------------------------------------

    @property
    def _cfg(self) -> AssistantConfig:
        return self._ctx.settings.assistant

    def _slot(self) -> ModelSlot:
        if not self._cfg.enabled:
            raise ConfigurationError("the assistant is off: set [assistant] base_url")
        slot = self._assistant.slot
        if slot is None:
            raise ModelSwitchRefused("not_managed", "This model server loads models by itself")
        return slot

    def _spec(self, model_id: str) -> AssistantModelSpec:
        spec = self._cfg.find(model_id)
        if spec is None:
            known = [m.id for m in self._cfg.models]
            raise FieldError("model", "unknown_model", f"no model {model_id!r}; one of {known}")
        return spec

    def _id_of(self, model: str | None) -> str | None:
        if not model:
            return None
        return next((m.id for m in self._cfg.models if m.model == model), model)

    @staticmethod
    def _admin(principal: Principal) -> bool:
        return allowed(principal, Permission.SETTINGS_READ)

    def _view(self, slot: ModelSlot, rec: SwitchRecord, principal: Principal) -> SwitchView:
        return self._from_raw(slot.view(rec), principal)

    def _from_raw(self, raw: dict[str, Any], principal: Principal) -> SwitchView:
        admin = self._admin(principal)
        return SwitchView(
            id=raw["id"],
            reason=raw["reason"],
            mine=raw.get("requester_id") == principal.user_id,
            from_model=self._id_of(raw["from_model"]),
            from_label=raw["from_label"],
            to_model=self._id_of(raw["to_model"]),
            to_label=raw["to_label"],
            status=raw["status"],
            phases=raw["phases"],
            phase_started_at=raw["phase_started_at"],
            created_at=raw["created_at"],
            finished_at=raw["finished_at"],
            elapsed_seconds=raw["elapsed_seconds"],
            load_elapsed_seconds=raw["load_elapsed_seconds"],
            load_seconds=raw["load_seconds"],
            estimate_seconds=raw["estimate_seconds"],
            first_loads=raw["first_loads"],
            slow=raw["slow"],
            queue_position=raw["queue_position"],
            wait_seconds=raw["wait_seconds"],
            waiting_for_other_chat=raw["waiting_for_other_chat"],
            placement=raw["placement"],
            error_code=raw["error_code"],
            error=raw["error"],
            notice=raw.get("notice"),
            retry_at=raw["retry_at"],
            error_detail=raw["error_detail"] if admin else None,
            admin_hint=raw["admin_hint"] if admin else None,
        )

    def _slot_for(self, switch_id: str) -> ModelSlot:
        """The slot for a route on one switch: with no slot there is no
        switch to read or act on, so the answer is not found."""
        if not self._cfg.enabled or self._assistant.slot is None:
            raise NotFoundError(f"no model switch {switch_id!r}")
        return self._assistant.slot

    def _owned(self, slot: ModelSlot, principal: Principal, switch_id: str) -> SwitchRecord:
        rec = slot.get(switch_id)
        if rec is None or (rec.requester_id != principal.user_id and not self._admin(principal)):
            raise NotFoundError(f"no model switch {switch_id!r}")
        return rec

    # ---- reads -----------------------------------------------------------------------

    def status(self, principal: Principal) -> ModelSlotView:
        """The slot now: the loaded model, each model's state for the picker,
        a running switch, the queue, health; and for admins the model block."""
        require(principal, Permission.READ)
        cfg = self._cfg
        slot = self._assistant.slot
        with self._ctx.state() as state:
            zone = user_zone_name(state, principal.user_id)
        if not cfg.enabled or slot is None:
            return ModelSlotView(
                managed=False,
                loaded=None,
                loaded_label=None,
                placement=None,
                switching=None,
                queue_length=0,
                running_turns=0,
                others_using=False,
                busy=False,
                busy_message=None,
                paused_until=None,
                lock_to_default=cfg.lock_to_default,
                thinking_allowed=cfg.thinking_allowed,
                default_model=cfg.default_spec.id if cfg.enabled else None,
                models=[self._model_state(cfg, m, None, zone) for m in cfg.models],
                health=[],
            )
        snap = slot.snapshot(principal.user_id)
        running = slot.get(snap["switching"]) if snap["switching"] else None
        by_model = {m["model"]: m for m in snap["models"]}
        admin = None
        if self._admin(principal):
            size, vram = snap["size"], snap["size_vram"]
            try:
                last = self._store.summary(SYSTEM_CLOCK.now() - timedelta(hours=24))
            except Exception as exc:  # a slow state file never breaks the page
                last = {"error": str(exc)}
            admin = ModelSlotAdminView(
                version=snap["version"],
                size_bytes=size,
                vram_bytes=vram,
                gpu_share=round(vram / size, 3) if size else None,
                stuck=snap["stuck"],
                two_models=snap["two_models"],
                down_seconds=snap["down_seconds"],
                median_turn_seconds=snap["median_turn_seconds"],
                last_24h=last,
            )
        slot.probe_soon()
        return ModelSlotView(
            managed=snap["managed"],
            loaded=self._id_of(snap["loaded"]),
            loaded_label=next(
                (m.label for m in cfg.models if m.model == snap["loaded"]), snap["loaded"]
            ),
            placement=snap["placement"],
            switching=None if running is None else self._view(slot, running, principal),
            queue_length=snap["queue_length"],
            running_turns=snap["running_turns"],
            others_using=snap["others_using"],
            busy=snap["busy"],
            busy_message=(
                "The model has switched often in the last 10 minutes. "
                "Each switch makes everyone wait"
                if snap["busy"]
                else None
            ),
            paused_until=snap["paused_until"],
            lock_to_default=cfg.lock_to_default,
            thinking_allowed=cfg.thinking_allowed,
            default_model=cfg.default_spec.id,
            models=[self._model_state(cfg, m, by_model.get(m.model), zone) for m in cfg.models],
            health=[HealthItemView(code=c, message=m) for c, m in slot.health()],
            admin=admin,
        )

    def _model_state(
        self,
        cfg: AssistantConfig,
        spec: AssistantModelSpec,
        live: dict[str, Any] | None,
        zone: str,
    ) -> ModelStateView:
        live = live or {}
        estimate = live.get("estimate_seconds")
        failed_until = live.get("failed_until")
        if live.get("locked"):
            state, text = "locked", "Locked by your admin"
        elif live.get("loaded"):
            state, text = "loaded", "Loaded"
        elif live.get("installed") is False:
            state, text = "not_installed", "Not installed"
        elif failed_until is not None:
            at = clock_text(failed_until, zone)
            state, text = "load_failed", f"Load failed, try again at {at}"
        elif estimate is not None:
            state, text = "loadable", f"About {estimate:g} s to load"
        else:
            state, text = "first_load", "First loads on this server can take up to a minute"
        try:
            firsts = self._assistant._store.first_answer_seconds(spec.model, thinking=True)
        except Exception:
            firsts = []
        return ModelStateView(
            id=spec.id,
            label=spec.label,
            model=spec.model,
            hint=spec.hint,
            state=state,
            state_text=text,
            estimate_seconds=estimate,
            last_load_seconds=live.get("last_load_seconds"),
            failed_until=failed_until,
            supports_thinking=spec.supports_thinking,
            supports_vision=spec.supports_vision,
            research=cfg.cutoff_for(spec.id) is not None,
            thinking_first_answer_seconds=round(statistics.median(firsts), 1) if firsts else None,
        )

    def get_switch(self, principal: Principal, switch_id: str) -> SwitchView:
        """One of your switches, by id: a reconnecting chat reads it here
        (CHAT-MODEL-23)."""
        require(principal, Permission.READ)
        slot = self._slot_for(switch_id)
        return self._view(slot, self._owned(slot, principal, switch_id), principal)

    def list_switches(
        self, principal: Principal, *, since: datetime | None, window: PageWindow
    ) -> Page[SwitchView]:
        """Your switches since a time, newest first: the return lines of a
        chat reopened after a switch ended (CHAT-MODEL-24). The newest
        ``MAX_LISTED`` at most."""
        require(principal, Permission.READ)
        slot = self._slot()
        rows = self._store.recent(requester_id=principal.user_id, since=since, limit=MAX_LISTED)
        page = page_of(rows, window)
        return Page[SwitchView](
            items=[self._view(slot, slot.get(r.id) or r, principal) for r in page.items],
            total=page.total,
            limit=page.limit,
            offset=page.offset,
        )

    # ---- writes ----------------------------------------------------------------------

    def switch(self, principal: Principal, body: SwitchRequest) -> SwitchView:
        """Load a model for your chats. Answers at once with the switch; its
        phases stream on the events route. Your newer pick replaces a
        waiting or loading one (CHAT-MODEL-10)."""
        require(principal, Permission.READ)
        slot = self._slot()
        spec = self._spec(body.model)
        try:
            rec = slot.request_switch(spec.model, requester_id=principal.user_id)
        except SwitchRefused as exc:
            raise ModelSwitchRefused(exc.code, exc.message) from None
        return self._view(slot, rec, principal)

    def warm(self, principal: Principal, body: SwitchRequest) -> SwitchView | None:
        """Warm a chat's model when it opens, only when the slot is idle
        (CHAT-MODEL-27). Null when skipped."""
        require(principal, Permission.READ)
        slot = self._slot()
        spec = self._spec(body.model)
        rec = slot.warm(spec.model, requester_id=principal.user_id)
        return None if rec is None else self._view(slot, rec, principal)

    def cancel(self, principal: Principal, switch_id: str) -> SwitchView:
        """Cancel your waiting or loading switch (CHAT-MODEL-7)."""
        require(principal, Permission.READ)
        slot = self._slot_for(switch_id)
        rec = self._owned(slot, principal, switch_id)
        if not rec.open and rec.retry_at is None:
            raise ConflictError(f"the switch already ended: {rec.status}")
        slot.cancel(rec.id, requester_id=principal.user_id, admin=self._admin(principal))
        return self._view(slot, rec, principal)

    def retry(self, principal: Principal, switch_id: str) -> SwitchView:
        """Retry now a switch that failed (CHAT-MODEL-12 Retry now)."""
        require(principal, Permission.READ)
        slot = self._slot_for(switch_id)
        rec = self._owned(slot, principal, switch_id)
        if rec.open:
            raise ConflictError("the switch is still running")
        if rec.requester_id != principal.user_id:
            raise NotFoundError(f"no model switch {switch_id!r}")
        try:
            again = slot.request_switch(rec.to_model, requester_id=principal.user_id)
        except SwitchRefused as exc:
            raise ModelSwitchRefused(exc.code, exc.message) from None
        if rec.retry_at is not None:
            slot.cancel(rec.id, requester_id=principal.user_id)
        return self._view(slot, again, principal)

    def admin(self, principal: Principal, body: ModelAdminAction) -> ModelSlotView:
        """An admin action on the slot, written to the audit log (CHAT-MODEL-33, -38)."""
        require(principal, Permission.SETTINGS_MANAGE)
        actor = principal.actor
        cfg = self._cfg
        target: str | None = None
        if body.action in ("lock", "unlock"):
            with self._ctx.state() as state:
                OverrideStore(state).set(
                    "assistant.lock_to_default",
                    body.action == "lock",
                    actor=actor,
                    reason=body.reason,
                )
            self._ctx.invalidate_settings()
            target = cfg.model_name
        else:
            slot = self._slot()
            try:
                if body.action == "load_default":
                    target = cfg.model_name
                    slot.request_switch(target, requester_id=principal.user_id, reason="admin")
                elif body.action == "unload_all":
                    slot.unload_all(requester_id=principal.user_id)
                else:
                    slot.clear_cooldown()
            except SwitchRefused as exc:
                raise ModelSwitchRefused(exc.code, exc.message) from None
        with self._ctx.state() as state:
            AuditLog(state).record(
                actor,
                f"assistant.model.{body.action}",
                "assistant_model",
                target,
                details={"reason": body.reason},
            )
        _log.warning("assistant.model_admin", action=body.action, actor=actor)
        return self.status(principal)

    # ---- the event stream --------------------------------------------------------------

    async def events(self, principal: Principal) -> AsyncIterator[dict[str, Any]]:
        """Every switch phase as it starts, for every open chat (CHAT-MODEL-2):
        ``{"kind": "switch", "switch": SwitchView}`` and a ``keepalive``
        every 15 s. A dropped stream never cancels a switch."""
        require(principal, Permission.READ)
        slot = self._slot()
        sub = slot.subscribe()
        try:
            quiet = 0.0
            yield {"kind": "slot", "slot": self.status(principal).model_dump(mode="json")}
            while True:
                items = sub.drain()
                for item in items:
                    raw = item.get("switch")
                    if raw is None:
                        continue
                    view = self._from_raw(raw, principal)
                    yield {"kind": "switch", "switch": view.model_dump(mode="json")}
                if items:
                    quiet = 0.0
                elif quiet >= _KEEPALIVE_SECONDS:
                    quiet = 0.0
                    yield {"kind": "keepalive"}
                await anyio.sleep(_EVENT_POLL_SECONDS)
                quiet += _EVENT_POLL_SECONDS
        finally:
            sub.close()
