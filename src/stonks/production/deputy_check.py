"""The ``deputy`` health check (REQ-OPS-ABS-1).

While any portfolio trades real money, one person besides the owner must be
able to stop it. The check warns when nobody holds the deputy role, when no
deputy has a second factor yet, and when none signed in for
``[production.health] deputy_sign_in_days``. It never names the person: the
report is read by everyone who is signed in. It never opens the operational
halt.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from stonks.config import HealthConfig
from stonks.production.health import HealthCheck
from stonks.production.live.real_money import real_money_portfolios
from stonks.store.state import SqliteState

_NAME = "deputy"


def deputy_check(
    state: SqliteState, settings: Any, config: HealthConfig, now: datetime
) -> HealthCheck:
    if not real_money_portfolios(state, settings):
        return HealthCheck(_NAME, True, "no portfolio trades real money, so no deputy is needed")
    rows = state.sql(
        "SELECT mfa_enrolled_at, last_login_at FROM users WHERE is_deputy = 1"
        " AND kind = 'human' AND status = 'active' AND deleted_at IS NULL"
        " AND approval IS NOT 'pending'"
    )
    if not rows:
        return _warn("nobody", "real money trades and no deputy is named to stop it")
    ready = [r["last_login_at"] for r in rows if r["mfa_enrolled_at"] and r["last_login_at"]]
    if not ready:
        return _warn("not ready", "the deputy has not signed in with a second factor yet")
    last = max(_parse(text) for text in ready)
    days = (now - last).days
    limit = config.deputy_sign_in_days
    if now - last >= timedelta(days=limit):
        return _warn("away", f"the deputy last signed in {days} days ago (limit {limit})")
    return HealthCheck(_NAME, True, f"a deputy is named and signed in {days} days ago")


def _warn(key: str, detail: str) -> HealthCheck:
    return HealthCheck(_NAME, False, detail, warning=True, alert_key=key)


def _parse(text: str) -> datetime:
    at = datetime.fromisoformat(text)
    return at if at.tzinfo is not None else at.replace(tzinfo=UTC)
