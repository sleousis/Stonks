"""Every producer of a notification, in one list (REQ-NOTIF-ROUTE-16).

One row per module and category: what it tells, the levels and urgencies
it publishes at, who hears it and the shape of its dedupe key. The page
``docs/notifications.md`` shows this list, written by
``python -m tools.notify_tables``, and that tool reads every module under
``src/stonks`` for the ``Event(...)`` it builds. A module that publishes
and has no row here, or publishes a category, level, urgency or audience
its row does not name, fails ``tests/unit/test_notify_tables.py``.

Urgency ``default`` means the producer names none and the event takes its
category's default (:func:`stonks.notify.events.default_urgency`). A
``high`` event about a paper portfolio goes out ``normal``
(REQ-NOTIF-TRADE-10).
"""

from __future__ import annotations

from dataclasses import dataclass

from stonks.notify.events import CATEGORIES


@dataclass(frozen=True)
class Producer:
    #: Path under ``src/stonks``.
    module: str
    #: What it tells, in a few words.
    what: str
    categories: tuple[str, ...]
    levels: tuple[str, ...]
    #: ``low``, ``normal``, ``high`` or ``default``.
    urgencies: tuple[str, ...]
    #: ``users``, ``owner``, ``admins`` or ``subscribers``.
    audiences: tuple[str, ...]
    #: The dedupe key's pattern, or ``none``.
    dedupe: str


def _p(
    module: str,
    what: str,
    category: str | tuple[str, ...],
    levels: str | tuple[str, ...],
    urgencies: str | tuple[str, ...],
    audiences: str | tuple[str, ...],
    dedupe: str,
) -> Producer:
    def many(value: str | tuple[str, ...]) -> tuple[str, ...]:
        return (value,) if isinstance(value, str) else value

    return Producer(
        module,
        what,
        many(category),
        many(levels),
        many(urgencies),
        many(audiences),
        dedupe,
    )


PRODUCERS: tuple[Producer, ...] = (
    _p(
        "access_alerts/watch.py",
        "unusual sign-in or access pattern",
        "system",
        "warning",
        "high",
        "admins",
        "`access:{signal}:{hour}`",
    ),
    _p(
        "accounts/data_export.py",
        "your data export is ready",
        "system",
        "info",
        "default",
        "users",
        "none",
    ),
    _p(
        "accounts/retirement.py",
        "a retired strategy needs your choice",
        "order",
        "warning",
        "default",
        "users",
        "`retirement_choice:{id}:{ask or reminder}`",
    ),
    _p(
        "app/assistant.py",
        "the assistant's model is down",
        "system",
        "warning",
        "default",
        "admins",
        "`assistant-model:{key}:{day}`",
    ),
    _p(
        "app/briefings.py",
        "the morning briefing",
        "briefing",
        "info",
        "default",
        "users",
        "`briefing:{kind}:{day}`",
    ),
    _p(
        "app/briefings.py",
        "the briefing model is down",
        "system",
        "warning",
        "default",
        "admins",
        "`briefing_model_down:{day}`",
    ),
    _p(
        "app/deploys.py",
        "automatic updates of the app",
        "deploy",
        ("info", "warning", "error"),
        ("default", "high"),
        "admins",
        "`deploy:{deploy id}:{kind}`",
    ),
    _p(
        "app/housekeeping.py",
        "an API token expires soon",
        "system",
        "info",
        "default",
        "users",
        "`token_expiry:{token id}`",
    ),
    _p(
        "app/lab_stalls.py",
        "a lab job stalled",
        "system",
        "warning",
        "default",
        ("users", "admins"),
        "`lab_stall:{job id}`",
    ),
    _p(
        "app/notifications.py",
        "the test notification",
        "system",
        "info",
        "high",
        "users",
        "`test_notification:{minute}`",
    ),
    _p(
        "app/pnl_agreement.py",
        "two P&L figures disagree",
        "system",
        "warning",
        "default",
        "admins",
        "`pnl_agreement:{portfolio}:{day}`",
    ),
    _p(
        "app/services.py",
        "jobs stopped on low app memory",
        "system",
        "error",
        "high",
        "admins",
        "none",
    ),
    _p(
        "app/system_settings.py",
        "a circuit breaker was loosened",
        "risk",
        "error",
        "high",
        "admins",
        "none",
    ),
    _p(
        "auth/notices.py",
        "account security notices",
        "system",
        "warning",
        "high",
        "users",
        "none",
    ),
    _p(
        "calendars/alerts.py",
        "earnings, dividends and economic releases",
        "event_alert",
        "info",
        "low",
        "users",
        "`event:{kind}:{ticker}:{date}[:{event id}]`",
    ),
    _p(
        "engine/crash_guard.py",
        "the intraday engine crashed too often",
        "risk",
        "error",
        "default",
        "admins",
        "`engine-crash-limit:{minute}`",
    ),
    _p(
        "engine/order_words.py",
        "an intraday order was rejected",
        "order",
        "warning",
        "high",
        "owner",
        "`engine-rejected:{portfolio}:{day}:{ticker}:{side}`",
    ),
    _p(
        "notify/__main__.py",
        "a test sent from the shell",
        "system",
        "info",
        ("high", "normal"),
        "users",
        "none",
    ),
    _p(
        "notify/bridge.py",
        "operations alerts (health, ticks, jobs)",
        "system",
        ("info", "warning", "error"),
        "default",
        "admins",
        "`ops:{key}`",
    ),
    _p(
        "notify/digest.py",
        "the daily summary of a category",
        CATEGORIES,
        "info",
        "normal",
        "users",
        "none",
    ),
    _p(
        "notify/router.py",
        "a strategy signal",
        "signal",
        "info",
        ("default", "low", "normal", "high"),
        "subscribers",
        "`signal:{strategy}:{ticker}:{kind}:{as of}`",
    ),
    _p(
        "ops/restored_tokens.py",
        "your API tokens after a restore",
        "system",
        "info",
        "default",
        "users",
        "`restore:{backup id}:{time}`",
    ),
    _p(
        "options/live/notices.py",
        "option orders and option events",
        ("order", "risk"),
        "warning",
        ("normal", "high"),
        "owner",
        "`option_ticket:{portfolio}:{key}:{status}`, `option_event:{order}`",
    ),
    _p(
        "options/live/run.py",
        "an options check on a live book",
        "risk",
        ("warning", "error"),
        "high",
        "owner",
        "`options:{key}:{portfolio}:{as of}`",
    ),
    _p(
        "platform_alerts/service.py",
        "platform alerts and when they clear",
        "system",
        ("info", "warning"),
        "default",
        "admins",
        "`platform:{alert}`, `platform:backup_late:{time}`",
    ),
    _p(
        "price_alerts/evaluate.py",
        "a price alert fired",
        "price_alert",
        "info",
        "default",
        "users",
        "`price:{rule}:{ticker}:{observed at}`",
    ),
    _p(
        "production/auto_pause.py",
        "auto trading paused",
        "risk",
        "error",
        "high",
        "owner",
        "`auto_paused:{portfolio}:{reason}:{as of}`",
    ),
    _p(
        "production/broker_health.py",
        "the broker is back, or asks to sign in again",
        "system",
        "info",
        ("default", "normal"),
        ("owner", "admins"),
        "`gateway_up:{broker}:{day}:{who}`, `ibkr_reauth:{week}:{who}`",
    ),
    _p(
        "production/broker_health.py",
        "the broker is down, or orders fill poorly",
        "risk",
        ("error", "warning"),
        ("high", "normal"),
        ("owner", "admins"),
        "`gateway_down:{broker}:{day}:{who}`, `order_efficiency:{status}:{broker}:{day}:{who}`",
    ),
    _p(
        "production/controls_review.py",
        "the quarterly controls review is due",
        "system",
        "warning",
        "default",
        "admins",
        "`controls_review:{quarter}`",
    ),
    _p(
        "production/fill_alerts.py",
        "an order filled on real money",
        "fill",
        "info",
        "normal",
        "owner",
        "`fill:{client order id}`",
    ),
    _p(
        "production/halts.py",
        "trading halted",
        "risk",
        "error",
        ("default", "high", "normal"),
        ("owner", "users", "admins"),
        "`halt:{halt id}`",
    ),
    _p(
        "production/live/alerts.py",
        "a live stage moved, or trading costs run high",
        "risk",
        ("info", "warning"),
        ("normal", "high"),
        ("owner", "admins"),
        "`live_stage:{change id}`, `tca_gap:{portfolio}:{count}`",
    ),
    _p(
        "production/live/checks.py",
        "broker and ledger disagree",
        "risk",
        ("error", "warning"),
        ("high", "normal"),
        "owner",
        "`reconcile_outage:{portfolio}:{day}`, `reconcile_warn:{portfolio}:{kind}:{day}`",
    ),
    _p(
        "production/live/gates.py",
        "the weekly live stage report",
        "risk",
        "warning",
        "normal",
        "owner",
        "`live_week:{portfolio}:{week}`",
    ),
    _p(
        "production/live/margin.py",
        "margin is low",
        "risk",
        ("warning", "error"),
        ("normal", "high"),
        "owner",
        "`margin:{portfolio}:{level}:{day}`",
    ),
    _p(
        "production/new_strategy_watch.py",
        "a new strategy's first fill",
        "fill",
        "info",
        "normal",
        ("users", "admins"),
        "`fill:{client order id}`",
    ),
    _p(
        "production/new_strategy_watch.py",
        "a new strategy broke a watch rule",
        "risk",
        "warning",
        "normal",
        ("users", "admins"),
        "`watch_rule:{day}:{strategy hash}:{digest}`",
    ),
    _p(
        "production/quit_rule.py",
        "a strategy met its quit rule",
        "risk",
        "error",
        "default",
        "admins",
        "`quit_rule:{strategy}`",
    ),
    _p(
        "production/risk_metrics.py",
        "a risk limit was breached",
        "risk",
        "warning",
        "default",
        "owner",
        "`{kind}:{portfolio}:{strategy}:{as of}`",
    ),
    _p(
        "production/submit.py",
        "prices gapped before the open",
        "risk",
        "warning",
        "high",
        "owner",
        "`preopen_gap:{portfolio}:{day}`",
    ),
    _p(
        "production/tick.py",
        "orders rejected, waiting, unreconciled or deferred",
        ("order", "system"),
        "warning",
        ("default", "normal", "high"),
        "owner",
        "`rejected:{portfolio}:{tick}`, `tickets:{portfolio}:{batch}`, ...",
    ),
    _p(
        "registry/reviews.py",
        "a strategy review is due",
        "system",
        "warning",
        "default",
        "admins",
        "`strategy_review:{strategy}:{date}`",
    ),
    _p(
        "retention/rules/dormant.py",
        "a dormant account will be closed",
        "system",
        "warning",
        "default",
        "users",
        "`retention:dormant:{user}`",
    ),
    _p(
        "screener/alerts.py",
        "a saved screen found new names",
        "screen_alert",
        "info",
        "default",
        "users",
        "`screen:{screen}:{as of}`",
    ),
    _p(
        "signup/service.py",
        "sign-ups for admins, and sign-up notices",
        "system",
        ("info", "warning"),
        ("low", "normal", "high"),
        ("admins", "users"),
        "`signup:new:{user}`, `signup:approval:{user}`, `signup:surge:{day}`, ...",
    ),
    _p(
        "slo/job.py",
        "the service level budget",
        "system",
        ("warning", "info"),
        "default",
        "admins",
        "`slo:spent:{level}:{quarter}`, `slo:weekly:{week}`",
    ),
)
