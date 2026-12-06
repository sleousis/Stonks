"""Notifications: web push, the Telegram bot and email. Never a person,
a chat or an address."""

from __future__ import annotations

from datetime import datetime

from stonks.app.status_board.probes._common import delivery_result, recent_deliveries
from stonks.app.status_board.registry import ProbeEnv, ProbeResult, status_probe


def _channel(env: ProbeEnv, channel: str) -> ProbeResult:
    cfg = env.config
    with env.services.context.state() as state:
        found = recent_deliveries(
            state,
            channel,
            now=env.now,
            window_hours=cfg.delivery_window_hours,
            pending_minutes=cfg.delivery_pending_minutes,
        )
    return ProbeResult(*delivery_result(found, degraded_at=cfg.delivery_degraded_fraction))


@status_probe("push", name="Web push", group="notifications", order=50)
def push(env: ProbeEnv) -> ProbeResult:
    if not env.services.notifications.settings.webpush.configured:
        return ProbeResult("off", "Web push is not set up.")
    return _channel(env, "webpush")


@status_probe("telegram", name="Telegram bot", group="notifications", order=51)
def telegram(env: ProbeEnv) -> ProbeResult:
    """The hosted bot's last good poll, then its recent sends."""
    from stonks.telegram.settings import bot_configured

    service = env.services.telegram
    if not service.config.enabled or not bot_configured():
        return ProbeResult("off", "The Telegram bot is not set up.")
    if not service.polling:
        return ProbeResult("down", "The Telegram bot is not running.")
    polled: datetime | None = service.last_poll_at
    if polled is None:
        return ProbeResult("unknown", "The Telegram bot has not reached Telegram yet.")
    quiet = max(0.0, (env.now - polled).total_seconds())
    cfg = env.config
    if quiet > cfg.telegram_down_minutes * 60:
        return ProbeResult("down", "The Telegram bot cannot reach Telegram.")
    if quiet > cfg.telegram_late_minutes * 60:
        return ProbeResult("degraded", "The Telegram bot is slow to reach Telegram.")
    return _channel(env, "telegram")


@status_probe("email", name="Email", group="notifications", order=52)
def email(env: ProbeEnv) -> ProbeResult:
    if not env.services.notifications.settings.smtp.configured:
        return ProbeResult("off", "Email is not set up.")
    return _channel(env, "email")
