"""CalendarFeedService: a person's calendar as an iCalendar feed
(REQ-UNIV-CAL-17, REQ-UNIV-CAL-23).

A calendar app subscribes to a URL and cannot sign in, so the URL carries
a token. The token

- reads this one feed and nothing else: it is not an API token, the API
  never accepts it as a credential, and no write takes it;
- is stored only as its SHA-256 and shown once, when it is made;
- is revocable: a new one replaces the old one, and revoking stops the URL
  at once;
- dies with its owner: a disabled or deleted account's feed is a 404.

The feed lists the earnings and ex-dividend dates of what the person holds
and watches, a week back to 90 days ahead, by ticker only: never a
quantity or an amount (:mod:`stonks.calendars.ical`).
"""

from __future__ import annotations

import secrets
from collections.abc import Callable
from datetime import datetime, timedelta

from pydantic import BaseModel

from stonks.app.context import AppContext
from stonks.app.serialize import UtcDatetime
from stonks.auth.credentials import hash_secret
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal
from stonks.calendars.ical import feed_text
from stonks.calendars.models import DividendEvent, EarningsEvent
from stonks.calendars.store import CalendarStore
from stonks.calendars.tracking import tracked_tickers
from stonks.core.clock import SYSTEM_CLOCK

#: Where the feed is served; the token and ``.ics`` follow.
FEED_PATH = "/api/calendar-feed/"
#: Days before today the feed still lists, and days ahead.
DAYS_BACK = 7
DAYS_AHEAD = 90
#: Most events of each kind one feed carries.
MAX_FEED_EVENTS = 2000
#: The calendar's name in the subscriber's app.
FEED_NAME = "Stonks: earnings and dividends"


class CalendarFeedView(BaseModel):
    #: A feed URL is live.
    active: bool
    created_at: UtcDatetime | None = None
    #: The last time a calendar app read the feed.
    last_read_at: UtcDatetime | None = None


class CalendarFeedCreated(BaseModel):
    #: The path of the feed, token included. Shown once: only a hash is kept.
    path: str
    #: The full URL when ``[notify.outbox] public_base_url`` is set; the
    #: console otherwise puts its own origin in front of ``path``.
    url: str | None = None
    created_at: UtcDatetime


def _utcnow() -> datetime:
    return SYSTEM_CLOCK.now()


def _parse(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


class CalendarFeedService:
    def __init__(self, context: AppContext, *, clock: Callable[[], datetime] = _utcnow) -> None:
        self._ctx = context
        self._clock = clock

    def status(self, principal: Principal) -> CalendarFeedView:
        require(principal, Permission.READ)
        with self._ctx.state() as state:
            rows = state.sql(
                "SELECT created_at, last_read_at FROM calendar_feeds"
                " WHERE user_id = ? AND revoked_at IS NULL ORDER BY created_at DESC LIMIT 1",
                [principal.user_id],
            )
        if not rows:
            return CalendarFeedView(active=False)
        return CalendarFeedView(
            active=True,
            created_at=_parse(rows[0]["created_at"]),
            last_read_at=_parse(rows[0]["last_read_at"]),
        )

    def create(self, principal: Principal) -> CalendarFeedCreated:
        """A new feed URL; any older one stops working."""
        require(principal, Permission.NOTIFICATIONS_MANAGE)
        token = secrets.token_urlsafe(32)
        now = self._clock().isoformat()
        with self._ctx.state() as state, state.transaction():
            state.execute(
                "UPDATE calendar_feeds SET revoked_at = ? WHERE user_id = ? AND revoked_at IS NULL",
                [now, principal.user_id],
            )
            state.execute(
                "INSERT INTO calendar_feeds (id, user_id, token_hash, created_at)"
                " VALUES (?, ?, ?, ?)",
                [f"cf_{secrets.token_hex(6)}", principal.user_id, hash_secret(token), now],
            )
        path = f"{FEED_PATH}{token}.ics"
        base = self._public_base_url()
        return CalendarFeedCreated(
            path=path,
            url=f"{base.rstrip('/')}{path}" if base else None,
            created_at=datetime.fromisoformat(now),
        )

    def revoke(self, principal: Principal) -> None:
        """Stop the feed URL. Always allowed for your own feed."""
        require(principal, Permission.READ)
        with self._ctx.state() as state:
            state.execute(
                "UPDATE calendar_feeds SET revoked_at = ? WHERE user_id = ? AND revoked_at IS NULL",
                [self._clock().isoformat(), principal.user_id],
            )

    def feed(self, token: str) -> str | None:
        """The feed text for a live token, else ``None`` (unknown, revoked,
        or its owner is disabled or deleted)."""
        if not token or len(token) > 200:
            return None
        now = self._clock()
        with self._ctx.state() as state:
            rows = state.sql(
                "SELECT f.id, f.user_id FROM calendar_feeds f JOIN users u ON u.id = f.user_id"
                " WHERE f.token_hash = ? AND f.revoked_at IS NULL"
                " AND u.status = 'active' AND u.deleted_at IS NULL",
                [hash_secret(token)],
            )
            if not rows:
                return None
            tickers = tracked_tickers(state, rows[0]["user_id"])
            state.execute(
                "UPDATE calendar_feeds SET last_read_at = ? WHERE id = ?",
                [now.isoformat(), rows[0]["id"]],
            )
        earnings, dividends = self.events(tickers, now)
        return feed_text(earnings, dividends, now=now, name=FEED_NAME)

    def events(
        self, tickers: list[str], now: datetime
    ) -> tuple[list[EarningsEvent], list[DividendEvent]]:
        """The earnings and ex-dividend events of ``tickers`` in the feed
        window (also what the Google push writes)."""
        if not tickers:
            return [], []
        start = now.date() - timedelta(days=DAYS_BACK)
        end = now.date() + timedelta(days=DAYS_AHEAD)
        with self._ctx.lake() as lake:
            store = CalendarStore(lake)
            earnings = store.earnings(start, end, tickers=tickers)[:MAX_FEED_EVENTS]
            dividends = store.dividends(start, end, tickers=tickers)[:MAX_FEED_EVENTS]
        return earnings, dividends

    @staticmethod
    def _public_base_url() -> str | None:
        from stonks.notify.settings import NotifySettings

        try:
            return NotifySettings.from_env().outbox.public_base_url
        except Exception:
            return None
