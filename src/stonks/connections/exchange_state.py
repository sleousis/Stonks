"""What a person sees of their crypto exchange connection
(REQ-LEAD-COIN-7 to -9): the company behind it, what the key was last found
to allow, whether the EU register still lists the company, and whether
Stonks holds orders because of either.

This only reads what the checks stored. An old reading is not a stop by
itself: Stonks reads both again before the next order, and holds buys when
that reading fails.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any, Literal

from stonks.connections.base import KeyOutcome
from stonks.connections.key_checks import confirmed_at, last_check, order_stop
from stonks.connections.settings import ConnectionsConfig
from stonks.execution.brokers.crypto.profiles.registry import exchange_profiles
from stonks.execution.brokers.crypto.register import (
    RegisterOutcome,
    buy_stop,
    check_register,
    is_fresh,
    last_reading,
)
from stonks.store.state import SqliteState

Stopped = Literal["none", "buys", "all"]
_ANY: tuple[RegisterOutcome, ...] = ("listed", "left", "unread")


@dataclass(frozen=True)
class ExchangeState:
    legal_entity: str
    home_state: str
    keys_url: str
    #: The newest reading of the key, also one with no answer.
    key_outcome: KeyOutcome | None
    key_checked_at: datetime | None
    #: The permissions to take off the key, in the exchange's own words.
    remove: tuple[str, ...]
    #: The exchange cannot be asked, and the trader has not confirmed yet.
    needs_confirmation: bool
    #: The permission to add, so deposits, withdrawals and coins bought
    #: outside Stonks are read, in the exchange's own words. ``None``: the
    #: key has it (REQ-LEAD-COIN-17).
    history_permission: str | None
    confirmed_at: datetime | None
    register_outcome: RegisterOutcome | None
    register_checked_at: datetime | None
    #: The date of the register file itself.
    register_date: date | None
    #: ``buys``: sells still go out. ``all``: no new order goes out.
    stopped: Stopped
    reasons: tuple[str, ...]


def exchange_state(
    state: SqliteState,
    config: ConnectionsConfig,
    connection_id: str,
    provider: str,
    now: datetime,
) -> ExchangeState | None:
    """``None`` for a connection that is no crypto exchange."""
    profile_cls = exchange_profiles().get(provider)
    if profile_cls is None:
        return None
    profile, crypto = profile_cls(), config.crypto
    newest = last_check(state, connection_id)
    answered = last_check(state, connection_id, answered=True)
    confirmed = confirmed_at(state, connection_id)
    reasons: list[str] = []
    stopped: Stopped = "none"

    age = timedelta(hours=crypto.key_check_max_age_hours)
    key_stop = order_stop(state, connection_id, profile.display_name, now, age)
    tried = newest is not None and newest.outcome == "unanswered"
    if key_stop is not None and (key_stop.every_order or tried):
        stopped = "all" if key_stop.every_order else "buys"
        reasons.append(key_stop.reason)

    reading = last_reading(state, profile.name, outcomes=_ANY)
    register_stop = buy_stop(state, profile, crypto, now)
    if register_stop is not None and reading is not None and reading.outcome != "listed":
        stopped = "all" if stopped == "all" else "buys"
        reasons.append(register_stop)
    known = last_reading(state, profile.name)
    return ExchangeState(
        legal_entity=profile.entity.legal_name,
        home_state=profile.entity.home_state,
        keys_url=profile.keys_url,
        key_outcome=newest.outcome if newest is not None else None,
        key_checked_at=newest.checked_at if newest is not None else None,
        remove=answered.remove if answered is not None else (),
        history_permission=(
            profile.movements_permission
            if answered is not None and profile.movements_missing(answered.permissions)
            else None
        ),
        needs_confirmation=not profile.reports_permissions and confirmed is None,
        confirmed_at=confirmed,
        register_outcome=reading.outcome if reading is not None else None,
        register_checked_at=reading.checked_at if reading is not None else None,
        register_date=known.register_date if known is not None else None,
        stopped=stopped,
        reasons=tuple(reasons),
    )


def refresh_register(
    state: SqliteState,
    config: ConnectionsConfig,
    provider: str,
    now: datetime,
    *,
    transport: Any = None,
) -> None:
    """Read the EU register again when the last reading is more than a day
    old. Nothing happens for a provider that is no crypto exchange."""
    profile_cls = exchange_profiles().get(provider)
    if profile_cls is None:
        return
    if not is_fresh(last_reading(state, provider), now, config.crypto):
        check_register(state, [profile_cls()], config.crypto, now, transport=transport)
