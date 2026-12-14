"""Security notices: tell a person about a sign-in or a credential change
(REQ-ACCT-AUTH-15, ASVS 6.3.5 and 6.3.7).

:class:`AuthService` builds a :class:`SecurityNotice` and hands it to a
:data:`SecurityNotifier` inside the transaction of the change. The app wires
:func:`router_notifier`, which publishes it as a ``system`` event of high
urgency to that one person: a feed row always, Web Push and Telegram when
they have them (both are on by default for ``system``). The worker sends
within its poll interval.

Security mails (REQ-ACCT-REG-18): a sign-in from a new device, a password
change or reset and a second factor reset also go out as a ``security``
account email, which ignores alert preferences, so the person hears even
with email alerts off. The event then skips the email channel, so nobody
gets the same mail twice.

The text names what happened, the device and the network, never a secret
or a full IP address on push services. Every notice links to the session
list in the profile, where the person can sign out every other session.
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Literal, get_args

from stonks.notify.events import Audience, Event
from stonks.store.state import SqliteState

if TYPE_CHECKING:
    from stonks.notify.settings import NotifySettings
    from stonks.signup.mailer import TransactionalMailer

#: ``sign_in``: a full sign-in from a new device or after failed tries.
#: The rest are credential changes.
NoticeKind = Literal[
    "sign_in",
    "password_changed",
    "password_reset",
    "mfa_enrolled",
    "mfa_reset",
    "mfa_locked",
    "recovery_codes",
    "token_created",
    "token_revoked",
    "sessions_revoked",
    "access_ended",
    # An admin changed the account (REQ-ACCT-PPL-11).
    "role_changed",
    "account_disabled",
    "account_enabled",
    "signed_out_by_admin",
    "sign_in_unlocked",
    "email_changed",
    "deletion_cancelled",
]
NOTICE_KINDS: tuple[str, ...] = get_args(NoticeKind)

#: Where every notice links: the profile's session list.
SESSIONS_LINK = "/profile#sessions"

#: A device (user agent and IP pair) seen within this many days is known.
NEW_DEVICE_DAYS = 90


@dataclass(frozen=True)
class SecurityNotice:
    user_id: str
    kind: NoticeKind
    ip: str | None = None
    user_agent: str | None = None
    #: ``sign_in``: no session from this user agent and IP in 90 days.
    new_device: bool = False
    #: ``sign_in``: failed password or code tries since the last sign-in.
    failures: int = 0
    #: Token notices: the token's name.
    token_name: str | None = None
    #: ``role_changed``: the new role.
    role: str | None = None

    def __post_init__(self) -> None:
        if self.kind not in NOTICE_KINDS:
            raise ValueError(f"unknown security notice {self.kind!r}")

    @property
    def worth_sending(self) -> bool:
        """A sign-in is told only when new or after failures; a credential
        change is always told."""
        if self.kind == "sign_in":
            return self.new_device or self.failures > 0
        return True


SecurityNotifier = Callable[[SqliteState, SecurityNotice], None]
#: Queue the security email for a notice; True when one was queued.
SecurityMail = Callable[[SqliteState, SecurityNotice, Event], bool]

#: Credential changes that always go out as a security email too.
MAILED_KINDS: frozenset[str] = frozenset({"password_changed", "password_reset", "mfa_reset"})


def mails_notice(notice: SecurityNotice) -> bool:
    """This notice also goes out as a security email (REQ-ACCT-REG-18)."""
    if notice.kind == "sign_in":
        return notice.new_device
    return notice.kind in MAILED_KINDS


def describe_device(user_agent: str | None) -> str:
    """``Firefox on Windows`` from a user agent; ``Unknown device`` when
    there is none. Plain words, no version numbers."""
    ua = user_agent or ""
    if not ua.strip():
        return "Unknown device"
    browser = next((name for pattern, name in _BROWSERS if re.search(pattern, ua)), None)
    system = next((name for pattern, name in _SYSTEMS if re.search(pattern, ua)), None)
    if browser and system:
        return f"{browser} on {system}"
    if browser or system:
        return str(browser or system)
    return "Unknown device"


# Order matters: Edge and Opera also say Chrome, Chrome also says Safari.
_BROWSERS: tuple[tuple[str, str], ...] = (
    (r"Edg(e|A|iOS)?/", "Edge"),
    (r"OPR/|Opera", "Opera"),
    (r"Firefox/|FxiOS/", "Firefox"),
    (r"Chrome/|CriOS/", "Chrome"),
    (r"Safari/", "Safari"),
    (r"^curl/", "curl"),
    (r"python-requests|httpx|aiohttp", "a script"),
)
_SYSTEMS: tuple[tuple[str, str], ...] = (
    (r"Android", "Android"),
    (r"iPhone|iPad|iPod", "iOS"),
    (r"Windows", "Windows"),
    (r"Mac OS X|Macintosh", "macOS"),
    (r"CrOS", "ChromeOS"),
    (r"Linux", "Linux"),
)

_TAILSCALE = ipaddress.ip_network("100.64.0.0/10")


def describe_place(ip: str | None) -> str:
    """Where a session came from, from its IP alone: ``This computer``,
    ``Tailscale``, ``Home network`` or ``Internet``. There is no geo-IP
    database, so a public address shows as ``Internet`` (the session list
    shows the address itself)."""
    if not ip:
        return "Unknown network"
    try:
        addr = ipaddress.ip_address(ip.strip())
    except ValueError:
        return "Unknown network"
    if addr.is_loopback:
        return "This computer"
    if addr.version == 4 and addr in _TAILSCALE:
        return "Tailscale"
    if addr.is_private or addr.is_link_local:
        return "Home network"
    return "Internet"


_TITLES: dict[str, str] = {
    "password_changed": "Your password was changed",
    "password_reset": "Your password was reset",
    "mfa_enrolled": "Two-step sign-in was set up",
    "mfa_reset": "Your two-step sign-in was reset",
    "mfa_locked": "Your sign-in codes were turned off",
    "recovery_codes": "New recovery codes were made",
    "token_created": "A new API token was created",
    "token_revoked": "An API token was revoked",
    "sessions_revoked": "Your other sessions were signed out",
    "access_ended": "Your API tokens or Telegram link were cut off",
    "role_changed": "Your role was changed",
    "account_disabled": "Your account was disabled",
    "account_enabled": "Your account was enabled",
    "signed_out_by_admin": "You were signed out everywhere",
    "sign_in_unlocked": "Your sign-in was unlocked",
    "email_changed": "Your sign-in email was changed",
    "deletion_cancelled": "Your account stays",
}

#: What an admin did, as the whole text: it was not the person, so the
#: "Not you?" advice does not fit.
_BY_ADMIN: dict[str, str] = {
    "role_changed": "An admin made your account a {role} account.",
    "account_disabled": "An admin disabled your account. Ask them if you did not expect it.",
    "account_enabled": "An admin enabled your account. You can sign in again.",
    "signed_out_by_admin": "An admin signed you out of every browser. Sign in again to go on.",
    "sign_in_unlocked": "An admin unlocked your sign-in after failed tries. "
    "If those tries were not yours, change your password.",
    "email_changed": "An admin changed your sign-in email. Use the new one to sign in from now on.",
}


def notice_event(notice: SecurityNotice) -> Event:
    """The event for one notice: high urgency, to that person only."""
    if notice.kind in _BY_ADMIN:
        return _event(notice, _TITLES[notice.kind], _BY_ADMIN[notice.kind].format(role=notice.role))
    where = f"{describe_device(notice.user_agent)}, {describe_place(notice.ip)}"
    if notice.kind == "sign_in":
        if notice.new_device and notice.failures:
            title = "New sign-in after failed tries"
        elif notice.new_device:
            title = "New sign-in to your account"
        else:
            title = "Sign-in after failed tries"
        body = f"Signed in from {where}."
        if notice.failures:
            tries = "try" if notice.failures == 1 else "tries"
            body += f" {notice.failures} failed {tries} came first."
    else:
        title = _TITLES[notice.kind]
        body = f"From {where}." if (notice.ip or notice.user_agent) else ""
        if notice.kind == "mfa_locked":
            body = (
                f"Too many wrong codes in a row. Ask an admin to reset your second factor. {body}"
            )
        if notice.token_name:
            body = f"Token {notice.token_name!r}. {body}".strip()
        if notice.kind == "deletion_cancelled":
            body = (
                "You signed in, so your account is not deleted. Your follows are off."
                f" Turn on the ones you want. {body}"
            ).strip()
    body += " Not you? Sign out everywhere else and change your password."
    return _event(notice, title, body)


def _event(notice: SecurityNotice, title: str, body: str) -> Event:
    return Event(
        category="system",
        level="warning",
        urgency="high",
        title=title,
        body=body,
        audience=Audience.users(notice.user_id),
        deep_link=SESSIONS_LINK,
    )


def router_notifier(
    publish: Callable[[SqliteState, Event], object],
    mail: SecurityMail | None = None,
) -> SecurityNotifier:
    """A notifier over ``publish(state, event)`` (the app passes the
    configured notification router) and, for the notices
    :func:`mails_notice` names, ``mail`` (the security email)."""

    def notify(state: SqliteState, notice: SecurityNotice) -> None:
        if not notice.worth_sending:
            return
        event = notice_event(notice)
        if mail is not None and mails_notice(notice) and mail(state, notice, event):
            event = replace(event, skip_channels=("email",))
        publish(state, event)

    return notify


def security_mail(mailer: TransactionalMailer) -> SecurityMail:
    """A :data:`SecurityMail` over the account email queue."""
    from stonks.signup.mailer import queue_security_email

    def mail(state: SqliteState, notice: SecurityNotice, event: Event) -> bool:
        return queue_security_email(
            mailer, state, notice.user_id, event.title, event.body, SESSIONS_LINK
        )

    return mail


def configured_notifier(settings: NotifySettings | None = None) -> SecurityNotifier:
    """Notices through the router over every configured channel (the app
    and the shell's user commands). ``settings`` default: the environment."""

    def publish(state: SqliteState, event: Event) -> object:
        from stonks.notify.router import configured_router

        return configured_router(state, settings).publish(event)

    from stonks.signup.mailer import mailer_from_env

    return router_notifier(publish, security_mail(mailer_from_env()))
