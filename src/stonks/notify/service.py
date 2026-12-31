"""Scoped notification services: what the API routes (step S7) call.

Every function takes the caller's :class:`~stonks.accounts.scope.Scope` and
acts only on that user's rows: push devices, preferences, quiet hours, the
user's webhook and their in-app feed. Someone else's id reads as
:class:`~stonks.accounts.NotFound`, like a missing one. Service scopes
(scheduler, system) have no inbox and are refused. Changes are written to
``audit_log`` without secrets (no endpoints, keys or webhook paths).

Push endpoints are capability URLs the server will POST to, so they must be
``https`` on a known push service (FCM, Mozilla, Apple, Windows): anything
else could turn the delivery worker into a request forger.
"""

from __future__ import annotations

import base64
import binascii
import json
import secrets
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Literal
from urllib.parse import urlsplit

from stonks.accounts import AccountsError, AuditLog, NotFound, Scope
from stonks.calendars.countries import COUNTRY_LABELS
from stonks.calendars.importance import IMPORTANCE_LABELS, IMPORTANCE_LEVELS
from stonks.notify.amounts import hide_for_category
from stonks.notify.base import redact_url
from stonks.notify.channels import channel_defaults, channel_names, offered_channel_names
from stonks.notify.events import CATEGORIES
from stonks.notify.mutes import MuteStore
from stonks.notify.pause import FOREVER, pause_end
from stonks.notify.prefs import (
    EVENT_ALERT_TOPICS,
    EconomicAlertPrefs,
    EconomicAlertPrefStore,
    EventAlertPrefStore,
    Preference,
    PreferenceStore,
    UserNotifySettings,
)
from stonks.notify.settings import OutboxSettings
from stonks.security.netguard import UnsafeAddress, check_public_host
from stonks.store.state import SqliteState
from stonks.store.undo import UNDO_FOR

if TYPE_CHECKING:
    from stonks.signup.mailer import TransactionalMailer

#: Hosts (and their subdomains) of the browser vendors' push services.
PUSH_SERVICE_HOSTS: tuple[str, ...] = (
    "fcm.googleapis.com",  # Chrome, Edge, Opera, Android
    "android.googleapis.com",
    "push.services.mozilla.com",  # Firefox
    "push.apple.com",  # Safari and iOS home-screen apps (web.push.apple.com)
    "notify.windows.com",  # legacy Edge / Windows
)

ENDPOINT_MAX = 2048
USER_AGENT_MAX = 256
WEBHOOK_MAX = 2048
FEED_LIMIT_MAX = 200


@dataclass(frozen=True)
class PushDevice:
    """A registered browser or app, as its owner sees it: no endpoint, no keys."""

    id: str
    endpoint_host: str
    user_agent: str | None
    created_at: str
    last_success_at: str | None
    failure_count: int


@dataclass(frozen=True)
class NotificationPreferences:
    preferences: tuple[Preference, ...]
    quiet_start: str | None
    quiet_end: str | None
    timezone: str
    webhook: str | None  # redacted: scheme and host only
    channels: tuple[str, ...] = field(default_factory=tuple)
    #: ``(channel, default_enabled, fallback)`` for every channel.
    channel_defaults: tuple[tuple[str, bool, bool], ...] = field(default_factory=tuple)
    #: One switch per upcoming-event alert kind, in display order.
    event_alerts: tuple[EventAlertSwitch, ...] = field(default_factory=tuple)
    #: Countries and importance threshold of economic release alerts.
    economic_alerts: EconomicAlertPrefs | None = None
    #: Requests to the webhook carry an HMAC signature (REQ-NOTIF-MAIL-5).
    webhook_signed: bool = False
    #: The signing secret, only in the answer that made it (shown once).
    new_webhook_secret: str | None = None
    #: A confirmed alert address other than the account's, or None
    #: (REQ-NOTIF-MAIL-8).
    alert_email: str | None = None
    #: An alert address that waits for its confirmation link.
    alert_email_pending: str | None = None
    #: Money amounts are masked in what the channels send (REQ-BOOKS-INT-5).
    hide_amounts: bool = False
    #: Alerts that are not high urgency reach the Inbox only until then
    #: (REQ-NOTIF-PREF-10). None when not paused; FOREVER until resumed.
    paused_until: str | None = None
    #: Show the one-time setup card (REQ-NOTIF-PREF-13): no channel reaches
    #: the person yet and they did not skip it.
    show_setup: bool = False
    #: ``(strategy_id, until)`` of every strategy the person muted
    #: (REQ-NOTIF-PREF-2), soonest end first.
    muted_strategies: tuple[tuple[str, str], ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class ChannelHealth:
    """The last good and the last failed delivery on one channel
    (REQ-NOTIF-OPS-4). The reason is plain words: the raw error stays on
    the server for admins."""

    channel: str
    last_sent_at: str | None
    last_failed_at: str | None
    last_failed_reason: str | None


def new_webhook_secret() -> str:
    """A fresh signing secret: ``whsec_`` and 32 random bytes, URL-safe."""
    return "whsec_" + secrets.token_urlsafe(32)


@dataclass(frozen=True)
class EconomicAlertChange:
    """What to change in a person's economic release alerts. ``None``
    leaves a field as it is. ``default_countries`` goes back to the
    countries of the person's portfolios."""

    countries: tuple[str, ...] | None = None
    default_countries: bool = False
    min_importance: str | None = None

    @property
    def empty(self) -> bool:
        return self.countries is None and not self.default_countries and not self.min_importance


#: ``(code, label)`` of every country the console offers.
ECONOMIC_COUNTRY_OPTIONS: tuple[tuple[str, str], ...] = tuple(COUNTRY_LABELS.items())
#: ``(level, label)`` of every importance threshold, lowest first.
IMPORTANCE_OPTIONS: tuple[tuple[str, str], ...] = tuple(
    (level, IMPORTANCE_LABELS[level]) for level in IMPORTANCE_LEVELS
)


@dataclass(frozen=True)
class EventAlertSwitch:
    """Whether a person gets one kind of upcoming-event alert at all."""

    topic: str
    label: str
    enabled: bool


@dataclass(frozen=True)
class FeedItem:
    id: int
    category: str | None
    level: str
    title: str
    message: str
    deep_link: str | None
    created_at: str
    read_at: str | None
    #: The book the row is about, and whether it trades real money (the
    #: PAPER or LIVE stamp, REQ-NOTIF-FEED-7). Both None when about no book.
    portfolio_id: str | None = None
    live: bool | None = None
    #: High urgency: the console announces a new one to screen readers
    #: (REQ-NOTIF-FEED-8).
    urgent: bool = False


def _now() -> datetime:
    return datetime.now(UTC)


def _iso(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat(timespec="seconds")


def _person(state: SqliteState, scope: Scope) -> str:
    """The scope's user id, if it is an active person."""
    if scope.is_service:
        raise AccountsError("service principals have no notifications")
    rows = state.sql(
        "SELECT 1 FROM users WHERE id = ? AND status = 'active' AND kind = 'human'",
        [scope.user_id],
    )
    if not rows:
        raise NotFound("user not found")
    return scope.user_id


def _host_is_public(host: str) -> bool:
    """Save-time host check: no local names, no non-public address in any
    numeric form. Names are checked again, resolved and pinned, on every
    webhook send (``WebhookChannel``); push hosts are also allow-listed."""
    try:
        check_public_host(host)
    except UnsafeAddress:
        return False
    return True


def _check_endpoint(endpoint: str) -> str:
    if not isinstance(endpoint, str) or len(endpoint) > ENDPOINT_MAX:
        raise AccountsError("push endpoint is missing or too long")
    parts = urlsplit(endpoint)
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or not host or parts.username or parts.password:
        raise AccountsError("push endpoint must be an https URL")
    if not _host_is_public(host) or not any(
        host == h or host.endswith("." + h) for h in PUSH_SERVICE_HOSTS
    ):
        raise AccountsError("push endpoint is not a known push service")
    return endpoint


def _decode_b64url(value: str) -> bytes:
    try:
        return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    except (binascii.Error, ValueError, TypeError) as exc:
        raise AccountsError("push keys must be base64url") from exc


def _check_keys(p256dh: str, auth: str) -> None:
    if not isinstance(p256dh, str) or not isinstance(auth, str):
        raise AccountsError("push keys are required")
    point = _decode_b64url(p256dh)
    if len(point) != 65 or point[0] != 4:
        raise AccountsError("p256dh must be an uncompressed P-256 public key")
    if len(_decode_b64url(auth)) != 16:
        raise AccountsError("auth must be 16 bytes")


# ---- devices -------------------------------------------------------------------


def register_push_subscription(
    state: SqliteState,
    scope: Scope,
    *,
    endpoint: str,
    p256dh: str,
    auth: str,
    user_agent: str | None = None,
    settings: OutboxSettings | None = None,
    vapid_key: str | None = None,
    replaces_endpoint: str | None = None,
) -> PushDevice:
    """Store (or refresh) this browser's push subscription for the caller.

    A browser has one subscription per site, so an endpoint already on file
    is updated in place and moves to the caller if someone else registered
    it before (the same browser, signed in as another user). Beyond
    ``max_devices_per_user`` the least recently registered device is retired.

    ``vapid_key`` is the server key the browser subscribed with
    (REQ-NOTIF-PUSH-13). ``replaces_endpoint`` is the caller's earlier
    subscription of this browser, made with an older key: it is retired as
    ``replaced``.
    """
    user_id = _person(state, scope)
    _check_endpoint(endpoint)
    _check_keys(p256dh, auth)
    limit = (settings or OutboxSettings()).max_devices_per_user
    agent = user_agent[:USER_AGENT_MAX] if user_agent else None
    now = _iso(_now())
    host = urlsplit(endpoint).hostname or ""
    audit = AuditLog(state)
    with state.transaction():
        rows = state.sql(
            "SELECT id, user_id FROM push_subscriptions WHERE endpoint = ?", [endpoint]
        )
        if rows:
            sub_id, previous = rows[0]["id"], rows[0]["user_id"]
            state.execute(
                "UPDATE push_subscriptions SET user_id = ?, p256dh = ?, auth = ?, user_agent = ?,"
                " created_at = ?, failure_count = 0, first_failure_at = NULL,"
                " last_failure_at = NULL, revoked_at = NULL, revoked_reason = NULL,"
                " vapid_key = ? WHERE id = ?",
                [user_id, p256dh, auth, agent, now, vapid_key, sub_id],
            )
            if previous != user_id:
                audit.record(
                    scope.actor,
                    "notify.push.move",
                    "push_subscription",
                    sub_id,
                    details={"from_user": previous, "host": host},
                )
        else:
            sub_id = f"psh_{uuid.uuid4().hex[:16]}"
            state.execute(
                "INSERT INTO push_subscriptions (id, user_id, endpoint, p256dh, auth, user_agent,"
                " created_at, vapid_key) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                [sub_id, user_id, endpoint, p256dh, auth, agent, now, vapid_key],
            )
        if replaces_endpoint and replaces_endpoint != endpoint:
            state.execute(
                "UPDATE push_subscriptions SET revoked_at = ?, revoked_reason = 'replaced'"
                " WHERE endpoint = ? AND user_id = ? AND revoked_at IS NULL",
                [now, replaces_endpoint, user_id],
            )
        active = state.sql(
            "SELECT id FROM push_subscriptions WHERE user_id = ? AND revoked_at IS NULL"
            " ORDER BY created_at DESC, rowid DESC",
            [user_id],
        )
        for extra in active[limit:]:
            state.execute(
                "UPDATE push_subscriptions SET revoked_at = ?, revoked_reason = 'replaced'"
                " WHERE id = ?",
                [now, extra["id"]],
            )
        audit.record(
            scope.actor,
            "notify.push.register",
            "push_subscription",
            sub_id,
            details={"host": host},
        )
    return _device(state, user_id, sub_id)


def register_browser_subscription(
    state: SqliteState,
    scope: Scope,
    subscription: Mapping[str, Any],
    *,
    user_agent: str | None = None,
    settings: OutboxSettings | None = None,
) -> PushDevice:
    """:func:`register_push_subscription` from the browser's
    ``PushSubscription.toJSON()`` (``{endpoint, keys: {p256dh, auth}}``), the
    body of ``POST /api/push/subscriptions``."""
    if not isinstance(subscription, Mapping):
        raise AccountsError("expected a push subscription object")
    keys = subscription.get("keys")
    if not isinstance(keys, Mapping):
        raise AccountsError("push subscription has no keys")
    return register_push_subscription(
        state,
        scope,
        endpoint=subscription.get("endpoint"),  # type: ignore[arg-type]
        p256dh=keys.get("p256dh"),  # type: ignore[arg-type]
        auth=keys.get("auth"),  # type: ignore[arg-type]
        user_agent=user_agent,
        settings=settings,
    )


#: Why the server (not the person) turned a device off: push said the
#: subscription is gone, or deliveries kept failing (REQ-NOTIF-PUSH-11).
SERVER_REVOKED = ("gone", "failures")


@dataclass(frozen=True)
class PushStanding:
    """Where this browser's subscription stands, for the console's visit
    check: ``live``, ``revoked`` (with why) or ``unknown`` (not on file for
    the caller). ``resubscribe``: the server turned it off, so the console
    offers a one-tap re-subscribe."""

    state: Literal["live", "revoked", "unknown"]
    reason: str | None = None

    @property
    def resubscribe(self) -> bool:
        return self.state == "revoked" and self.reason in SERVER_REVOKED


def push_subscription_standing(state: SqliteState, scope: Scope, endpoint: str) -> PushStanding:
    """``POST /api/push/subscriptions/status``. Another person's endpoint
    reads as unknown."""
    user_id = _person(state, scope)
    rows = state.sql(
        "SELECT revoked_at, revoked_reason FROM push_subscriptions"
        " WHERE endpoint = ? AND user_id = ?",
        [endpoint, user_id],
    )
    if not rows:
        return PushStanding("unknown")
    if rows[0]["revoked_at"] is None:
        return PushStanding("live")
    return PushStanding("revoked", rows[0]["revoked_reason"])


def remove_push_subscription_by_endpoint(state: SqliteState, scope: Scope, endpoint: str) -> None:
    """``DELETE /api/push/subscriptions`` (the browser knows its endpoint,
    not our id). Another user's endpoint reads as not found."""
    user_id = _person(state, scope)
    rows = state.sql(
        "SELECT id FROM push_subscriptions WHERE endpoint = ? AND user_id = ?"
        " AND revoked_at IS NULL",
        [endpoint, user_id],
    )
    if not rows:
        raise NotFound("push subscription not found")
    remove_push_subscription(state, scope, rows[0]["id"])


def remove_push_subscription(state: SqliteState, scope: Scope, subscription_id: str) -> None:
    user_id = _person(state, scope)
    with state.transaction():
        changed = state.execute(
            "UPDATE push_subscriptions SET revoked_at = ?, revoked_reason = 'user'"
            " WHERE id = ? AND user_id = ? AND revoked_at IS NULL",
            [_iso(_now()), subscription_id, user_id],
        ).rowcount
        if not changed:
            raise NotFound("push subscription not found")
        AuditLog(state).record(
            scope.actor, "notify.push.remove", "push_subscription", subscription_id
        )


def restore_push_subscription(state: SqliteState, scope: Scope, subscription_id: str) -> PushDevice:
    """Turn a device back on that its owner removed a moment ago (Undo,
    REQ-UX-SAFE-9). A device that push itself turned off stays off."""
    user_id = _person(state, scope)
    since = _iso(_now() - UNDO_FOR)
    with state.transaction():
        changed = state.execute(
            "UPDATE push_subscriptions SET revoked_at = NULL, revoked_reason = NULL"
            " WHERE id = ? AND user_id = ? AND revoked_reason = 'user' AND revoked_at > ?",
            [subscription_id, user_id, since],
        ).rowcount
        if not changed:
            raise NotFound("push subscription not found")
        AuditLog(state).record(
            scope.actor, "notify.push.restore", "push_subscription", subscription_id
        )
        return _device(state, user_id, subscription_id)


def list_push_subscriptions(state: SqliteState, scope: Scope) -> list[PushDevice]:
    user_id = _person(state, scope)
    rows = state.sql(
        "SELECT * FROM push_subscriptions WHERE user_id = ? AND revoked_at IS NULL"
        " ORDER BY created_at, rowid",
        [user_id],
    )
    return [_to_device(r) for r in rows]


def _device(state: SqliteState, user_id: str, sub_id: str) -> PushDevice:
    rows = state.sql(
        "SELECT * FROM push_subscriptions WHERE id = ? AND user_id = ?", [sub_id, user_id]
    )
    return _to_device(rows[0])


def _to_device(r) -> PushDevice:
    return PushDevice(
        id=r["id"],
        endpoint_host=urlsplit(r["endpoint"]).hostname or "",
        user_agent=r["user_agent"],
        created_at=r["created_at"],
        last_success_at=r["last_success_at"],
        failure_count=int(r["failure_count"]),
    )


# ---- preferences -----------------------------------------------------------------


def get_preferences(state: SqliteState, scope: Scope) -> NotificationPreferences:
    user_id = _person(state, scope)
    store = PreferenceStore(state)
    s = store.settings(user_id)
    offered = offered_channel_names()
    now = _now()
    paused = s.paused_at(now)
    return NotificationPreferences(
        preferences=tuple(store.list(user_id)),
        quiet_start=s.quiet_start,
        quiet_end=s.quiet_end,
        timezone=s.timezone,
        webhook=redact_url(s.webhook_url) if s.webhook_url else None,
        channels=tuple(offered),
        channel_defaults=tuple(
            (name, enabled, fallback)
            for name, (enabled, fallback) in channel_defaults().items()
            if name in offered
        ),
        event_alerts=tuple(
            EventAlertSwitch(topic, EVENT_ALERT_TOPICS[topic], enabled)
            for topic, enabled in EventAlertPrefStore(state).switches(user_id).items()
        ),
        economic_alerts=EconomicAlertPrefStore(state).get(user_id),
        webhook_signed=bool(s.webhook_url) and store.webhook_signed(user_id),
        alert_email=s.alert_email,
        alert_email_pending=s.alert_email_pending,
        hide_amounts=s.hide_amounts,
        paused_until=_iso(paused) if paused is not None else None,
        show_setup=_needs_setup(state, s),
        muted_strategies=tuple(
            (r["strategy_id"], r["until"])
            for r in state.sql(
                "SELECT strategy_id, until FROM notification_mutes"
                " WHERE user_id = ? AND until > ? ORDER BY until, strategy_id",
                [user_id, _iso(now)],
            )
        ),
    )


def _needs_setup(state: SqliteState, s: UserNotifySettings) -> bool:
    """Whether the first-time setup card shows (REQ-NOTIF-PREF-13): the
    person did not skip it and no outside channel reaches them yet (no push
    device, no Telegram chat, no webhook, no alert address and no email
    switch they turned on)."""
    if s.setup_dismissed_at or s.webhook_url or s.alert_email or s.alert_email_pending:
        return False
    uid = s.user_id
    checks = (
        "SELECT 1 FROM push_subscriptions WHERE user_id = ? AND revoked_at IS NULL LIMIT 1",
        "SELECT 1 FROM telegram_links WHERE user_id = ? LIMIT 1",
        "SELECT 1 FROM notification_prefs WHERE user_id = ? AND channel = 'email'"
        " AND enabled = 1 LIMIT 1",
    )
    return not any(state.sql(sql, [uid]) for sql in checks)


def set_pause(state: SqliteState, scope: Scope, choice: str | None) -> NotificationPreferences:
    """Pause alerts that are not high urgency (``1h``, ``8h``, ``next_open``
    or ``until_resumed``), or resume with ``None`` (REQ-NOTIF-PREF-10)."""
    user_id = _person(state, scope)
    now = _now()
    try:
        until = pause_end(choice, now) if choice is not None else None
    except ValueError as exc:
        raise AccountsError(str(exc)) from exc
    with state.transaction():
        PreferenceStore(state).set_pause(user_id, until, now=now)
        AuditLog(state).record(
            scope.actor,
            "notify.pause" if until else "notify.resume",
            "user",
            user_id,
            details={"choice": choice, "until": _iso(until) if until else None},
        )
    return get_preferences(state, scope)


def dismiss_setup(state: SqliteState, scope: Scope) -> NotificationPreferences:
    """Skip the first-time setup card for good (REQ-NOTIF-PREF-13)."""
    user_id = _person(state, scope)
    PreferenceStore(state).dismiss_setup(user_id, now=_now())
    return get_preferences(state, scope)


def set_strategy_mute(
    state: SqliteState, scope: Scope, strategy_id: str, *, muted: bool
) -> NotificationPreferences:
    """Mute one strategy's alerts on every outside channel until the person
    unmutes it, or unmute it (REQ-NOTIF-PREF-2). The Inbox still gets them,
    and high urgency still goes out."""
    user_id = _person(state, scope)
    if not state.sql("SELECT 1 FROM strategies WHERE id = ?", [strategy_id]):
        raise NotFound(f"no strategy {strategy_id!r}")
    now = _now()
    mutes = MuteStore(state)
    with state.transaction():
        if muted:
            mutes.mute(user_id, strategy_id, until=FOREVER, now=now)
        else:
            mutes.unmute(user_id, strategy_id)
        AuditLog(state).record(
            scope.actor,
            "notify.strategy.mute" if muted else "notify.strategy.unmute",
            "strategy",
            strategy_id,
            details={"user_id": user_id},
        )
    return get_preferences(state, scope)


#: Words in a channel's error, and what they mean in plain words.
_PLAIN_REASONS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("not configured",), "This server is not set up to send this way."),
    (("target removed",), "The device or chat was removed."),
    (("too old",), "It waited too long and was no longer worth sending."),
    (
        ("http 404", "http 410", "gone", "blocked", "chat not found"),
        "The device or chat no longer accepts messages.",
    ),
    (("http 401", "http 403", "auth", "unauthor", "forbidden"), "The service refused the message."),
    (("http 429", "rate limit", "too many"), "The service asked Stonks to slow down."),
    (
        ("timeout", "timed out", "connect", "unreachable", "dns", "network"),
        "Stonks could not reach the service.",
    ),
    (("http 5",), "The service had a problem on its side."),
)


def plain_reason(error: str | None) -> str:
    """A channel's raw error in plain words, never the raw text."""
    text = (error or "").lower()
    for words, plain in _PLAIN_REASONS:
        if any(w in text for w in words):
            return plain
    return "The service did not accept the message."


def channel_health(state: SqliteState, scope: Scope) -> list[ChannelHealth]:
    """Per channel the caller has used: the last delivery that went and the
    last that failed, with a plain reason (REQ-NOTIF-OPS-4)."""
    user_id = _person(state, scope)
    rows = state.sql(
        "SELECT channel,"
        " MAX(CASE WHEN status = 'sent' THEN COALESCE(sent_at, updated_at) END) AS last_sent_at,"
        " MAX(CASE WHEN status IN ('failed', 'dead') THEN updated_at END) AS last_failed_at"
        " FROM notification_deliveries WHERE user_id = ? AND channel <> 'log'"
        " GROUP BY channel ORDER BY channel",
        [user_id],
    )
    out: list[ChannelHealth] = []
    for r in rows:
        reason = None
        if r["last_failed_at"]:
            [err] = state.sql(
                "SELECT last_error FROM notification_deliveries WHERE user_id = ? AND channel = ?"
                " AND status IN ('failed', 'dead') ORDER BY updated_at DESC, id DESC LIMIT 1",
                [user_id, r["channel"]],
            )
            reason = plain_reason(err["last_error"])
        out.append(ChannelHealth(r["channel"], r["last_sent_at"], r["last_failed_at"], reason))
    return out


def update_preferences(
    state: SqliteState,
    scope: Scope,
    preferences: Iterable[Preference],
    *,
    event_alerts: Mapping[str, bool] | None = None,
    economic: EconomicAlertChange | None = None,
) -> NotificationPreferences:
    """Channel switches per category (and strategy), the per-kind event
    alert switches, and the countries and importance threshold of economic
    release alerts. Only what is given changes."""
    user_id = _person(state, scope)
    prefs = list(preferences)
    switches = dict(event_alerts or {})
    economic = economic if economic is not None and not economic.empty else None
    for topic in switches:
        if topic not in EVENT_ALERT_TOPICS:
            raise AccountsError(
                f"unknown event alert kind {topic!r}; choose from {list(EVENT_ALERT_TOPICS)}"
            )
    known = set(channel_names())
    for p in prefs:
        if p.channel not in known:
            raise AccountsError(f"unknown channel {p.channel!r}")
        if p.strategy_id is not None and not state.sql(
            "SELECT 1 FROM strategies WHERE id = ?", [p.strategy_id]
        ):
            raise AccountsError(f"unknown strategy {p.strategy_id!r}")
    with state.transaction():
        now = _now()
        PreferenceStore(state).set(user_id, prefs, now=now)
        EventAlertPrefStore(state).set(user_id, switches, now=now)
        if economic is not None:
            try:
                EconomicAlertPrefStore(state).set(
                    user_id,
                    countries=economic.countries,
                    default_countries=economic.default_countries,
                    min_importance=economic.min_importance,
                    now=now,
                )
            except ValueError as exc:
                raise AccountsError(str(exc)) from exc
        details: dict[str, Any] = {
            "changes": [[p.category, p.strategy_id, p.channel, p.enabled] for p in prefs]
        }
        if switches:
            details["event_alerts"] = switches
        if economic is not None:
            details["economic_alerts"] = {
                "countries": list(economic.countries) if economic.countries else None,
                "default_countries": economic.default_countries,
                "min_importance": economic.min_importance,
            }
        AuditLog(state).record(scope.actor, "notify.prefs.update", "user", user_id, details=details)
    return get_preferences(state, scope)


def set_quiet_hours(
    state: SqliteState, scope: Scope, start: str | None, end: str | None
) -> NotificationPreferences:
    """Quiet hours as ``HH:MM`` in the user's time zone; both None clears them."""
    user_id = _person(state, scope)
    with state.transaction():
        try:
            PreferenceStore(state).set_quiet_hours(user_id, start, end, now=_now())
        except ValueError as exc:
            raise AccountsError(str(exc)) from exc
        AuditLog(state).record(
            scope.actor,
            "notify.quiet_hours",
            "user",
            user_id,
            details={"start": start, "end": end},
        )
    return get_preferences(state, scope)


def set_hide_amounts(state: SqliteState, scope: Scope, hidden: bool) -> NotificationPreferences:
    """Mask money amounts in what web push, Telegram, email and the webhook
    send to this person (REQ-BOOKS-INT-5). Turning it on also masks what is
    still queued, such as messages held by quiet hours."""
    user_id = _person(state, scope)
    with state.transaction():
        PreferenceStore(state).set_hide_amounts(user_id, hidden, now=_now())
        if hidden:
            _mask_queued(state, user_id)
        AuditLog(state).record(
            scope.actor, "notify.hide_amounts", "user", user_id, details={"hidden": hidden}
        )
    return get_preferences(state, scope)


def _mask_queued(state: SqliteState, user_id: str) -> None:
    for r in state.sql(
        "SELECT id, category, title, body FROM notification_outbox WHERE user_id = ? AND id IN"
        " (SELECT notification_id FROM notification_deliveries WHERE user_id = ?"
        " AND status IN ('pending', 'deferred', 'failed', 'sending'))",
        [user_id, user_id],
    ):
        state.execute(
            "UPDATE notification_outbox SET title = ?, body = ? WHERE id = ?",
            [
                hide_for_category(r["title"], r["category"]),
                hide_for_category(r["body"], r["category"]),
                r["id"],
            ],
        )


def set_webhook(state: SqliteState, scope: Scope, url: str | None) -> NotificationPreferences:
    """The user's own webhook (a secret: stored, never shown or logged in
    full). Setting one makes a new signing secret, returned once in
    ``new_webhook_secret``; removing it removes the secret."""
    user_id = _person(state, scope)
    if url is not None:
        parts = urlsplit(url) if isinstance(url, str) else None
        if (
            parts is None
            or len(url) > WEBHOOK_MAX
            or parts.scheme != "https"
            or not parts.hostname
            or not _host_is_public(parts.hostname)
        ):
            raise AccountsError("webhook must be a public https URL")
    secret = new_webhook_secret() if url else None
    with state.transaction():
        PreferenceStore(state).set_webhook(user_id, url, now=_now(), secret=secret)
        AuditLog(state).record(
            scope.actor,
            "notify.webhook",
            "user",
            user_id,
            details={"webhook": redact_url(url) if url else None},
        )
    return replace(get_preferences(state, scope), new_webhook_secret=secret)


def set_alert_email(
    state: SqliteState, scope: Scope, address: str, mailer: TransactionalMailer
) -> NotificationPreferences:
    """Send alert emails to ``address`` once someone confirms it from the
    link mailed there (REQ-NOTIF-MAIL-8). The account's own address takes
    effect at once."""
    from stonks.notify.alert_email import AlertEmailAddresses

    user_id = _person(state, scope)
    AlertEmailAddresses(state, mailer).request(user_id, address, actor=scope.actor)
    return get_preferences(state, scope)


def clear_alert_email(state: SqliteState, scope: Scope) -> NotificationPreferences:
    """Alert emails go to the account address again."""
    from stonks.notify.alert_email import AlertEmailAddresses

    user_id = _person(state, scope)
    AlertEmailAddresses(state).clear(user_id, actor=scope.actor)
    return get_preferences(state, scope)


def confirm_alert_email(state: SqliteState, token: str, *, ip: str | None = None) -> None:
    """Spend an alert address link (no session needed)."""
    from stonks.notify.alert_email import AlertEmailAddresses

    AlertEmailAddresses(state).confirm(token, ip=ip)


def rotate_webhook_secret(state: SqliteState, scope: Scope) -> str:
    """A new signing secret for the caller's webhook, returned once. The
    old one stops working at once."""
    user_id = _person(state, scope)
    store = PreferenceStore(state)
    if not store.settings(user_id).webhook_url:
        raise AccountsError("set a webhook first")
    secret = new_webhook_secret()
    with state.transaction():
        store.set_webhook_secret(user_id, secret, now=_now())
        AuditLog(state).record(scope.actor, "notify.webhook_secret", "user", user_id)
    return secret


# ---- feed ------------------------------------------------------------------------


def list_notifications(
    state: SqliteState,
    scope: Scope,
    *,
    unread_only: bool = False,
    limit: int = 50,
    before_id: int | None = None,
    categories: Iterable[str] | None = None,
) -> list[FeedItem]:
    """The caller's in-app feed, newest first; page with ``before_id``.
    ``categories`` keeps only rows of those categories (REQ-NOTIF-FEED-6)."""
    user_id = _person(state, scope)
    if not 1 <= limit <= FEED_LIMIT_MAX:
        raise AccountsError(f"limit must be 1-{FEED_LIMIT_MAX}")
    sql = "SELECT * FROM alerts WHERE user_id = ? AND cleared_at IS NULL"
    params: list = [user_id]
    if unread_only:
        sql += " AND read_at IS NULL"
    if before_id is not None:
        sql += " AND id < ?"
        params.append(before_id)
    wanted = sorted(set(categories or ()))
    if wanted:
        unknown = [c for c in wanted if c not in CATEGORIES]
        if unknown:
            raise AccountsError(f"unknown category {unknown[0]!r}; choose from {list(CATEGORIES)}")
        sql += f" AND category IN ({', '.join('?' for _ in wanted)})"
        params.extend(wanted)
    rows = state.sql(sql + " ORDER BY id DESC LIMIT ?", [*params, limit])
    return [_feed_item(r) for r in rows]


def get_notification(state: SqliteState, scope: Scope, notification_id: int) -> FeedItem | None:
    """One of the caller's own notifications, a cleared one too; None for
    anyone else's."""
    if notification_id > 2**63 - 1:  # larger than any SQLite id
        return None
    rows = state.sql(
        "SELECT * FROM alerts WHERE id = ? AND user_id = ?",
        [notification_id, _person(state, scope)],
    )
    return _feed_item(rows[0]) if rows else None


def _feed_item(r) -> FeedItem:
    try:
        about = json.loads(r["context_json"] or "{}")
    except ValueError:
        about = {}
    if not isinstance(about, dict):
        about = {}
    link = about.get("deep_link")
    portfolio_id = about.get("portfolio_id")
    live = about.get("live")
    urgency = about.get("urgency")
    # Rows written before the urgency was kept: an error reads as urgent.
    urgent = urgency == "high" if isinstance(urgency, str) else r["level"] == "error"
    return FeedItem(
        id=int(r["id"]),
        category=r["category"],
        level=r["level"],
        title=r["title"],
        message=r["message"],
        deep_link=link if isinstance(link, str) else None,
        created_at=r["created_at"],
        read_at=r["read_at"],
        portfolio_id=portfolio_id if isinstance(portfolio_id, str) else None,
        live=live if isinstance(live, bool) else None,
        urgent=urgent,
    )


def mark_read(state: SqliteState, scope: Scope, ids: Iterable[int] | None = None) -> int:
    """Mark the caller's notifications read (all of them when ``ids`` is None).
    Ids that aren't the caller's are ignored. Returns how many changed."""
    user_id = _person(state, scope)
    now = _iso(_now())
    if ids is None:
        return state.execute(
            "UPDATE alerts SET read_at = ? WHERE user_id = ? AND read_at IS NULL", [now, user_id]
        ).rowcount
    wanted = sorted({int(i) for i in ids})
    if not wanted:
        return 0
    marks = ", ".join("?" for _ in wanted)
    return state.execute(
        f"UPDATE alerts SET read_at = ? WHERE user_id = ? AND read_at IS NULL AND id IN ({marks})",
        [now, user_id, *wanted],
    ).rowcount


def unread_count(state: SqliteState, scope: Scope) -> int:
    user_id = _person(state, scope)
    rows = state.sql(
        "SELECT COUNT(*) FROM alerts WHERE user_id = ? AND read_at IS NULL AND cleared_at IS NULL",
        [user_id],
    )
    return int(rows[0][0])


def clear_feed(state: SqliteState, scope: Scope) -> int:
    """Hide every notification in the caller's feed (owner decision NOTIF2).
    The rows stay for the audit trail until retention prunes them; the
    audit log records the clear. Returns how many were cleared."""
    user_id = _person(state, scope)
    now = _iso(_now())
    with state.transaction():
        cleared = state.execute(
            "UPDATE alerts SET cleared_at = ?, read_at = COALESCE(read_at, ?)"
            " WHERE user_id = ? AND cleared_at IS NULL",
            [now, now, user_id],
        ).rowcount
        if cleared:
            AuditLog(state).record(
                scope.actor, "notify.feed.clear", "user", user_id, details={"cleared": cleared}
            )
    return int(cleared or 0)
