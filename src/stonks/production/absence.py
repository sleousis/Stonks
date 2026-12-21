"""A trader away from their own real money (REQ-OPS-ABS-5, Owner OPS13, S10).

A person who has not signed in for ``[production.health] trader_away_days``
(14) while a portfolio they own stands at a real-money stage gets a high
alert, and a reminder every 7 days while they stay away. Only that person
hears of it: no admin copy, nothing on the health report.

Nobody's absence, an admin's included, stops or limits anyone's trading.
This module only sends a message. It opens no halt and holds no order.

Present means a sign-in (``users.last_login_at``) or use of a fully
signed-in console session (``sessions.last_seen_at`` with the second
factor done). An API token is not a person, so it does not count. A person
who never signed in counts from the day the account was made. A disabled
or deleted account is left out: it cannot sign in to act on the alert.

:func:`alert_away_traders` runs with every trusted health run
(:func:`stonks.production.halts.run_health`). A failure is logged, never
raised.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from stonks.config import HealthConfig
from stonks.logging import get_logger
from stonks.production.live.stages import REAL_MONEY, stages_enabled
from stonks.store.state import SqliteState

_log = get_logger("stonks.production.absence")

#: A reminder goes out every this many days while the person stays away.
REMIND_EVERY_DAYS = 7


@dataclass(frozen=True)
class AwayTrader:
    user_id: str
    #: Whole days since the person was last there.
    days: int
    #: When they were last there, the anchor of the alert's dedupe key.
    last_seen: datetime
    #: Their own portfolios at a real-money stage, as (id, name).
    portfolios: tuple[tuple[str, str], ...]


def _parse(value: object) -> datetime | None:
    if not value:
        return None
    try:
        when = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return when if when.tzinfo else when.replace(tzinfo=UTC)


def away_traders(state: SqliteState, config: HealthConfig, now: datetime) -> list[AwayTrader]:
    """Everyone away at least ``config.trader_away_days`` whose own active
    portfolio trades real money, in user id order."""
    if not stages_enabled(state):
        return []
    marks = ", ".join("?" * len(REAL_MONEY))
    rows = state.sql(
        "SELECT u.id AS user_id, u.last_login_at, u.created_at, p.id AS pid, p.name"
        " FROM portfolios p JOIN users u ON u.id = p.owner_id"
        f" WHERE p.status = 'active' AND p.live_stage IN ({marks})"
        " AND u.status = 'active' AND u.kind = 'human'"
        " ORDER BY u.id, p.name, p.id",
        sorted(REAL_MONEY),
    )
    if not rows:
        return []
    owners: dict[str, dict[str, Any]] = {}
    for row in rows:
        entry = owners.setdefault(
            row["user_id"],
            {"seen": [row["last_login_at"], row["created_at"]], "portfolios": []},
        )
        entry["portfolios"].append((str(row["pid"]), str(row["name"])))
    deleted = _deleted(state, list(owners))
    away: list[AwayTrader] = []
    for user_id, entry in owners.items():
        if user_id in deleted:
            continue
        seen = [_parse(v) for v in (*entry["seen"], _session_seen(state, user_id))]
        last = max((t for t in seen if t is not None), default=None)
        if last is None:
            continue
        days = (now - last).days
        if days >= config.trader_away_days:
            away.append(AwayTrader(user_id, days, last, tuple(entry["portfolios"])))
    return away


def _deleted(state: SqliteState, user_ids: list[str]) -> set[str]:
    columns = {str(r["name"]) for r in state.sql("PRAGMA table_info(users)")}
    if "deleted_at" not in columns or not user_ids:
        return set()
    marks = ", ".join("?" * len(user_ids))
    rows = state.sql(
        f"SELECT id FROM users WHERE id IN ({marks}) AND deleted_at IS NOT NULL", user_ids
    )
    return {str(r["id"]) for r in rows}


def _session_seen(state: SqliteState, user_id: str) -> str | None:
    rows = state.sql(
        "SELECT MAX(last_seen_at) AS seen FROM sessions"
        " WHERE user_id = ? AND mfa_verified_at IS NOT NULL",
        [user_id],
    )
    return rows[0]["seen"] if rows else None


def _event(away: AwayTrader, config: HealthConfig) -> Any:
    from stonks.notify.events import Audience, Event, name_some

    names = name_some([name for _, name in away.portfolios])
    one = len(away.portfolios) == 1
    trades, keeps = ("trades", "It keeps") if one else ("trade", "They keep")
    # One alert when the absence starts, then one each week it lasts.
    week = (away.days - config.trader_away_days) // REMIND_EVERY_DAYS
    single = away.portfolios[0][0] if one else None
    return Event(
        category="risk",
        level="warning",
        urgency="high",
        title="You have been away from real money",
        body=(
            f"You have not signed in for {away.days} days while {names} {trades}"
            f" real money. {keeps} trading. Sign in to check {'it' if one else 'them'}."
        ),
        audience=Audience.users(away.user_id),
        deep_link=f"/profile/live/{single}" if single else None,
        portfolio_id=single,
        dedupe_key=f"trader_away:{away.user_id}:{away.last_seen.isoformat()}:{week}",
        live=True,
    )


def _publish(state: SqliteState, event: Any) -> None:
    from stonks.notify.router import configured_router

    configured_router(state).publish(event)


def alert_away_traders(
    state: SqliteState,
    config: HealthConfig,
    now: datetime,
    publish: Callable[[SqliteState, Any], None] | None = None,
) -> int:
    """Alert each away trader about their own absence. Returns how many
    alerts were offered (the router drops one already sent). Never raises."""
    try:
        away = away_traders(state, config, now)
    except Exception as exc:
        _log.error("absence.check_failed", error=str(exc))
        return 0
    send = publish or _publish
    sent = 0
    for person in away:
        try:
            send(state, _event(person, config))
            sent += 1
        except Exception as exc:
            _log.error("absence.alert_failed", user_id=person.user_id, error=str(exc))
    if away:
        _log.info("absence.checked", away=len(away))
    return sent
