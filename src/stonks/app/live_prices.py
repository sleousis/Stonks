"""The latest price for the pages: holdings, watchlists, an instrument and
the order ticket (REQ-LEAD-LIVE-5, -6, -8, -9).

Two sources, both in memory:

- the app's one stream (``stream_host.feed``), for the holder of the data
  key, and for everyone once an admin recorded that the vendor agreed in
  writing (:mod:`stonks.streaming.access`);
- a person's own broker login (:mod:`stonks.app.personal_prices`), for that
  person alone.

Where both know a ticker the newer price shows. A price here is for the eye
and never changes a stored figure (REQ-LEAD-LIVE-7).

A page says which tickers it shows (:meth:`LivePricesService.latest`), again
every minute while it is open. That is what the console event stream then
sends that person (:meth:`changes`), and a ticker nobody follows yet joins
the stream while someone looks at it. What a person has open is kept in
memory and never told to anyone else.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, Field

from stonks.accounts import AuditLog
from stonks.app.errors import ValidationError
from stonks.app.personal_prices import PersonalPrices
from stonks.app.serialize import UtcDatetime
from stonks.auth.policy import Permission, require
from stonks.core.clock import SYSTEM_CLOCK, Clock
from stonks.logging import get_logger
from stonks.streaming.access import (
    VENDORS,
    key_holder,
    latest_answer,
    people_with_live,
    record_answer,
)

if TYPE_CHECKING:
    from stonks.app.context import AppContext
    from stonks.app.stream_host import StreamHostService
    from stonks.auth.principal import Principal
    from stonks.streaming.feed import LivePrice

_log = get_logger("stonks.app.live_prices")

#: The most tickers one page asks for (a watchlist holds up to 200).
MAX_TICKERS = 200
#: A page asks again every minute. After this long without a word it closed.
LOOK_SECONDS = 150.0
#: How long the answer to "may this person see the stream" is kept.
ALLOWED_SECONDS = 5.0


class LivePriceView(BaseModel):
    ticker: str
    #: In the unit the lake quotes the ticker in (``GBX`` for pence).
    price: float
    #: When the market made this price.
    at: UtcDatetime
    #: ``stream``: the install's data vendor. ``broker``: your own broker login.
    origin: Literal["stream", "broker"]
    #: The one venue the price comes from (``Cboe``), null when the whole
    #: market or several venues.
    venue: str | None = None


class LatestPriceView(BaseModel):
    ticker: str
    #: ``GBX`` for pence. Null when unknown.
    currency: str | None = None
    #: Null: no live price for you now, so show ``close``.
    live: LivePriceView | None = None
    #: The last stored daily close and its day.
    close: float | None = None
    close_on: date | None = None
    #: Whether the ticker's market is open now. In market hours a live price
    #: older than ``live_seconds`` is not live any more.
    market_open: bool = False


class LatestPricesView(BaseModel):
    server_time: UtcDatetime
    #: Whether live prices can reach you at all, from the install's stream
    #: or your own broker login.
    available: bool
    #: A price this many seconds old no longer counts as live.
    live_seconds: int
    prices: list[LatestPriceView]


#: Nothing reads as live after this long without an update in market hours.
LIVE_SECONDS = 60


class LivePriceAnswerRequest(BaseModel):
    answer: Literal["agreed", "refused"]
    answered_on: date = Field(description="the date on the vendor's written answer")
    note: str = Field(min_length=1, max_length=500, description="where the written answer is kept")


class LivePriceAnswerView(BaseModel):
    answer: Literal["agreed", "refused"]
    answered_on: date
    note: str
    recorded_at: UtcDatetime
    #: Who recorded it, by the name they show.
    recorded_by: str | None = None


class LivePriceAccessView(BaseModel):
    """Who sees the install's live prices (REQ-LEAD-LIVE-9)."""

    #: The vendor whose key the install streams with.
    source: str
    #: The name of the person who holds the data key. Null before the first
    #: admin exists.
    key_holder: str | None
    #: Null: no written answer is recorded.
    answer: LivePriceAnswerView | None
    #: True once the vendor agreed: every signed-in person sees live prices.
    everyone: bool
    #: False for a stream that is a broker's: its prices are never shared.
    can_be_shared: bool


@dataclass
class Cursor:
    """What one open console has been sent. Keep it between two calls of
    :meth:`LivePricesService.changes`."""

    stream: int = 0
    broker: int = 0
    #: The board object ``broker`` counts on: a new login starts at zero.
    board: object | None = None
    tickers: frozenset[str] = frozenset()


class LivePricesService:
    def __init__(
        self,
        ctx: AppContext,
        host: StreamHostService,
        *,
        personal: PersonalPrices | None = None,
        clock: Clock = SYSTEM_CLOCK,
    ) -> None:
        self._ctx = ctx
        self._host = host
        self._clock = clock
        self.personal = personal or PersonalPrices(ctx, self.looking_at, clock=clock)
        self._lock = threading.Lock()
        #: ``{person: {ticker: last asked}}`` on the monotonic clock.
        self._looks: dict[str, dict[str, float]] = {}
        #: Who may see the stream, read once for everyone (``_may_stream``).
        self._access_lock = threading.Lock()
        self._allowed: frozenset[str] = frozenset()
        self._allowed_at: float | None = None

    # ---- what people have open --------------------------------------------------------

    def looking_at(self, user_id: str) -> frozenset[str]:
        """The tickers on the person's open pages."""
        with self._lock:
            return frozenset(self._fresh(user_id))

    def looking(self) -> dict[str, list[str]]:
        """What everyone has open, the last opened first, for the stream's
        choice of symbols."""
        with self._lock:
            return {
                user: sorted(fresh, key=lambda t: (-fresh[t], t))
                for user in list(self._looks)
                if (fresh := self._fresh(user))
            }

    def _fresh(self, user_id: str) -> dict[str, float]:
        since = time.monotonic() - LOOK_SECONDS
        fresh = {t: at for t, at in self._looks.get(user_id, {}).items() if at >= since}
        if fresh:
            self._looks[user_id] = fresh
        else:
            self._looks.pop(user_id, None)
        return fresh

    def _look(self, user_id: str, tickers: Sequence[str]) -> None:
        now = time.monotonic()
        with self._lock:
            mine = self._fresh(user_id)
            new = [t for t in tickers if t not in mine]
            mine.update(dict.fromkeys(tickers, now))
            # a person who opens page after page keeps the newest
            newest = sorted(mine, key=lambda t: -mine[t])[:MAX_TICKERS]
            self._looks[user_id] = {t: mine[t] for t in newest}
        self.personal.look(user_id)
        if new and self._may_stream(user_id):
            self._host.look_again()

    def sees_stream(self, principal: Principal | None) -> bool:
        """Whether the caller may read what the live stream wrote today, such
        as its minutes on a chart. The shell acts for the admin."""
        if principal is None:
            return False
        person = _person(principal)
        return person is None or self._may_stream(person)

    # ---- the prices --------------------------------------------------------------------------

    def latest(self, principal: Principal, tickers: Sequence[str]) -> LatestPricesView:
        """The newest price of each ticker the caller may see, with its last
        close. Remembers the tickers for :meth:`changes`."""
        require(principal, Permission.READ)
        wanted = list(dict.fromkeys(t.strip().upper() for t in tickers if t.strip()))
        if not wanted:
            raise ValidationError("name at least one ticker")
        if len(wanted) > MAX_TICKERS:
            raise ValidationError(f"ask for at most {MAX_TICKERS} tickers at once")
        person = _person(principal)
        if person is not None:
            self._look(person, wanted)
        live = self._visible(person, wanted)
        closes, currencies = self._closes(wanted)
        now = self._clock.now()
        return LatestPricesView(
            server_time=now,
            available=self._available(person),
            live_seconds=LIVE_SECONDS,
            prices=[
                LatestPriceView(
                    ticker=t,
                    currency=currencies.get(t),
                    live=live.get(t),
                    close=closes[t][0] if t in closes else None,
                    close_on=closes[t][1] if t in closes else None,
                    market_open=_market_open(t, now),
                )
                for t in wanted
            ],
        )

    def changes(self, principal: Principal, cursor: Cursor) -> list[LivePriceView]:
        """What moved on the caller's open pages since the last call with
        this ``cursor``. Cheap: one console asks twice a second."""
        person = _person(principal)
        tickers = self.looking_at(person) if person is not None else frozenset()
        if person is None or not tickers:
            return []
        added = tickers - cursor.tickers
        cursor.tickers = tickers
        moved: dict[str, LivePriceView] = {}
        if self._may_stream(person):
            board = self._host.feed.board
            cursor.stream, prices = board.since(cursor.stream, tickers)
            prices += [p for p in board.prices(sorted(added)).values() if p not in prices]
            for p in prices:
                _keep_newer(moved, _view(p, "stream"))
        mine = self.personal.board(person)
        if mine is not None:
            if cursor.board is not mine:
                cursor.board, cursor.broker = mine, 0
            cursor.broker, own = mine.since(cursor.broker, tickers)
            own += [p for p in mine.prices(sorted(added)).values() if p not in own]
            for p in own:
                _keep_newer(moved, _view(p, "broker"))
        return [moved[t] for t in sorted(moved)]

    def _visible(self, person: str | None, tickers: Collection[str]) -> dict[str, LivePriceView]:
        out: dict[str, LivePriceView] = {}
        if person is None:
            return out
        names = list(tickers)
        if self._may_stream(person):
            for p in self._host.feed.board.prices(names).values():
                _keep_newer(out, _view(p, "stream"))
        mine = self.personal.board(person)
        if mine is not None:
            for p in mine.prices(names).values():
                _keep_newer(out, _view(p, "broker"))
        return out

    def _available(self, person: str | None) -> bool:
        if person is None:
            return False
        if self.personal.gateway_of(person) is not None:
            return True
        return self._host.state in ("live", "no_symbols") and self._may_stream(person)

    def _may_stream(self, person: str) -> bool:
        """Read for everyone at once: with twenty pages open, a read each
        would have them all open the state file in the same moment."""
        with self._access_lock:
            now = time.monotonic()
            if self._allowed_at is None or now - self._allowed_at >= ALLOWED_SECONDS:
                source = self._ctx.settings.streaming.source
                with self._ctx.state() as state:
                    self._allowed = frozenset(people_with_live(state, source))
                self._allowed_at = now
            return person in self._allowed

    def _closes(self, tickers: list[str]) -> tuple[dict[str, tuple[float, date]], dict[str, str]]:
        """Last closes as the lake quotes them. A busy lake costs the closes,
        never the page."""
        from stonks.fx.units import quote_units
        from stonks.store.bars import prices_relation

        try:
            with self._ctx.lake() as lake:
                df = lake.sql(
                    "SELECT ticker, max(date) AS day, arg_max(close, date) AS close"
                    f" FROM {prices_relation(lake, tickers)} WHERE ticker = ANY(?)"
                    " AND close IS NOT NULL GROUP BY ticker",
                    [tickers],
                )
                units = quote_units(lake, tickers)
        except Exception as exc:
            _log.warning("live_prices.closes_unavailable", error=type(exc).__name__)
            return {}, {}
        closes: dict[str, tuple[float, date]] = {}
        for r in df.to_dict("records"):
            day: Any = r["day"]
            closes[str(r["ticker"])] = (
                float(r["close"]),
                day.date() if isinstance(day, datetime) else day,
            )
        return closes, units

    # ---- who may see them (REQ-LEAD-LIVE-9) -------------------------------------------------

    def access(self, principal: Principal) -> LivePriceAccessView:
        require(principal, Permission.SETTINGS_READ)
        source = self._ctx.settings.streaming.source
        with self._ctx.state() as state:
            answer = latest_answer(state, source)
            holder = key_holder(state)
            names = {
                str(r["id"]): str(r["display_name"])
                for r in state.sql("SELECT id, display_name FROM users")
            }
        by = answer.recorded_by.removeprefix("user:") if answer is not None else ""
        return LivePriceAccessView(
            source=source,
            key_holder=names.get(holder) if holder is not None else None,
            answer=LivePriceAnswerView(
                answer=answer.answer,
                answered_on=answer.answered_on,
                note=answer.note,
                recorded_at=answer.recorded_at,
                recorded_by=names.get(by),
            )
            if answer is not None
            else None,
            everyone=answer is not None and answer.answer == "agreed" and source in VENDORS,
            can_be_shared=source in VENDORS,
        )

    def record(
        self, principal: Principal, body: LivePriceAnswerRequest, *, ip: str | None = None
    ) -> LivePriceAccessView:
        """Write down what the vendor answered. Only an agreement opens the
        prices to others, and a later refusal closes them again."""
        require(principal, Permission.SETTINGS_MANAGE)
        source = self._ctx.settings.streaming.source
        with self._ctx.state() as state, state.transaction():
            try:
                record_answer(
                    state,
                    source=source,
                    answer=body.answer,
                    answered_on=body.answered_on,
                    note=body.note,
                    actor=principal.actor,
                    now=self._clock.now().astimezone(UTC),
                )
            except ValueError as exc:
                raise ValidationError(str(exc)) from exc
            AuditLog(state).record(
                principal.actor,
                "live_prices.vendor_answer",
                "data_source",
                source,
                details={"answer": body.answer, "answered_on": body.answered_on.isoformat()},
                ip=ip,
            )
        with self._access_lock:
            self._allowed_at = None
        self._host.look_again()
        return self.access(principal)

    def stop(self) -> None:
        self.personal.stop()


def _person(principal: Principal) -> str | None:
    """A live price is for a person: the shell and the scheduler get closes."""
    return None if principal.scope.is_service else principal.user_id


def _view(price: LivePrice, origin: Literal["stream", "broker"]) -> LivePriceView:
    return LivePriceView(
        ticker=price.ticker, price=price.price, at=price.at, origin=origin, venue=price.venue
    )


def _keep_newer(out: dict[str, LivePriceView], view: LivePriceView) -> None:
    before = out.get(view.ticker)
    if before is None or view.at > before.at:
        out[view.ticker] = view


def _market_open(ticker: str, now: datetime) -> bool:
    from stonks.scheduling.calendar import UnknownCalendarError, calendar_for_ticker

    try:
        return calendar_for_ticker(ticker).is_open_at(now)
    except (UnknownCalendarError, ValueError):
        return False
