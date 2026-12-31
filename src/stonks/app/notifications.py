"""NotificationsAppService: the transport-facing view of
:mod:`stonks.notify.service` (Web Push devices, preferences, quiet hours,
the user's webhook and the in-app feed).

Thin on purpose: each call opens a state connection and runs the scoped
notify function. Push endpoints and keys, and the webhook URL, go in and
never come back out (devices show the push-service host only; the webhook
shows scheme and host).
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr

from stonks.accounts import AccountsError, NotFound, Scope
from stonks.app.context import AppContext
from stonks.app.errors import NotFoundError, RateLimitedError, ValidationError
from stonks.app.serialize import UtcDatetime
from stonks.calendars.importance import Importance
from stonks.notify import digest, history, resend
from stonks.notify import service as notify
from stonks.notify.channels import build_channels
from stonks.notify.events import Audience, Category, Event
from stonks.notify.pause import PauseChoice
from stonks.notify.prefs import EconomicAlertPrefs, Preference
from stonks.notify.router import NotificationRouter
from stonks.notify.service import ENDPOINT_MAX, FEED_LIMIT_MAX, USER_AGENT_MAX, WEBHOOK_MAX
from stonks.notify.settings import NotifySettings
from stonks.notify.unsubscribe import UnsubscribeLinks, unsubscribe_email
from stonks.notify.webpush import vapid_public_key
from stonks.store.state import SqliteState

# ---- request models ---------------------------------------------------------------


class PushKeys(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)

    p256dh: str = Field(min_length=1, max_length=256)
    auth: str = Field(min_length=1, max_length=64)


class PushSubscriptionRequest(BaseModel):
    """The browser's ``PushSubscription.toJSON()`` plus its user agent."""

    model_config = ConfigDict(hide_input_in_errors=True)

    endpoint: str = Field(min_length=1, max_length=ENDPOINT_MAX)
    keys: PushKeys
    expirationTime: float | None = None  # the browser's field name
    user_agent: str | None = Field(default=None, max_length=USER_AGENT_MAX)
    replaces_endpoint: str | None = Field(
        default=None,
        max_length=ENDPOINT_MAX,
        description="This browser's earlier subscription, made with an older server key."
        " It is retired (REQ-NOTIF-PUSH-13).",
    )


class PushUnsubscribeRequest(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)

    endpoint: str = Field(min_length=1, max_length=ENDPOINT_MAX)


class PreferenceItem(BaseModel):
    category: Category
    channel: str = Field(min_length=1, max_length=64)
    enabled: bool
    #: One strategy only; omitted: every strategy.
    strategy_id: str | None = Field(default=None, max_length=200)


class EventAlertSwitchItem(BaseModel):
    #: earnings, dividends or economic.
    topic: str = Field(min_length=1, max_length=32)
    enabled: bool


class EconomicAlertsUpdate(BaseModel):
    """Economic release alerts. Only what is given changes."""

    #: Country codes such as US, EU or DE. At least one.
    countries: list[str] | None = Field(default=None, max_length=30)
    #: true: follow the countries of your portfolios' base currencies again.
    default_countries: bool = False
    #: The lowest importance that alerts you.
    min_importance: Importance | None = None


class PreferencesUpdate(BaseModel):
    """Only what is given changes."""

    preferences: list[PreferenceItem] = Field(default_factory=list, max_length=200)
    #: Turn a kind of upcoming-event alert on or off.
    event_alerts: list[EventAlertSwitchItem] = Field(default_factory=list, max_length=20)
    #: Countries and importance threshold of economic release alerts.
    economic_alerts: EconomicAlertsUpdate | None = None


class QuietHoursUpdate(BaseModel):
    #: ``HH:MM`` in your time zone; both null clears quiet hours.
    start: str | None = Field(default=None, max_length=5)
    end: str | None = Field(default=None, max_length=5)


class PrivacyUpdate(BaseModel):
    """Hide money amounts in what web push, Telegram, email and the webhook
    send you (REQ-BOOKS-INT-5)."""

    model_config = ConfigDict(extra="forbid")

    hide_amounts: bool


class WebhookUpdate(BaseModel):
    """Your own webhook (a public ``https`` URL). Write-only: responses show
    its scheme and host only. Null removes it."""

    model_config = ConfigDict(hide_input_in_errors=True)

    url: SecretStr | None = Field(default=None, max_length=WEBHOOK_MAX)


class AlertEmailUpdate(BaseModel):
    """Another address for alert emails. It gets a confirmation link and no
    alert until someone opens it (REQ-NOTIF-MAIL-8). Your account address
    takes effect at once."""

    address: str = Field(min_length=3, max_length=320)


class PauseUpdate(BaseModel):
    """Pause alerts that are not high urgency (REQ-NOTIF-PREF-10): for an
    hour, eight hours, until the next market open after today, or until
    you resume. ``null`` resumes now."""

    model_config = ConfigDict(extra="forbid")
    pause: PauseChoice | None = None


class StrategyMuteUpdate(BaseModel):
    """Mute or unmute one strategy's alerts on push, Telegram, email and
    the webhook (REQ-NOTIF-PREF-2). The Inbox still gets them."""

    model_config = ConfigDict(extra="forbid")
    muted: bool


class MarkReadRequest(BaseModel):
    #: Notification ids to mark read; omitted: all of them.
    ids: list[int] | None = Field(default=None, max_length=FEED_LIMIT_MAX)


class DigestCategoryItem(BaseModel):
    category: Category
    #: true: one summary a day in place of single messages.
    digest: bool


class DigestUpdate(BaseModel):
    """Daily summaries. Only what is given changes."""

    categories: list[DigestCategoryItem] = Field(default_factory=list, max_length=50)
    #: ``HH:MM`` in your time zone.
    send_time: str | None = Field(default=None, max_length=5)


# ---- views ---------------------------------------------------------------------------


class VapidKeyView(BaseModel):
    #: base64url VAPID public key, or null when the server can't send Web Push.
    public_key: str | None


class PushStatusView(BaseModel):
    """Where this browser's subscription stands (REQ-NOTIF-PUSH-11)."""

    state: Literal["live", "revoked", "unknown"] = Field(
        description="live: push reaches this browser. revoked: turned off. unknown: not on"
        " file for you."
    )
    reason: str | None = Field(
        default=None, description="Why it was turned off: user, gone, failures or replaced."
    )
    resubscribe: bool = Field(
        description="The server turned it off (gone or failures), so offer a one-tap re-subscribe."
    )


class PushDeviceView(BaseModel):
    """A registered browser or installed app: no endpoint, no keys."""

    id: str
    endpoint_host: str
    user_agent: str | None
    created_at: UtcDatetime
    last_success_at: UtcDatetime | None
    failure_count: int


class ChannelDefaultView(BaseModel):
    channel: str
    #: On for a category you never set.
    default_enabled: bool
    #: Used instead of push for high urgency when you have no working device.
    fallback: bool


class EventAlertSwitchView(BaseModel):
    topic: str
    #: Plain words for the switch.
    label: str
    enabled: bool


class ChoiceOption(BaseModel):
    value: str
    label: str


class EconomicAlertsView(BaseModel):
    """Which economic releases alert you. Turned on or off by the
    ``economic`` switch in ``event_alerts``."""

    #: The countries you hear about.
    countries: list[str]
    #: true while they follow your portfolios' base currencies (else US).
    default_countries: bool
    #: The lowest importance that alerts you.
    min_importance: Importance
    #: Countries the console offers. Any two or three letter code works.
    country_options: list[ChoiceOption] = Field(default_factory=list)
    #: The importance thresholds, lowest first.
    importance_options: list[ChoiceOption] = Field(default_factory=list)


class OutsideChannelView(BaseModel):
    """Whether this server can send on one outside channel, and what an
    admin must set when it cannot (REQ-NOTIF-PREF-14). Names settings,
    never their values."""

    channel: str
    available: bool
    needs: str


class MutedStrategyView(BaseModel):
    strategy_id: str
    until: UtcDatetime


class PreferencesView(BaseModel):
    preferences: list[PreferenceItem]
    quiet_start: str | None
    quiet_end: str | None
    timezone: str
    #: Scheme and host of your webhook (the rest is a secret), or null.
    webhook: str | None
    #: Channels a preference can name.
    channels: list[str]
    #: What each channel does when you have not set it.
    channel_defaults: list[ChannelDefaultView] = Field(default_factory=list)
    #: One switch per kind of upcoming-event alert (earnings, dividends,
    #: economic releases). Off: none of that kind, not even in the app.
    event_alerts: list[EventAlertSwitchView] = Field(default_factory=list)
    #: Countries and importance threshold of economic release alerts.
    economic_alerts: EconomicAlertsView | None = None
    #: Each webhook request carries an HMAC signature (REQ-NOTIF-MAIL-5).
    webhook_signed: bool = False
    #: The signing secret, only in the answer that set the webhook. Shown once.
    webhook_signing_secret: str | None = None
    #: A confirmed alert address other than your account's, or null: alert
    #: emails go to the account address.
    alert_email: str | None = None
    #: An alert address that waits for its confirmation link. Nothing goes
    #: there until it is confirmed.
    alert_email_pending: str | None = None
    #: Money amounts are masked in what the channels send you. The in-app
    #: feed keeps them (REQ-BOOKS-INT-5).
    hide_amounts: bool = False
    #: Alerts that are not high urgency reach the Inbox only until then.
    paused_until: UtcDatetime | None = None
    #: The one-time "where should alerts reach you" card shows.
    show_setup: bool = False
    #: Strategies whose alerts reach the Inbox only.
    muted_strategies: list[MutedStrategyView] = Field(default_factory=list)
    #: Push, email and Telegram: whether this server can send on each.
    outside_channels: list[OutsideChannelView] = Field(default_factory=list)


class ChannelHealthView(BaseModel):
    """The last delivery that went and the last that failed on one channel,
    with a plain reason (REQ-NOTIF-OPS-4)."""

    channel: str
    last_sent_at: UtcDatetime | None
    last_failed_at: UtcDatetime | None
    last_failed_reason: str | None


class FeedItemView(BaseModel):
    id: int
    category: str | None
    level: str
    title: str
    message: str
    deep_link: str | None
    created_at: UtcDatetime
    read_at: UtcDatetime | None
    portfolio_id: str | None = Field(
        default=None, description="The portfolio the notification is about, if any."
    )
    urgent: bool = Field(
        default=False,
        description="High urgency: the console announces a new one to screen readers.",
    )
    live: bool | None = Field(
        default=None,
        description="The PAPER or LIVE stamp of that book: true for real money, false for "
        "paper; null when the notification is about no book (REQ-NOTIF-FEED-7).",
    )


def _feed_view(i: notify.FeedItem) -> FeedItemView:
    return FeedItemView(
        id=i.id,
        category=i.category,
        level=i.level,
        title=i.title,
        message=i.message,
        deep_link=i.deep_link,
        created_at=i.created_at,  # type: ignore[arg-type]
        read_at=i.read_at,  # type: ignore[arg-type]
        portfolio_id=i.portfolio_id,
        live=i.live,
        urgent=i.urgent,
    )


class FeedView(BaseModel):
    items: list[FeedItemView]
    unread_count: int


class WebhookSecretView(BaseModel):
    """A new webhook signing secret, shown this once."""

    secret: str


class MarkReadView(BaseModel):
    updated: int
    unread_count: int


class CategoryVolumeView(BaseModel):
    category: Category
    #: How many notifications you got in the last 7 days.
    received_7d: int
    #: They come as one summary a day. Urgent alerts still come at once.
    digest: bool


class DigestView(BaseModel):
    """How many alerts each category sent you, and which come once a day."""

    #: When the summary goes out, ``HH:MM`` in ``timezone``.
    send_time: str
    timezone: str
    categories: list[CategoryVolumeView]


class FailedDeliveryView(BaseModel):
    """A message a channel could not deliver, after every retry."""

    id: int
    channel: str
    category: str
    title: str
    created_at: UtcDatetime
    failed_at: UtcDatetime


class DeliveryView(BaseModel):
    """One message to one channel, and what became of it (REQ-NOTIF-DELIV-14)."""

    id: int
    #: ``webpush``, ``email``, ``telegram`` or ``webhook``.
    channel: str
    category: str
    title: str
    #: ``pending``, ``deferred``, ``sending``, ``failed``, ``sent``, ``dead``,
    #: ``cancelled``, ``expired`` or ``skipped``.
    status: str
    #: Tries so far.
    attempts: int
    created_at: UtcDatetime
    sent_at: UtcDatetime | None
    #: When it was sent, given up, cancelled or expired. Empty while queued.
    ended_at: UtcDatetime | None
    #: Why it has not gone, or did not go, in plain words. Empty once sent.
    reason: str | None


class ResendView(BaseModel):
    #: Messages queued: one, or one per push device.
    deliveries: int


class TestNotificationView(BaseModel):
    """What a test notification queued: its feed id and one delivery per
    enabled channel target (a push device, the webhook, email)."""

    notification_id: int | None
    deliveries: int
    #: The channels this server can send on.
    channels: list[str]


# ---- service --------------------------------------------------------------------------


@contextmanager
def _errors() -> Iterator[None]:
    try:
        yield
    except NotFound as exc:
        raise NotFoundError(str(exc)) from None
    except (AccountsError, ValueError) as exc:
        raise ValidationError(str(exc)) from None


def _device(d: notify.PushDevice) -> PushDeviceView:
    return PushDeviceView(
        id=d.id,
        endpoint_host=d.endpoint_host,
        user_agent=d.user_agent,
        created_at=d.created_at,  # type: ignore[arg-type]
        last_success_at=d.last_success_at,  # type: ignore[arg-type]
        failure_count=d.failure_count,
    )


def _prefs(p: notify.NotificationPreferences) -> PreferencesView:
    return PreferencesView(
        preferences=[
            PreferenceItem(
                category=x.category, channel=x.channel, enabled=x.enabled, strategy_id=x.strategy_id
            )
            for x in p.preferences
        ],
        quiet_start=p.quiet_start,
        quiet_end=p.quiet_end,
        timezone=p.timezone,
        webhook=p.webhook,
        channels=list(p.channels),
        channel_defaults=[
            ChannelDefaultView(channel=name, default_enabled=enabled, fallback=fallback)
            for name, enabled, fallback in p.channel_defaults
        ],
        event_alerts=[
            EventAlertSwitchView(topic=e.topic, label=e.label, enabled=e.enabled)
            for e in p.event_alerts
        ],
        economic_alerts=_economic(p.economic_alerts),
        webhook_signed=p.webhook_signed,
        webhook_signing_secret=p.new_webhook_secret,
        alert_email=p.alert_email,
        alert_email_pending=p.alert_email_pending,
        hide_amounts=p.hide_amounts,
        paused_until=p.paused_until,  # type: ignore[arg-type]
        show_setup=p.show_setup,
        muted_strategies=[
            MutedStrategyView(strategy_id=sid, until=until)  # type: ignore[arg-type]
            for sid, until in p.muted_strategies
        ],
    )


def _digest(d: digest.DigestSettings) -> DigestView:
    return DigestView(
        send_time=d.send_at,
        timezone=d.timezone,
        categories=[
            CategoryVolumeView.model_validate(c, from_attributes=True) for c in d.categories
        ],
    )


def _economic(e: EconomicAlertPrefs | None) -> EconomicAlertsView | None:
    if e is None:
        return None
    return EconomicAlertsView(
        countries=list(e.countries),
        default_countries=e.countries_default,
        min_importance=e.min_importance,
        country_options=[
            ChoiceOption(value=v, label=label) for v, label in notify.ECONOMIC_COUNTRY_OPTIONS
        ],
        importance_options=[
            ChoiceOption(value=v, label=label) for v, label in notify.IMPORTANCE_OPTIONS
        ],
    )


class NotificationsAppService:
    def __init__(self, context: AppContext, *, settings: NotifySettings | None = None) -> None:
        """``settings`` defaults to ``settings.notify`` when it is a
        :class:`NotifySettings`, else the ``STONKS_VAPID_*`` / ``STONKS_NOTIFY_*``
        environment."""
        self._ctx = context
        self._settings = settings

    @property
    def settings(self) -> NotifySettings:
        if self._settings is None:
            existing = getattr(self._ctx.settings, "notify", None)
            self._settings = (
                existing if isinstance(existing, NotifySettings) else NotifySettings.from_env()
            )
        return self._settings

    @contextmanager
    def _state(self) -> Iterator[SqliteState]:
        with self._ctx.state() as state, _errors():
            yield state

    # ---- push ---------------------------------------------------------------------

    def vapid_key(self) -> VapidKeyView:
        return VapidKeyView(public_key=vapid_public_key(self.settings))

    def subscribe(self, scope: Scope, request: PushSubscriptionRequest) -> PushDeviceView:
        with self._state() as state:
            device = notify.register_push_subscription(
                state,
                scope,
                endpoint=request.endpoint,
                p256dh=request.keys.p256dh,
                auth=request.keys.auth,
                user_agent=request.user_agent,
                settings=self.settings.outbox,
                vapid_key=vapid_public_key(self.settings),
                replaces_endpoint=request.replaces_endpoint,
            )
        return _device(device)

    def push_status(self, scope: Scope, endpoint: str) -> PushStatusView:
        with self._state() as state:
            found = notify.push_subscription_standing(state, scope, endpoint)
        return PushStatusView(state=found.state, reason=found.reason, resubscribe=found.resubscribe)

    def unsubscribe(self, scope: Scope, endpoint: str) -> None:
        with self._state() as state:
            notify.remove_push_subscription_by_endpoint(state, scope, endpoint)

    def remove_device(self, scope: Scope, device_id: str) -> None:
        """Unregister one of your devices by its id (404 when it isn't yours)."""
        with self._state() as state:
            notify.remove_push_subscription(state, scope, device_id)

    def restore_device(self, scope: Scope, device_id: str) -> PushDeviceView:
        """Turn a device you just removed back on (Undo, REQ-UX-SAFE-9)."""
        with self._state() as state:
            return _device(notify.restore_push_subscription(state, scope, device_id))

    def devices(self, scope: Scope) -> list[PushDeviceView]:
        with self._state() as state:
            return [_device(d) for d in notify.list_push_subscriptions(state, scope)]

    # ---- preferences --------------------------------------------------------------

    def outside_channels(self) -> list[OutsideChannelView]:
        """Push, email and Telegram, each with whether this server can send
        on it (REQ-NOTIF-PREF-14)."""
        from stonks.telegram.settings import TOKEN_ENV, bot_token

        s = self.settings
        return [
            OutsideChannelView(
                channel="webpush",
                available=vapid_public_key(s) is not None,
                needs="STONKS_VAPID_PUBLIC_KEY and STONKS_VAPID_PRIVATE_KEY",
            ),
            OutsideChannelView(
                channel="email",
                available=s.smtp.configured,
                needs="STONKS_SMTP_HOST and STONKS_SMTP_FROM",
            ),
            OutsideChannelView(
                channel="telegram", available=bot_token() is not None, needs=TOKEN_ENV
            ),
        ]

    def _view(self, p: notify.NotificationPreferences) -> PreferencesView:
        return _prefs(p).model_copy(update={"outside_channels": self.outside_channels()})

    def set_pause(self, scope: Scope, request: PauseUpdate) -> PreferencesView:
        with self._state() as state:
            return self._view(notify.set_pause(state, scope, request.pause))

    def dismiss_setup(self, scope: Scope) -> PreferencesView:
        with self._state() as state:
            return self._view(notify.dismiss_setup(state, scope))

    def set_strategy_mute(
        self, scope: Scope, strategy_id: str, request: StrategyMuteUpdate
    ) -> PreferencesView:
        with self._state() as state:
            return self._view(
                notify.set_strategy_mute(state, scope, strategy_id, muted=request.muted)
            )

    def channel_health(self, scope: Scope) -> list[ChannelHealthView]:
        with self._state() as state:
            return [
                ChannelHealthView.model_validate(h, from_attributes=True)
                for h in notify.channel_health(state, scope)
            ]

    def preferences(self, scope: Scope) -> PreferencesView:
        with self._state() as state:
            return self._view(notify.get_preferences(state, scope))

    def update_preferences(self, scope: Scope, request: PreferencesUpdate) -> PreferencesView:
        with self._state() as state:
            prefs = [
                Preference(
                    category=p.category,
                    channel=p.channel,
                    enabled=p.enabled,
                    strategy_id=p.strategy_id,
                )
                for p in request.preferences
            ]
            switches = {e.topic: e.enabled for e in request.event_alerts}
            econ = request.economic_alerts
            change = (
                notify.EconomicAlertChange(
                    countries=tuple(econ.countries) if econ.countries is not None else None,
                    default_countries=econ.default_countries,
                    min_importance=econ.min_importance,
                )
                if econ is not None
                else None
            )
            return self._view(
                notify.update_preferences(
                    state, scope, prefs, event_alerts=switches, economic=change
                )
            )

    def set_quiet_hours(self, scope: Scope, request: QuietHoursUpdate) -> PreferencesView:
        with self._state() as state:
            return self._view(notify.set_quiet_hours(state, scope, request.start, request.end))

    def set_privacy(self, scope: Scope, request: PrivacyUpdate) -> PreferencesView:
        with self._state() as state:
            return self._view(notify.set_hide_amounts(state, scope, request.hide_amounts))

    def set_webhook(self, scope: Scope, request: WebhookUpdate) -> PreferencesView:
        url = request.url.get_secret_value() if request.url is not None else None
        with self._state() as state:
            return self._view(notify.set_webhook(state, scope, url))

    def set_alert_email(self, scope: Scope, request: AlertEmailUpdate) -> PreferencesView:
        from stonks.signup.mailer import mailer_from_env

        with self._state() as state:
            return self._view(
                notify.set_alert_email(state, scope, request.address, mailer_from_env())
            )

    def clear_alert_email(self, scope: Scope) -> PreferencesView:
        with self._state() as state:
            return self._view(notify.clear_alert_email(state, scope))

    def confirm_alert_email(self, token: str, *, ip: str | None = None) -> None:
        with self._state() as state:
            notify.confirm_alert_email(state, token, ip=ip)

    def rotate_webhook_secret(self, scope: Scope) -> WebhookSecretView:
        with self._state() as state:
            return WebhookSecretView(secret=notify.rotate_webhook_secret(state, scope))

    # ---- daily summaries ----------------------------------------------------------

    def digest(self, scope: Scope) -> DigestView:
        with self._state() as state:
            return _digest(digest.digest_settings(state, scope))

    def update_digest(self, scope: Scope, request: DigestUpdate) -> DigestView:
        with self._state() as state:
            return _digest(
                digest.update_digest(
                    state,
                    scope,
                    categories={c.category: c.digest for c in request.categories},
                    send_at=request.send_time,
                )
            )

    def run_digests(self) -> dict[str, int]:
        """Queue every due daily summary (the ``notification_digest`` job)."""
        with self._ctx.state() as state:
            router = NotificationRouter(
                state,
                build_channels(self.settings),
                self.settings.outbox,
                secrets=self.settings.secrets,
            )
            return digest.run_digests(router, now=datetime.now(UTC)).as_dict()

    # ---- failed deliveries ---------------------------------------------------------

    def failed(self, scope: Scope) -> list[FailedDeliveryView]:
        with self._state() as state:
            return [
                FailedDeliveryView.model_validate(f, from_attributes=True)
                for f in resend.failed_deliveries(state, scope)
            ]

    def deliveries(self, scope: Scope) -> list[DeliveryView]:
        """Your deliveries of the last 30 days, newest first."""
        with self._state() as state:
            return [
                DeliveryView.model_validate(d, from_attributes=True)
                for d in history.deliveries(state, scope)
            ]

    def resend(self, scope: Scope, delivery_id: int) -> ResendView:
        """Send one failed message again. One a minute, like the test."""
        with self._state() as state:
            try:
                queued = resend.resend(state, scope, delivery_id, build_channels(self.settings))
            except resend.TooSoon as exc:
                raise RateLimitedError(str(exc), retry_after=exc.retry_after) from None
        return ResendView(deliveries=queued)

    # ---- one-click unsubscribe -----------------------------------------------------

    def unsubscribe_email(self, token: str) -> None:
        """Turn email off for the categories a mail's token names
        (RFC 8058). The token is the only credential."""
        links = UnsubscribeLinks.from_env(self.settings.outbox.public_base_url)
        found = links.read(token)
        with self._ctx.state() as state:
            if found is None or not unsubscribe_email(state, *found, now=datetime.now(UTC)):
                raise NotFoundError("this unsubscribe link does not work")

    # ---- feed ----------------------------------------------------------------------

    def feed(
        self,
        scope: Scope,
        *,
        unread_only: bool,
        limit: int,
        before_id: int | None,
        categories: list[str] | None = None,
    ) -> FeedView:
        with self._state() as state:
            items = notify.list_notifications(
                state,
                scope,
                unread_only=unread_only,
                limit=limit,
                before_id=before_id,
                categories=categories,
            )
            unread = notify.unread_count(state, scope)
        return FeedView(
            items=[_feed_view(i) for i in items],
            unread_count=unread,
        )

    def get(self, scope: Scope, notification_id: int) -> FeedItemView:
        """One of the caller's notifications: what a link in a push, an email
        or Telegram said, for the page it opens (REQ-UX-XAREA-2)."""
        with self._state() as state:
            item = notify.get_notification(state, scope, notification_id)
        if item is None:
            raise NotFoundError("notification not found")
        return _feed_view(item)

    def send_test(self, scope: Scope, *, by_admin: bool = False) -> TestNotificationView:
        """Queue a test notification for the caller on every channel they
        have turned on. The delivery worker sends it within seconds, high
        urgency, so quiet hours don't hold it. One per user per minute: a
        second call in the same minute raises :class:`RateLimitedError`
        (BE-40). ``by_admin``: an admin sent it from the people portal. The router's dedupe index enforces it across processes."""
        if scope.is_service or scope.user_id is None:
            raise ValidationError("a service has no devices to notify")
        now = datetime.now(UTC)
        minute = now.strftime("%Y-%m-%dT%H:%M")
        channels = build_channels(self.settings)
        with self._state() as state:
            router = NotificationRouter(
                state, channels, self.settings.outbox, secrets=self.settings.secrets
            )
            result = router.publish(
                Event(
                    category="system",
                    title="Test notification",
                    body="An admin sent this to check that notifications reach you."
                    if by_admin
                    else "If you can read this, notifications reach you.",
                    audience=Audience.users(scope.user_id),
                    urgency="high",
                    deep_link="/notifications",
                    dedupe_key=f"test_notification:{minute}",
                )
            )
        if scope.user_id in result.deduped_user_ids:
            raise RateLimitedError(
                "one test notification a minute: try again shortly",
                retry_after=60 - now.second,
            )
        ids = result.notification_ids
        return TestNotificationView(
            notification_id=ids[0] if ids else None,
            deliveries=result.deliveries,
            channels=sorted(channels),
        )

    def clear(self, scope: Scope) -> MarkReadView:
        """Clear the caller's feed (hidden for them, kept for the audit trail)."""
        with self._state() as state:
            cleared = notify.clear_feed(state, scope)
            unread = notify.unread_count(state, scope)
        return MarkReadView(updated=cleared, unread_count=unread)

    def mark_read(self, scope: Scope, request: MarkReadRequest) -> MarkReadView:
        with self._state() as state:
            updated = notify.mark_read(state, scope, request.ids)
            unread = notify.unread_count(state, scope)
        return MarkReadView(updated=int(updated), unread_count=unread)
