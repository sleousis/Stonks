"""Health checks on the outside channels this install can send on
(REQ-NOTIF-OPS-6), for :func:`~stonks.production.health.check_health`.

- ``notification_channel_push``: the VAPID keys are set and form a pair.
- ``notification_channel_email``: an SMTP server and sender are set.
- ``notification_channel_telegram``: a bot token is set and Telegram has not
  refused it (REQ-NOTIF-TG-14).
- ``notification_push_old_key``: push devices still subscribed with an
  older VAPID key (REQ-NOTIF-PUSH-13). Each moves on its next visit.

A missing channel is a warning, never an error: an install may run on the
in-app feed alone. Details name settings and counts, never a secret.
"""

from __future__ import annotations

from stonks.core.progress import counted
from stonks.notify.settings import NotifySettings
from stonks.production.health import HealthCheck
from stonks.store.state import SqliteState
from stonks.telegram.settings import TOKEN_ENV, bot_token
from stonks.telegram.token_state import token_refused


def notify_channel_checks(state: SqliteState, notify: NotifySettings) -> list[HealthCheck]:
    from stonks.notify.webpush import vapid_public_key

    checks: list[HealthCheck] = []
    push = vapid_public_key(notify) if notify.webpush.configured else None
    if push is not None:
        checks.append(HealthCheck(name="notification_channel_push", ok=True, detail="keys set"))
    else:
        detail = (
            "keys set but not usable: check that they are a pair and the subject starts"
            " with mailto: or https://"
            if notify.webpush.configured
            else "no keys: set STONKS_VAPID_PUBLIC_KEY, STONKS_VAPID_PRIVATE_KEY and"
            " STONKS_VAPID_SUBJECT"
        )
        checks.append(
            HealthCheck(name="notification_channel_push", ok=False, warning=True, detail=detail)
        )
    if notify.smtp.configured:
        checks.append(
            HealthCheck(name="notification_channel_email", ok=True, detail="mail server set")
        )
    else:
        checks.append(
            HealthCheck(
                name="notification_channel_email",
                ok=False,
                warning=True,
                detail="no mail server: set STONKS_SMTP_HOST and STONKS_SMTP_FROM",
            )
        )
    checks.append(_telegram(state))
    if push is not None:
        checks.append(_old_key(state, push))
    return checks


def _telegram(state: SqliteState) -> HealthCheck:
    name = "notification_channel_telegram"
    if bot_token() is None:
        return HealthCheck(
            name=name, ok=False, warning=True, detail=f"no bot token: set {TOKEN_ENV}"
        )
    if token_refused(state):
        return HealthCheck(
            name=name,
            ok=False,
            warning=True,
            detail=f"Telegram refused the bot token: set a working one in {TOKEN_ENV}",
        )
    return HealthCheck(name=name, ok=True, detail="bot token set")


def _old_key(state: SqliteState, public_key: str | None) -> HealthCheck:
    rows = state.sql(
        "SELECT COUNT(*) AS n FROM push_subscriptions WHERE revoked_at IS NULL"
        " AND vapid_key IS NOT NULL AND vapid_key != ?",
        [public_key or ""],
    )
    n = int(rows[0]["n"])
    if n == 0:
        detail = "none"
    else:
        detail = f"{counted(n, 'device')} on an old push key, each moves on its next visit"
    return HealthCheck(name="notification_push_old_key", ok=n == 0, warning=True, detail=detail)
