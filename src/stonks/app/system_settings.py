"""SystemSettingsService — the system settings an admin edits in the console
(complexity audit F61), over :mod:`stonks.config_overrides`.

Reads list every editable key with its effective value, the TOML value and
who changed it. A change is validated against the whole settings model
before it is stored, writes an ``audit_log`` row, and takes effect on the
next run of the blocks that read settings per run (``applies``). Secrets
are never in the catalog.

Two guards keep real money safe (owner decision ACCT8, REQ-ACCT-SET-6):

- the whole risk layer (:data:`RISK_MASTER`) is never turned off from the
  console or the API: a change or reset that would leave it off is refused
  for a principal (403); only the TOML config or the shell turn it off;
- loosening a circuit breaker limit (a higher loss limit, a limit turned
  off, no cooldown) through the API needs the typed words
  :data:`LOOSEN_PHRASE`, and any loosening sends a high alert to every
  admin.
"""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import BaseModel, Field, StringConstraints

from stonks.accounts import Scope
from stonks.app.context import AppContext
from stonks.app.errors import NotFoundError, ValidationError
from stonks.app.serialize import UtcText
from stonks.auth.errors import PermissionDenied
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal
from stonks.config_overrides import (
    Applies,
    EditableSetting,
    Group,
    NotEditable,
    OverrideRow,
    OverrideStore,
    apply_override,
    apply_overrides,
    editable_settings,
    find_setting,
    read_value,
)
from stonks.core.clock import SYSTEM_CLOCK
from stonks.logging import get_logger

_log = get_logger("stonks.app.system_settings")

#: The caller: a :class:`Principal` (API) or the shell's service
#: :class:`Scope` (``stonks settings``, the operator is an admin).
Who = Principal | Scope

Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=500)]

#: The switch of the whole risk layer: never turned off from the API.
RISK_MASTER = "production.risk.enabled"
#: The switch of the intraday engine.
ENGINE_SWITCH = "engine.enabled"
#: The circuit breaker limits a loosening of which needs the typed words.
BREAKER_PREFIX = "production.risk.rules.circuit_breaker."
#: What an admin types to loosen a circuit breaker through the API.
LOOSEN_PHRASE = "LOOSEN THE BREAKER"


class SystemSettingView(BaseModel):
    key: str = Field(
        description="Dotted path in the config, e.g. production.risk.max_weight_per_ticker."
    )
    group: Group
    label: str
    help: str
    applies: Applies = Field(
        description="next_run: the next trading run or job uses it. restart: the scheduler "
        "picks it up when it restarts."
    )
    value: Any = Field(description="The value in effect now.")
    default: Any = Field(description="The value from the TOML config and environment.")
    overridden: bool
    updated_at: UtcText | None = None
    updated_by: str | None = None
    reason: str | None = None
    problem: str | None = Field(
        default=None,
        description="Set when the stored override no longer validates and is skipped.",
    )
    choices: list[str] | None = Field(
        default=None,
        description="The allowed values for a choice field (null: free input). For "
        "production.universe, the ids of the stored universes; a ticker list is also accepted.",
    )


#: Closed choices per key (the universe's come from the lake).
_CHOICES: dict[str, list[str]] = {
    "production.model_books": ["all", "shadow"],
    "production.risk.rules.circuit_breaker.cooldown": ["rest_of_month", "none"],
    "notify.min_level": ["info", "warning", "error"],
    "assistant.thinking_default": ["off", "on"],
    "sources.eodhd.licence": ["personal", "commercial"],
}


class SystemSettingsView(BaseModel):
    items: list[SystemSettingView]
    licence_warning: list[str] = Field(
        default_factory=list,
        description="REQ-DATA-GOV-4: the data sources, in words, recorded as a personal "
        "licence, which covers one person, while more than one person has an account or "
        "sign-up is not closed and people reach the install from the internet. "
        "Empty: no warning.",
    )


class SystemSettingChange(BaseModel):
    value: Any = Field(description="The new value; null turns an optional limit off.")
    reason: Reason = Field(description="Why, kept in the audit log.")
    confirmation: str | None = Field(
        default=None,
        max_length=64,
        description=f"Exactly {LOOSEN_PHRASE!r} when the change loosens a circuit breaker.",
    )


class SystemSettingReset(BaseModel):
    reason: Reason
    confirmation: str | None = Field(
        default=None,
        max_length=64,
        description=f"Exactly {LOOSEN_PHRASE!r} when the reset loosens a circuit breaker.",
    )


class SystemSettingsService:
    def __init__(self, context: AppContext) -> None:
        self._ctx = context

    def list(self, principal: Who) -> SystemSettingsView:
        _actor(principal, Permission.SETTINGS_READ)
        base = self._ctx.base_settings
        with self._ctx.state() as state:
            rows = {r.key: r for r in OverrideStore(state).rows()}
        effective, problems = apply_overrides(base, {k: r.value for k, r in rows.items()})
        choices = {
            **_CHOICES,
            "production.universe": self._universe_ids(),
        }
        return SystemSettingsView(
            items=[
                _view(
                    entry, base, effective, rows.get(entry.key), problems.get(entry.key)
                ).model_copy(update={"choices": choices.get(entry.key)})
                for entry in editable_settings(base)
            ],
            licence_warning=self._licence_warning(effective),
        )

    def _licence_warning(self, effective: Any) -> list[str]:
        """REQ-DATA-GOV-4 (LEAD25): a personal data plan covers one person.
        Never fails the page."""
        from stonks.ingest.data_plan import (
            active_people,
            licence_warning,
            plan_licences,
            reachable_from_internet,
        )

        try:
            with self._ctx.state() as state:
                reachable = reachable_from_internet(state, SYSTEM_CLOCK.now())
                people = active_people(state)
        except Exception as exc:
            _log.warning("system_settings.reach_unknown", error=str(exc))
            return []
        return licence_warning(
            effective.accounts.signup.mode,
            plan_licences(effective),
            reachable=reachable,
            people=people,
        )

    def _universe_ids(self) -> list[str]:
        """The stored universes a trading universe can name."""
        from stonks.universes import UniverseStore

        try:
            with self._ctx.lake() as lake:
                return sorted(d.id for d in UniverseStore(lake).list())
        except Exception:  # a busy or missing lake: free input only
            return []

    def get(self, principal: Who, key: str) -> SystemSettingView:
        found = next((s for s in self.list(principal).items if s.key == key), None)
        if found is None:
            raise NotFoundError(f"{key!r} is not an editable setting")
        return found

    def change(self, principal: Who, key: str, body: SystemSettingChange) -> SystemSettingView:
        """Validate ``body.value`` for ``key`` on top of the other overrides,
        then store it with an audit row."""
        actor = _actor(principal, Permission.SETTINGS_MANAGE)
        base = self._ctx.base_settings
        if find_setting(base, key) is None:
            raise NotFoundError(f"{key!r} is not an editable setting")
        with self._ctx.state() as state:
            store = OverrideStore(state)
            others = {k: v for k, v in store.values().items() if k != key}
            current, _ = apply_overrides(base, others)
            try:
                after = apply_override(current, key, body.value)
            except NotEditable:
                raise NotFoundError(f"{key!r} is not an editable setting") from None
            except ValueError as exc:
                raise ValidationError(f"{key}: {_first_error(exc)}") from None
            before = self._effective(store)
            loosened = _guard(principal, key, before, after, body.confirmation)
            _check_engine_books(state, key, after)
            store.set(
                key,
                body.value,
                actor=actor,
                reason=body.reason,
                before=read_value(before, key),
            )
        self._ctx.invalidate_settings()
        if loosened:
            self._alert(actor, key, before, after, body.reason)
        return self.get(principal, key)

    def reset(self, principal: Who, key: str, body: SystemSettingReset) -> SystemSettingView:
        """Drop the override of ``key``: the TOML value applies again."""
        actor = _actor(principal, Permission.SETTINGS_MANAGE)
        base = self._ctx.base_settings
        if find_setting(base, key) is None:
            raise NotFoundError(f"{key!r} is not an editable setting")
        with self._ctx.state() as state:
            store = OverrideStore(state)
            before = self._effective(store)
            others = {k: v for k, v in store.values().items() if k != key}
            after, _ = apply_overrides(base, others)
            loosened = _guard(principal, key, before, after, body.confirmation)
            _check_engine_books(state, key, after)
            store.reset(key, actor=actor, reason=body.reason)
        self._ctx.invalidate_settings()
        if loosened:
            self._alert(actor, key, before, after, body.reason)
        return self.get(principal, key)

    def _effective(self, store: OverrideStore) -> Any:
        return apply_overrides(self._ctx.base_settings, store.values())[0]

    def _alert(self, actor: str, key: str, before: Any, after: Any, reason: str) -> None:
        """A high alert to every admin: a circuit breaker was loosened. A
        failed send is logged, never raised: the change is stored."""
        from stonks.notify.events import Audience, Event
        from stonks.notify.router import configured_router

        name = key.removeprefix(BREAKER_PREFIX)
        event = Event(
            category="risk",
            level="error",
            urgency="high",
            title="Circuit breaker loosened",
            body=(
                f"{actor} changed {name} from {_shown(read_value(before, key))} to "
                f"{_shown(read_value(after, key))}. Reason: {reason}"
            ),
            audience=Audience.admins(),
            deep_link="/settings?tab=system",
        )
        try:
            with self._ctx.state() as state:
                configured_router(state).publish(event)
        except Exception as exc:
            _log.error("settings.breaker_alert_failed", key=key, error=str(exc))


def _guard(who: Who, key: str, before: Any, after: Any, confirmation: str | None) -> bool:
    """Refuse what the API may not do; return whether a breaker loosens."""
    api = isinstance(who, Principal)
    if api and read_value(after, RISK_MASTER) is False:
        raise PermissionDenied(
            "the risk layer can be turned off only in the TOML config or the shell "
            "(stonks settings), never from the console or the API"
        )
    if not key.startswith(BREAKER_PREFIX):
        return False
    loosened = _looser(read_value(before, key), read_value(after, key))
    if loosened and api and (confirmation or "").strip() != LOOSEN_PHRASE:
        raise ValidationError(f"this loosens the circuit breaker: type {LOOSEN_PHRASE!r}")
    return loosened


def _check_engine_books(state: Any, key: str, after: Any) -> None:
    """Turning the intraday engine on is refused while it would refuse its
    own books, such as a margin account under the pattern day trader
    threshold (REQ-ADV-ENGINE-12)."""
    if key != ENGINE_SWITCH or not after.engine.enabled:
        return
    from stonks.engine.book_checks import config_problem

    if problem := config_problem(after, state):
        raise ValidationError(f"The intraday engine stays off. {problem}")


def _looser(old: Any, new: Any) -> bool:
    """A breaker value that lets more through: a limit turned off or raised,
    the cooldown dropped."""
    if old == new:
        return False
    if isinstance(old, str) or isinstance(new, str):  # the cooldown
        return new == "none"
    if old is None:
        return False
    return new is None or float(new) > float(old)


def _shown(value: Any) -> str:
    return "off" if value is None else str(value)


def _actor(who: Who, permission: Permission) -> str:
    """The audit actor, once ``who`` may use ``permission``."""
    if isinstance(who, Principal):
        require(who, permission)
        return who.actor
    if not who.is_service:
        raise PermissionDenied(f"{permission.value} is not allowed for this caller")
    return who.actor


def _view(
    entry: EditableSetting,
    base: Any,
    effective: Any,
    row: OverrideRow | None,
    problem: str | None,
) -> SystemSettingView:
    return SystemSettingView(
        key=entry.key,
        group=entry.group,
        label=entry.label,
        help=entry.help,
        applies=entry.applies,
        value=read_value(effective, entry.key),
        default=read_value(base, entry.key),
        overridden=row is not None and problem is None,
        updated_at=row.updated_at if row else None,
        updated_by=row.updated_by if row else None,
        reason=row.reason if row else None,
        problem=problem,
    )


def _first_error(exc: ValueError) -> str:
    from pydantic import ValidationError as PydanticError

    if isinstance(exc, PydanticError):
        found = exc.errors()
        if found:
            return str(found[0].get("msg", exc))
    return str(exc).splitlines()[0]
