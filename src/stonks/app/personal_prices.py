"""Live prices from a person's own broker login (REQ-LEAD-LIVE-8).

A person who signed in to their own IBKR gateway pays for its market data,
billed to them, so its prices are theirs alone. :class:`PersonalPrices`
keeps one :class:`~stonks.streaming.feed.LivePriceBoard` per person, in
memory only: nothing here reaches the lake, the shared stream, another
person's page or another person's portfolio.

The gateway is read only while its person looks at prices: a reader thread
starts when they open a page with tickers on it, asks for those tickers
through the ``stream`` role (read only, its own API client id) and ends
soon after they leave, so the login is free for the tick. A shared gateway
of the admin is nobody's own login and is never read here.

A snapshot is stamped with the moment it was asked for, also long after the
close, so prices count only while the ticker's market is open.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Collection, Mapping
from dataclasses import replace
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, Protocol

from stonks.core.clock import SYSTEM_CLOCK, Clock
from stonks.core.stream import QuoteTick
from stonks.logging import get_logger
from stonks.streaming.feed import LivePriceBoard

if TYPE_CHECKING:
    from stonks.app.context import AppContext
    from stonks.execution.brokers.base import Quote

_log = get_logger("stonks.app.personal_prices")

SOURCE = "ibkr"
#: A gateway that did not answer is left alone this long.
RETRY_AFTER = timedelta(minutes=1)
#: The most tickers asked for at once: one page of holdings or a watchlist.
MAX_TICKERS = 50
#: Longest wait for the readers at app stop.
STOP_TIMEOUT_SECONDS = 10.0


class QuoteReader(Protocol):
    def quotes(self, tickers: Any) -> Mapping[str, Quote]: ...

    def close(self) -> None: ...


#: ``gateway name -> a connection to it``.
Connect = Callable[[str], QuoteReader]


class _Reader:
    """One person's gateway, read on its own thread."""

    def __init__(self, gateway: str) -> None:
        self.gateway = gateway
        self.stop = threading.Event()
        self.thread: threading.Thread | None = None


class PersonalPrices:
    def __init__(
        self,
        ctx: AppContext,
        looking: Callable[[str], Collection[str]],
        *,
        connect: Connect | None = None,
        clock: Clock = SYSTEM_CLOCK,
    ) -> None:
        self._ctx = ctx
        #: The tickers a person has open now, empty once they left.
        self._looking = looking
        self._connect = connect or self._open_gateway
        self._clock = clock
        self._lock = threading.Lock()
        self._boards: dict[str, LivePriceBoard] = {}
        self._readers: dict[str, _Reader] = {}
        self._retry_at: dict[str, datetime] = {}
        self._closing = False

    # ---- whose gateway ----------------------------------------------------------------

    def gateway_of(self, user_id: str) -> str | None:
        """The person's own gateway, a live one before a paper one."""
        gateways = self._ctx.settings.brokers.ibkr.gateways
        own = [(gw.mode != "live", name) for name, gw in gateways.items() if gw.owner == user_id]
        return min(own)[1] if own else None

    def _open_gateway(self, gateway: str) -> QuoteReader:
        from stonks.execution.brokers.ibkr.factory import connect_ibkr

        return connect_ibkr(
            self._ctx.settings.brokers.ibkr, gateway=gateway, role="stream", clock=self._clock
        )

    # ---- for the person's pages ---------------------------------------------------------

    def board(self, user_id: str) -> LivePriceBoard | None:
        """This person's prices, ``None`` for someone without a login of
        their own."""
        return self._boards.get(user_id) if self.gateway_of(user_id) is not None else None

    def look(self, user_id: str) -> None:
        """The person opened a page with prices: read their gateway while
        they stay."""
        gateway = self.gateway_of(user_id)
        if gateway is None:
            return
        with self._lock:
            if self._closing:
                return
            running = self._readers.get(user_id)
            if running is not None and running.thread is not None and running.thread.is_alive():
                if running.gateway == gateway:
                    return
                running.stop.set()
            wait = self._retry_at.get(user_id)
            if wait is not None and self._clock.now() < wait:
                return
            # a new login starts with no prices of the old one
            board = self._boards[user_id] = LivePriceBoard(coverage=lambda _ticker: "full")
            reader = self._readers[user_id] = _Reader(gateway)
            reader.thread = threading.Thread(
                target=self._read,
                args=(user_id, reader, board),
                name="stonks-own-prices",
                daemon=True,
            )
            reader.thread.start()

    def stop(self, timeout: float = STOP_TIMEOUT_SECONDS) -> None:
        with self._lock:
            self._closing = True
            readers = list(self._readers.values())
        for reader in readers:
            reader.stop.set()
        for reader in readers:
            if reader.thread is not None:
                reader.thread.join(timeout)

    # ---- the reader -------------------------------------------------------------------------

    def _read(self, user_id: str, reader: _Reader, board: LivePriceBoard) -> None:
        source: QuoteReader | None = None
        try:
            source = self._connect(reader.gateway)
            while not reader.stop.is_set() and self.gateway_of(user_id) == reader.gateway:
                tickers = sorted(self._looking(user_id))[:MAX_TICKERS]
                if not tickers:
                    break
                self._poll(source, tickers, board)
                reader.stop.wait(self._ctx.settings.streaming.ibkr.poll_seconds)
        except Exception as exc:  # the person reads closes instead, never an error page
            self._retry_at[user_id] = self._clock.now() + RETRY_AFTER
            _log.warning("personal_prices.failed", gateway=reader.gateway, error=str(exc))
        finally:
            board.clear()
            if source is not None:
                try:
                    source.close()
                except Exception as exc:
                    _log.warning("personal_prices.close_failed", error=str(exc))

    def _poll(self, source: QuoteReader, tickers: list[str], board: LivePriceBoard) -> None:
        now = self._clock.now()
        wanted = [t for t in tickers if _open(t, now)]
        if not wanted:
            return
        answer = source.quotes(wanted)
        scales = self._scales(list(answer))
        for ticker, quote in answer.items():
            if ticker not in wanted:
                continue
            tick = QuoteTick(
                ticker,
                quote.as_of if quote.as_of.tzinfo is not None else _utc(quote.as_of),
                bid=quote.bid,
                ask=quote.ask,
                last=quote.last,
                delayed=quote.delayed,
                source=SOURCE,
            )
            scale = scales.get(ticker, 1.0)
            if scale != 1.0:  # the broker says pounds where the lake says pence
                tick = replace(
                    tick,
                    bid=_per(tick.bid, scale),
                    ask=_per(tick.ask, scale),
                    last=_per(tick.last, scale),
                )
            board.on_event(tick)

    def _scales(self, tickers: list[str]) -> dict[str, float]:
        from stonks.fx.units import price_scales

        if not tickers:
            return {}
        with self._ctx.lake() as lake:
            return price_scales(lake, tickers)


def _utc(when: datetime) -> datetime:
    from datetime import UTC

    return when.replace(tzinfo=UTC)


def _per(value: float | None, scale: float) -> float | None:
    return None if value is None else round(value / scale, 6)


def _open(ticker: str, now: datetime) -> bool:
    from stonks.scheduling.calendar import UnknownCalendarError, calendar_for_ticker

    try:
        return calendar_for_ticker(ticker).is_open_at(now)
    except (UnknownCalendarError, ValueError):
        return False
