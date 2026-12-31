"""Web Push devices and per-user notification settings and feed (design
section 7). Every route takes the caller's scope, so each needs the bearer
token; push endpoints, keys and the webhook URL are write-only."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Path, Query, Response
from fastapi.responses import RedirectResponse

from stonks.api.deps import SHOWN_ONCE, PageDep, ScopeDep, ServicesDep, needs
from stonks.api.errors import PROBLEM_RESPONSES, ProblemDetails
from stonks.api.mounts import Mount
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.notifications import (
    AlertEmailUpdate,
    ChannelHealthView,
    DeliveryView,
    DigestUpdate,
    DigestView,
    FailedDeliveryView,
    FeedItemView,
    FeedView,
    MarkReadRequest,
    MarkReadView,
    PauseUpdate,
    PreferencesUpdate,
    PreferencesView,
    PrivacyUpdate,
    PushDeviceView,
    PushStatusView,
    PushSubscriptionRequest,
    PushUnsubscribeRequest,
    QuietHoursUpdate,
    ResendView,
    StrategyMuteUpdate,
    TestNotificationView,
    VapidKeyView,
    WebhookSecretView,
    WebhookUpdate,
)
from stonks.app.pagination import Page, page_of
from stonks.auth import Permission
from stonks.notify.events import Category
from stonks.notify.service import FEED_LIMIT_MAX
from stonks.notify.unsubscribe import PATH as UNSUBSCRIBE_PATH
from stonks.notify.unsubscribe import TOKEN_MAX

push_router = APIRouter(
    route_class=SafeJSONRoute, prefix="/api/push", tags=["push"], responses=PROBLEM_RESPONSES
)
router = APIRouter(
    route_class=SafeJSONRoute,
    prefix="/api/notifications",
    tags=["notifications"],
    responses=PROBLEM_RESPONSES,
)
#: Mounted without sign-in: a mail client holds nothing but the token.
unsubscribe_router = APIRouter(
    route_class=SafeJSONRoute, tags=["notifications"], responses=PROBLEM_RESPONSES
)


# ---- Web Push ------------------------------------------------------------------------


@push_router.get("/vapid-key", response_model=VapidKeyView, operation_id="getVapidKey")
def vapid_key(services: ServicesDep, scope: ScopeDep) -> VapidKeyView:
    """The VAPID public key browsers subscribe with; null when this server
    can't send Web Push (the console then doesn't subscribe)."""
    return services.notifications.vapid_key()


@push_router.get(
    "/subscriptions", response_model=Page[PushDeviceView], operation_id="listPushSubscriptions"
)
def list_push_subscriptions(
    services: ServicesDep, scope: ScopeDep, page: PageDep
) -> Page[PushDeviceView]:
    """Your registered browsers and installed apps (no endpoints or keys)."""
    return page_of(services.notifications.devices(scope), page)


@push_router.post(
    "/subscriptions",
    status_code=201,
    response_model=PushDeviceView,
    operation_id="createPushSubscription",
    dependencies=needs(Permission.NOTIFICATIONS_SELF),
)
def create_push_subscription(
    body: PushSubscriptionRequest, services: ServicesDep, scope: ScopeDep
) -> PushDeviceView:
    """Register this browser (``PushSubscription.toJSON()``). The endpoint
    must be a known push service; re-registering refreshes it in place."""
    return services.notifications.subscribe(scope, body)


@push_router.post(
    "/subscriptions/status",
    response_model=PushStatusView,
    operation_id="getPushSubscriptionStatus",
    dependencies=needs(Permission.READ),
)
def push_subscription_status(
    body: PushUnsubscribeRequest, services: ServicesDep, scope: ScopeDep
) -> PushStatusView:
    """Where this browser's subscription stands. The console asks on each
    visit and offers a one-tap re-subscribe when the server turned the
    device off (REQ-NOTIF-PUSH-11). The endpoint goes in the body, never
    the address, because it is a capability URL."""
    return services.notifications.push_status(scope, body.endpoint)


@push_router.delete(
    "/subscriptions",
    status_code=204,
    operation_id="deletePushSubscription",
    dependencies=needs(Permission.NOTIFICATIONS_SELF),
)
def delete_push_subscription(
    body: PushUnsubscribeRequest, services: ServicesDep, scope: ScopeDep
) -> Response:
    """Unregister a browser by its endpoint (404 when it isn't yours)."""
    services.notifications.unsubscribe(scope, body.endpoint)
    return Response(status_code=204)


@push_router.delete(
    "/subscriptions/{device_id}",
    status_code=204,
    operation_id="deletePushDevice",
    dependencies=needs(Permission.NOTIFICATIONS_SELF),
)
def delete_push_device(
    device_id: Annotated[str, Path(max_length=64)], services: ServicesDep, scope: ScopeDep
) -> Response:
    """Unregister one of your devices by the id the list shows, for
    removing another browser from Settings (404 when it isn't yours)."""
    services.notifications.remove_device(scope, device_id)
    return Response(status_code=204)


@push_router.post(
    "/subscriptions/{device_id}/restore",
    response_model=PushDeviceView,
    operation_id="restorePushDevice",
    dependencies=needs(Permission.NOTIFICATIONS_SELF),
)
def restore_push_device(
    device_id: Annotated[str, Path(max_length=64)], services: ServicesDep, scope: ScopeDep
) -> PushDeviceView:
    """Undo a removed device within 15 minutes. 404 when there is nothing to
    undo, or when push itself turned the device off."""
    return services.notifications.restore_device(scope, device_id)


# ---- preferences ---------------------------------------------------------------------


@router.get(
    "/preferences", response_model=PreferencesView, operation_id="getNotificationPreferences"
)
def get_preferences(services: ServicesDep, scope: ScopeDep) -> PreferencesView:
    return services.notifications.preferences(scope)


@router.put(
    "/preferences",
    response_model=PreferencesView,
    operation_id="updateNotificationPreferences",
    dependencies=needs(Permission.NOTIFICATIONS_MANAGE),
)
def update_preferences(
    body: PreferencesUpdate, services: ServicesDep, scope: ScopeDep
) -> PreferencesView:
    """Set per-category (and optionally per-strategy) channel switches."""
    return services.notifications.update_preferences(scope, body)


@router.put(
    "/quiet-hours",
    response_model=PreferencesView,
    operation_id="setQuietHours",
    dependencies=needs(Permission.NOTIFICATIONS_SELF),
)
def set_quiet_hours(
    body: QuietHoursUpdate, services: ServicesDep, scope: ScopeDep
) -> PreferencesView:
    """Hold low and normal urgency deliveries for a morning digest; high
    urgency (halts, rejected orders, drift and failures on a real-money
    portfolio) always goes. Every role may set its own."""
    return services.notifications.set_quiet_hours(scope, body)


@router.put(
    "/pause",
    response_model=PreferencesView,
    operation_id="setNotificationPause",
    dependencies=needs(Permission.NOTIFICATIONS_SELF),
)
def set_pause(body: PauseUpdate, services: ServicesDep, scope: ScopeDep) -> PreferencesView:
    """Pause every alert that is not high urgency for an hour, eight hours,
    until the next market open after today, or until you resume. The Inbox
    still gets each one, and halts, rejected orders and failures on real
    money still come. ``pause: null`` resumes. Every role may set its own."""
    return services.notifications.set_pause(scope, body)


@router.post(
    "/setup/dismiss",
    response_model=PreferencesView,
    operation_id="dismissNotificationSetup",
    dependencies=needs(Permission.NOTIFICATIONS_SELF),
)
def dismiss_setup(services: ServicesDep, scope: ScopeDep) -> PreferencesView:
    """Skip the first-time card that asks where alerts should reach you. It
    does not come back."""
    return services.notifications.dismiss_setup(scope)


@router.put(
    "/strategies/{strategy_id}/mute",
    response_model=PreferencesView,
    operation_id="setStrategyMute",
    dependencies=needs(Permission.NOTIFICATIONS_SELF),
)
def set_strategy_mute(
    strategy_id: Annotated[str, Path(min_length=1, max_length=200)],
    body: StrategyMuteUpdate,
    services: ServicesDep,
    scope: ScopeDep,
) -> PreferencesView:
    """Mute one strategy's alerts on push, Telegram, email and your webhook
    until you unmute it. The Inbox still gets them, and high urgency alerts
    still come. 404 for an unknown strategy. Every role may set its own."""
    return services.notifications.set_strategy_mute(scope, strategy_id, body)


@router.get(
    "/channels/health",
    response_model=list[ChannelHealthView],
    operation_id="getNotificationChannelHealth",
)
def channel_health(services: ServicesDep, scope: ScopeDep) -> list[ChannelHealthView]:
    """For each channel that has sent you something: the last delivery that
    went, the last that failed and why, in plain words."""
    return services.notifications.channel_health(scope)


@router.put(
    "/privacy",
    response_model=PreferencesView,
    operation_id="setNotificationPrivacy",
    dependencies=needs(Permission.NOTIFICATIONS_SELF),
)
def set_notification_privacy(
    body: PrivacyUpdate, services: ServicesDep, scope: ScopeDep
) -> PreferencesView:
    """Hide money amounts in what web push, Telegram, email and the webhook
    send you. Tickers, quantities and percentages stay. The in-app feed
    keeps the amounts. Every role may set its own."""
    return services.notifications.set_privacy(scope, body)


@router.put(
    "/webhook",
    response_model=PreferencesView,
    operation_id="setNotificationWebhook",
    dependencies=needs(Permission.NOTIFICATIONS_MANAGE),
)
def set_webhook(body: WebhookUpdate, services: ServicesDep, scope: ScopeDep) -> PreferencesView:
    """Your fallback webhook. Write-only: never shown back in full. Setting
    one makes a new signing secret, shown once in ``webhook_signing_secret``:
    each request carries ``X-Stonks-Signature-256: sha256=<hex>``, the
    HMAC-SHA256 of the raw body keyed by it."""
    return services.notifications.set_webhook(scope, body)


@router.put(
    "/alert-email",
    response_model=PreferencesView,
    operation_id="setAlertEmail",
    dependencies=needs(Permission.NOTIFICATIONS_SELF),
)
def set_alert_email(
    body: AlertEmailUpdate, services: ServicesDep, scope: ScopeDep
) -> PreferencesView:
    """Send alert emails to another address. That address gets a
    confirmation link first, and no alert goes there until it is opened
    (``alert_email_pending`` until then). Your account address takes
    effect at once. 409 ``email_unavailable`` when this server can't send
    email."""
    return services.notifications.set_alert_email(scope, body)


@router.delete(
    "/alert-email",
    response_model=PreferencesView,
    operation_id="clearAlertEmail",
    dependencies=needs(Permission.NOTIFICATIONS_SELF),
)
def clear_alert_email(services: ServicesDep, scope: ScopeDep) -> PreferencesView:
    """Send alert emails to your account address again."""
    return services.notifications.clear_alert_email(scope)


@router.post(
    "/webhook/secret",
    response_model=WebhookSecretView,
    operation_id="rotateWebhookSecret",
    dependencies=[*needs(Permission.NOTIFICATIONS_MANAGE), SHOWN_ONCE],
)
def rotate_webhook_secret(services: ServicesDep, scope: ScopeDep) -> WebhookSecretView:
    """A new signing secret for your webhook, shown once. The old one stops
    working at once."""
    return services.notifications.rotate_webhook_secret(scope)


# ---- daily summaries -------------------------------------------------------------------


@router.get("/digest", response_model=DigestView, operation_id="getNotificationDigest")
def get_digest(services: ServicesDep, scope: ScopeDep) -> DigestView:
    """How many notifications each category sent you in the last 7 days, and
    which categories come as one daily summary."""
    return services.notifications.digest(scope)


@router.put(
    "/digest",
    response_model=DigestView,
    operation_id="setNotificationDigest",
    dependencies=needs(Permission.NOTIFICATIONS_SELF),
)
def set_digest(body: DigestUpdate, services: ServicesDep, scope: ScopeDep) -> DigestView:
    """Get a category as one summary a day at your chosen time, in place of
    single messages. Your Inbox still shows each alert at once, and urgent
    alerts about real money are never held. Every role may set its own."""
    return services.notifications.update_digest(scope, body)


# ---- failed deliveries -----------------------------------------------------------------


@router.get(
    "/failed", response_model=Page[FailedDeliveryView], operation_id="listFailedNotifications"
)
def list_failed(services: ServicesDep, scope: ScopeDep, page: PageDep) -> Page[FailedDeliveryView]:
    """Your messages that no retry could deliver, of the last 30 days,
    newest first."""
    return page_of(services.notifications.failed(scope), page)


@router.get(
    "/deliveries",
    response_model=Page[DeliveryView],
    operation_id="listNotificationDeliveries",
)
def list_deliveries(services: ServicesDep, scope: ScopeDep, page: PageDep) -> Page[DeliveryView]:
    """Every message sent or queued to you on push, email, Telegram or your
    webhook in the last 30 days, newest first: its status, tries, when it
    went out or ended, and why it did not go."""
    return page_of(services.notifications.deliveries(scope), page)


@router.post(
    "/failed/{delivery_id}/resend",
    status_code=201,
    response_model=ResendView,
    operation_id="resendNotification",
    dependencies=needs(Permission.READ),
    responses={429: {"model": ProblemDetails, "description": "Too Many Requests"}},
)
def resend_failed(
    delivery_id: Annotated[int, Path(ge=1)], services: ServicesDep, scope: ScopeDep
) -> ResendView:
    """Send one of those messages again, on the channel that failed. Only
    ever reaches you, so viewers may do it too. One a minute: a second call
    in the same minute answers 429."""
    return services.notifications.resend(scope, delivery_id)


# ---- one-click unsubscribe (RFC 8058) ----------------------------------------------------


@unsubscribe_router.post(
    UNSUBSCRIBE_PATH,
    status_code=204,
    response_class=Response,
    operation_id="unsubscribeEmail",
    dependencies=needs(Permission.PUBLIC),
)
def unsubscribe_email(
    services: ServicesDep, token: Annotated[str, Query(min_length=16, max_length=TOKEN_MAX)]
) -> Response:
    """What a mail client posts to from the ``List-Unsubscribe`` header of an
    alert email. Turns email off for that alert's category. No sign-in: the
    token is the credential and can do nothing else. An unknown token is a
    404."""
    services.notifications.unsubscribe_email(token)
    return Response(status_code=204)


@unsubscribe_router.get(UNSUBSCRIBE_PATH, include_in_schema=False)
def unsubscribe_page() -> RedirectResponse:
    """Opened in a browser. A GET changes nothing (mail scanners open every
    link), so it leads to the alert settings."""
    return RedirectResponse("/notifications/settings", status_code=303)


# ---- feed ------------------------------------------------------------------------------


@router.get("", response_model=FeedView, operation_id="listNotifications")
def list_notifications(
    services: ServicesDep,
    scope: ScopeDep,
    unread_only: bool = False,
    limit: Annotated[int, Query(ge=1, le=FEED_LIMIT_MAX)] = 50,
    before_id: Annotated[int | None, Query(ge=1, description="page: ids below this")] = None,
    category: Annotated[
        list[Category] | None, Query(max_length=20, description="only these categories")
    ] = None,
) -> FeedView:
    """Your in-app feed, newest first, with the unread count. The unread
    count is always over the whole feed, whatever the filter."""
    return services.notifications.feed(
        scope,
        unread_only=unread_only,
        limit=limit,
        before_id=before_id,
        categories=list(category) if category else None,
    )


@router.post(
    "/read",
    response_model=MarkReadView,
    operation_id="markNotificationsRead",
    dependencies=needs(Permission.READ),
)
def mark_read(body: MarkReadRequest, services: ServicesDep, scope: ScopeDep) -> MarkReadView:
    """Mark notifications read (all of yours when ``ids`` is omitted). Only
    touches your own rows, so viewers may do it too."""
    return services.notifications.mark_read(scope, body)


@router.post(
    "/clear",
    response_model=MarkReadView,
    operation_id="clearNotifications",
    dependencies=needs(Permission.READ),
)
def clear_notifications(services: ServicesDep, scope: ScopeDep) -> MarkReadView:
    """Clear your feed: every notification is hidden from you. Stonks keeps
    its copy for the audit trail until the 180 day retention. Only touches
    your own rows, so viewers may do it too."""
    return services.notifications.clear(scope)


@router.post(
    "/test",
    status_code=201,
    response_model=TestNotificationView,
    operation_id="sendTestNotification",
    dependencies=needs(Permission.READ),
    responses={429: {"model": ProblemDetails, "description": "Too Many Requests"}},
)
def send_test(services: ServicesDep, scope: ScopeDep) -> TestNotificationView:
    """Send yourself a test notification on every channel you turned on
    (push devices, email, your webhook), to check that alerts reach you.
    It skips quiet hours. Only ever reaches you, so viewers may do it too.
    One a minute: a second call in the same minute answers 429."""
    return services.notifications.send_test(scope)


# Last, so the named paths above win.
@router.get("/{notification_id}", response_model=FeedItemView, operation_id="getNotification")
def get_notification(
    notification_id: Annotated[int, Path(ge=1)], services: ServicesDep, scope: ScopeDep
) -> FeedItemView:
    """One of your notifications. The console shows its words on the page
    its link opens. 404 for another person's."""
    return services.notifications.get(scope, notification_id)


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (
    Mount(push_router),
    Mount(router),
    # one-click email unsubscribe: the token is the only credential (RFC 8058)
    Mount(unsubscribe_router, "public"),
)
