"""What producers publish (:class:`Event`) and what channels send (:class:`Message`).

Payloads are minimal by design: a title, one line and an app-relative deep
link. No amounts, holdings or free-form context: push services, mail relays
and webhooks see what we send, and details load in the app after login. So
an event has no ``fields`` bag at all, and its text is flattened to one
line and capped.
"""

from __future__ import annotations

import base64
import hashlib
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Literal, get_args

from stonks.core.text import capped
from stonks.i18n import translated
from stonks.notify.base import NotificationLevel

#: ``price_alert``: a price rule fired (roadmap 20.2). ``event_alert``: an
#: upcoming earnings report, ex-dividend date or economic release (20.7).
#: ``screen_alert``: a scheduled saved screen found names that newly match
#: (23.17). ``deploy``: automatic updates of the app on the home PC, for
#: admins (REQ-OPS-CD-29). ``briefing``: the assistant's morning note (REQ-NOTIF-ROUTE-14).
#: ``fill``: an order filled on a real-money portfolio (REQ-NOTIF-TRADE-6;
#: paper fills never notify). Each has its own switches, apart from
#: strategy signals.
Category = Literal[
    "signal",
    "order",
    "risk",
    "system",
    "price_alert",
    "event_alert",
    "screen_alert",
    "briefing",
    "fill",
    "deploy",
]
Urgency = Literal["low", "normal", "high"]
AudienceKind = Literal["users", "owner", "admins", "subscribers"]

CATEGORIES: tuple[str, ...] = get_args(Category)
URGENCIES: tuple[str, ...] = get_args(Urgency)
LEVELS: tuple[str, ...] = get_args(NotificationLevel)

TITLE_MAX = 80
BODY_MAX = 240
_UNCUT_MAX = 2000
DEEP_LINK_MAX = 512
DEDUPE_KEY_MAX = 200

#: The most tickers (or orders, or checks) one alert body names
#: (REQ-NOTIF-TRADE-7). :func:`name_some` counts the rest.
MAX_NAMED = 5

#: The query parameter that names the opened feed row. The console reads it
#: in ``core/notify/opened-notice.service.ts``.
OPENED_PARAM = "notice"

#: How long a notification is worth sending, on every channel (design:
#: signals 12 h, risk 24 h). The worker drops an older delivery as
#: ``expired`` (REQ-NOTIF-DELIV-7), and a push service keeps an undelivered
#: message only for the time left. A price move is stale sooner than an
#: event days away.
TTL_SECONDS: dict[str, int] = {
    "signal": 12 * 3600,
    "price_alert": 12 * 3600,
    "event_alert": 24 * 3600,
    "screen_alert": 24 * 3600,
    "order": 24 * 3600,
    "risk": 24 * 3600,
    "system": 24 * 3600,
    "briefing": 12 * 3600,
    "fill": 24 * 3600,
    "deploy": 24 * 3600,
}

#: The urgency an event gets when its producer names none
#: (REQ-NOTIF-ROUTE-13). A risk event is ``high``. So is any event at level
#: ``error``, whatever its category (:func:`default_urgency`).
DEFAULT_URGENCY: dict[str, Urgency] = {
    category: ("high" if category == "risk" else "normal") for category in CATEGORIES
}


def default_urgency(category: str, level: str) -> Urgency:
    """The urgency of an event whose producer names none."""
    return "high" if level == "error" else DEFAULT_URGENCY[category]


#: Pressure words a signal alert never carries (REQ-NOTIF-TRADE-11): no
#: "now", no "hurry", no countdown. A signal is information, never a push.
_URGENCY = re.compile(
    r"\b(?:now|hurry|urgent(?:ly)?|immediately|act fast|don't miss|do not miss|too late"
    r"|last chance|limited time|before it'?s gone|\d+\s*(?:minutes?|mins?|hours?|h)\s+left)\b",
    re.IGNORECASE,
)
_DEEP_LINK = re.compile(r"^/(?![/\\])[^\s\\]*$")


def clean_text(text: str, limit: int) -> str:
    """One line, control and hidden characters removed, capped at ``limit``
    characters (:mod:`stonks.core.text`)."""
    return capped(text, limit)


def name_some(names: Iterable[str], limit: int = MAX_NAMED) -> str:
    """``A, B, C, D, E and 3 more``: at most ``limit`` names and a count of
    the rest, so an alert body never lists a whole book."""
    unique = list(dict.fromkeys(names))
    shown = ", ".join(unique[:limit])
    more = len(unique) - limit
    return f"{shown} and {more} more" if more > 0 else shown


def batch_key(ids: Iterable[str]) -> str:
    """A short digest that names a batch (ticket ids, order ids) in a dedupe
    key, whatever their order. The same batch gives the same key, so a
    re-run sends nothing twice and a second batch still notifies
    (REQ-NOTIF-ROUTE-15)."""
    return hashlib.sha256("\n".join(sorted(set(ids))).encode()).hexdigest()[:16]


def urgency_words(text: str) -> list[str]:
    """The pressure words and countdowns in ``text``, lower case, in order."""
    return [m.group(0).lower() for m in _URGENCY.finditer(text)]


def check_deep_link(link: str | None) -> str | None:
    """An app-relative path (``/signals?...``) or None. Absolute or
    protocol-relative URLs are refused: a notification must never be a
    phishing link, and the service worker opens it on click."""
    if link is None:
        return None
    if len(link) > DEEP_LINK_MAX or not _DEEP_LINK.match(link):
        raise ValueError("deep_link must be an app-relative path like /signals")
    return link


def push_topic(dedupe_key: str | None) -> str | None:
    """Web Push ``Topic`` for a dedupe key: at most 32 URL-safe base64
    characters (RFC 8030), and a hash, so the key's content (tickers,
    strategy ids) isn't shown to the push service."""
    if not dedupe_key:
        return None
    digest = hashlib.sha256(dedupe_key.encode()).digest()
    return base64.urlsafe_b64encode(digest).decode().rstrip("=")[:32]


@dataclass(frozen=True)
class Audience:
    """Who an event is for. Resolved by the router to active human users."""

    kind: AudienceKind
    user_ids: tuple[str, ...] = ()
    portfolio_id: str | None = None
    strategy_id: str | None = None
    modes: tuple[str, ...] = ()

    @classmethod
    def users(cls, *user_ids: str) -> Audience:
        if not user_ids:
            raise ValueError("Audience.users needs at least one user id")
        return cls(kind="users", user_ids=tuple(user_ids))

    @classmethod
    def owner_of(cls, portfolio_id: str) -> Audience:
        """The owner of a portfolio (orders, fills, risk events)."""
        return cls(kind="owner", portfolio_id=portfolio_id)

    @classmethod
    def admins(cls) -> Audience:
        return cls(kind="admins")

    @classmethod
    def subscribers(cls, strategy_id: str, modes: tuple[str, ...] = ("notify",)) -> Audience:
        """Users with an enabled subscription to ``strategy_id`` in ``modes``."""
        return cls(kind="subscribers", strategy_id=strategy_id, modes=tuple(modes))


@dataclass(frozen=True)
class Event:
    category: Category
    title: str
    body: str
    audience: Audience
    level: NotificationLevel = "info"
    urgency: Urgency | None = None  # None: derived from category and level
    dedupe_key: str | None = None
    deep_link: str | None = None
    strategy_id: str | None = None
    #: The book the event is about. An event for a portfolio's owner always
    #: carries it (REQ-NOTIF-ROUTE-11).
    portfolio_id: str | None = None
    #: That book trades real money (LIVE) or not (PAPER). The router fills
    #: it from the portfolio; ``None`` for an event about no book.
    live: bool | None = None
    #: Channels that must not carry this event because it already went out
    #: another way (a security notice already queued as a security email,
    #: REQ-ACCT-REG-18). The in-app feed always gets its row.
    skip_channels: tuple[str, ...] = ()
    #: The title and body before they were cut to their limits, for a reader
    #: in another language: a cut sentence is in no catalogue.
    uncut: tuple[str, str] | None = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self.category not in CATEGORIES:
            raise ValueError(f"unknown category {self.category!r}")
        if self.level not in LEVELS:
            raise ValueError(f"unknown level {self.level!r}")
        if self.urgency is not None and self.urgency not in URGENCIES:
            raise ValueError(f"unknown urgency {self.urgency!r}")
        if self.uncut is None:
            uncut = (clean_text(self.title, _UNCUT_MAX), clean_text(self.body, _UNCUT_MAX))
            object.__setattr__(self, "uncut", uncut)
        title = clean_text(self.title, TITLE_MAX)
        if not title:
            raise ValueError("a notification needs a title")
        object.__setattr__(self, "title", title)
        object.__setattr__(self, "body", clean_text(self.body, BODY_MAX))
        object.__setattr__(self, "deep_link", check_deep_link(self.deep_link))
        if self.portfolio_id is None and self.audience.kind == "owner":
            object.__setattr__(self, "portfolio_id", self.audience.portfolio_id or None)
        if self.dedupe_key is not None:
            key = self.dedupe_key.strip()
            if not key or len(key) > DEDUPE_KEY_MAX:
                raise ValueError("dedupe_key must be 1-200 characters")
            object.__setattr__(self, "dedupe_key", key)
        if self.urgency is None:
            object.__setattr__(self, "urgency", default_urgency(self.category, self.level))

    @property
    def ttl_seconds(self) -> int:
        return TTL_SECONDS[self.category]


@dataclass(frozen=True)
class Message:
    """One notification as a channel sends it."""

    notification_id: int | None
    user_id: str
    category: Category
    level: NotificationLevel
    urgency: Urgency
    title: str
    body: str
    deep_link: str | None
    dedupe_key: str | None
    ttl_seconds: int
    #: >1 when this message is a quiet-hours digest of that many notifications.
    digest_count: int = 1
    #: The feed row this message is about, marked read when it is opened.
    alert_id: int | None = None
    #: The strategy it is about, which a chat may mute.
    strategy_id: str | None = None
    #: The categories a quiet-hours digest holds. Empty: just ``category``.
    covers: tuple[str, ...] = ()
    #: The console language of the person it goes to, for the words a channel
    #: adds itself (a button, a footer). ``None``: English.
    language: str | None = None

    def words(self, text: str) -> str:
        return translated("notifications", text, self.language)

    @property
    def categories(self) -> tuple[str, ...]:
        return self.covers or (self.category,)

    @property
    def open_link(self) -> str | None:
        """``deep_link`` with the feed row's id, for the channels a person
        opens the console from. The console then marks that row read
        (REQ-NOTIF-FEED-11)."""
        if self.deep_link is None or self.alert_id is None:
            return self.deep_link
        path, mark, fragment = self.deep_link.partition("#")
        joiner = "&" if "?" in path else "?"
        return f"{path}{joiner}{OPENED_PARAM}={self.alert_id}{mark}{fragment}"

    @property
    def topic(self) -> str | None:
        return push_topic(self.dedupe_key)

    @classmethod
    def digest(
        cls,
        user_id: str,
        count: int,
        ttl_seconds: int,
        covers: tuple[str, ...] = (),
        *,
        burst: bool = False,
    ) -> Message:
        """Many notifications as one message: held by quiet hours, or a
        ``burst`` of one category in a few minutes (REQ-NOTIF-ROUTE-12)."""
        if burst:
            title = f"{count} more notifications"
            body = "Many came in a few minutes, so they arrive as one message. Open Stonks to see them."
        else:
            title = f"{count} notifications while you were away"
            body = "Open Stonks to see them."
        return cls(
            notification_id=None,
            user_id=user_id,
            category="system",
            level="info",
            urgency="normal",
            title=title,
            body=body,
            deep_link="/notifications",
            dedupe_key=None,
            ttl_seconds=ttl_seconds,
            digest_count=count,
            covers=covers,
        )
