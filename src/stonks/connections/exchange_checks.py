"""The ``exchange_checks`` job: what must stay true of every crypto
exchange connection (REQ-LEAD-COIN-7, -9).

Every six hours it reads the EU register of crypto firms once, and asks each
exchange what the connected keys may do. Findings stop orders by
themselves: the trader reads the same rows. The job tells people:

- a key that can move money out: a high urgency alert to its owner.
- an exchange that left the register: a high urgency alert to everyone
  connected to it, because new buys there have stopped.
- a register or a key nobody could read for a day: the same people hear
  that buys wait.

One alert a day for each problem while it lasts.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

from stonks.accounts.scope import Scope
from stonks.connections.base import ConnectionsError
from stonks.connections.key_checks import last_check, order_stop
from stonks.connections.registry import enabled_provider
from stonks.connections.service import ConnectionService
from stonks.connections.settings import ConnectionsConfig
from stonks.core.clock import SYSTEM_CLOCK, Clock
from stonks.execution.brokers.crypto.profiles.base import ExchangeProfile
from stonks.execution.brokers.crypto.profiles.registry import exchange_profiles
from stonks.execution.brokers.crypto.register import buy_stop, check_register, last_reading
from stonks.logging import get_logger
from stonks.notify.events import Audience, Event
from stonks.security import SecretBox
from stonks.store.state import SqliteState

_log = get_logger("stonks.connections.exchange_checks")

Publish = Callable[[Event], Any]


def run_exchange_checks(
    state: SqliteState,
    config: ConnectionsConfig,
    *,
    clock: Clock = SYSTEM_CLOCK,
    box: SecretBox | None = None,
    transports: Mapping[str, Any] | None = None,
    register_transport: Any = None,
    publish: Publish | None = None,
) -> dict[str, Any]:
    """One pass. ``{"skipped": reason}`` while no exchange is connected."""
    profiles = exchange_profiles()
    rows = [
        r
        for r in state.sql(
            "SELECT c.id, c.provider, c.user_id FROM broker_connections c"
            " JOIN users u ON u.id = c.user_id"
            " WHERE c.status <> 'pending' AND u.status = 'active' ORDER BY c.id"
        )
        if r["provider"] in profiles and config.is_enabled(r["provider"])
    ]
    if not rows:
        return {"skipped": True, "reason": "no_exchange_connected"}
    now = clock.now()
    send = publish or _publisher(state)
    service = ConnectionService(
        state, config, box=box, clock=lambda: now, transports=dict(transports or {})
    )
    connected = sorted({r["provider"] for r in rows})
    used = [profiles[name]() for name in connected]
    register = check_register(state, used, config.crypto, now, transport=register_transport)
    for profile in used:
        people = tuple(sorted({r["user_id"] for r in rows if r["provider"] == profile.name}))
        _tell_register(state, profile, config, now, people, send)
    keys: dict[str, str] = {}
    for row in rows:
        keys[row["id"]] = _check_key(state, service, config, row, now, send)
    return {"register": register, "keys": keys}


def _check_key(
    state: SqliteState,
    service: ConnectionService,
    config: ConnectionsConfig,
    row: Any,
    now: datetime,
    send: Publish,
) -> str:
    connection_id = row["id"]
    try:
        name = enabled_provider(config, row["provider"]).display_name
        reading = service.check_key(Scope.service("exchange_checks"), connection_id)
    except ConnectionsError as exc:
        _log.warning("exchange_checks.key_unread", connection_id=connection_id, error=str(exc))
        return "unanswered"
    outcome = reading.outcome if reading is not None else "unanswered"
    age = timedelta(hours=config.crypto.key_check_max_age_hours)
    stop = order_stop(state, connection_id, name, now, age)
    check = last_check(state, connection_id, answered=True)
    if stop is None or (check is not None and check.outcome == "undocumented"):
        return outcome  # nothing held, or the console already asks the trader
    if stop.every_order:
        title = f"Your {name} key can withdraw"
        body = f"Stonks sends no new orders to {name}. Take withdrawal off the key, then check it."
    else:
        title = f"{name} key not checked for a day"
        body = f"Stonks sends no new buys to {name} until it can check the key. Sells still go out."
    send(
        Event(
            category="risk",
            level="critical" if stop.every_order else "warning",
            urgency="high" if stop.every_order else "normal",
            title=title,
            body=body,
            audience=Audience.users(row["user_id"]),
            dedupe_key=f"exchange_key:{connection_id}:{now.astimezone(UTC):%Y-%m-%d}",
            deep_link=f"/connections/{connection_id}",
        )
    )
    return outcome


def _tell_register(
    state: SqliteState,
    profile: ExchangeProfile,
    config: ConnectionsConfig,
    now: datetime,
    people: tuple[str, ...],
    send: Publish,
) -> None:
    if buy_stop(state, profile, config.crypto, now) is None:
        return
    check = last_reading(state, profile.name)
    left = check is not None and check.outcome == "left"
    name = profile.display_name
    if left:
        body = (
            f"{profile.entity.legal_name} is no longer in the EU register of crypto firms."
            f" New buys at {name} have stopped. Sells still go out."
        )
    else:
        body = f"New buys at {name} wait until the EU register can be read. Sells still go out."
    send(
        Event(
            category="risk",
            level="critical" if left else "warning",
            urgency="high" if left else "normal",
            title=f"No new buys at {name}",
            body=body,
            audience=Audience.users(*people),
            dedupe_key=f"exchange_register:{profile.name}:{now.astimezone(UTC):%Y-%m-%d}",
            deep_link="/connections",
        )
    )


def _publisher(state: SqliteState) -> Publish:
    from stonks.notify.router import configured_router

    router = configured_router(state)

    def publish(event: Event) -> None:
        try:
            router.publish(event)
        except Exception as exc:  # the stop holds with or without the message
            _log.error("exchange_checks.alert_failed", error=str(exc))

    return publish
