"""Keep the live stream's raw trades and quotes of the chosen tickers
(REQ-LEAD-TICK-1).

A subscriber of the :class:`~stonks.streaming.runner.StreamRunner`. It keeps
trades and live quotes of ``[raw_trades] tickers``, never a delayed quote, and
writes them through a :class:`~stonks.streaming.recorder.StreamRecorder` into
the :class:`~stonks.raw_trades.store.RawTradeStore`.

After every file the oldest days go until the limits hold. When today's ticks
alone pass the size limit, or the disk is full, only this store stops: it
says so in the log, to the operator and in its status, and starts again with
the next day. The stream, its bars and the engine never notice.

The settings are read again every few seconds, so an admin's change in the
console works without a restart.

Two streams may run at once (the price stream and the engine's own). A ticker
is kept by the first of them that sees it, held by a lock file in the store,
so no trade is ever stored twice. The other takes over when that one ends.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal
from urllib.parse import quote

from stonks.core.clock import SYSTEM_CLOCK, Clock
from stonks.core.stream import QuoteTick, StreamEvent, TradeTick
from stonks.logging import get_logger
from stonks.raw_trades.settings import RawTradeSettings
from stonks.raw_trades.store import RawTradeStore
from stonks.store.filelock import FileLock
from stonks.streaming.recorder import StreamRecorder

if TYPE_CHECKING:
    from stonks.notify import Notification

_log = get_logger("stonks.raw_trades.keeper")

KeeperState = Literal["keeping", "off", "size_limit", "disk"]

#: How often the settings are read again.
SETTINGS_EVERY = timedelta(seconds=5)

_STOPPED: dict[KeeperState, str] = {
    "size_limit": (
        "Raw trades and quotes reached their limit of {gb:g} GB with today's data alone, so "
        "Stonks stopped keeping them for today. The price stream and everything else go on. "
        "Choose fewer tickers or raise the limit in System, Settings, Intraday."
    ),
    "disk": (
        "Raw trades and quotes could not be written, so Stonks stopped keeping them for today. "
        "The price stream and everything else go on. Free some disk space."
    ),
}


class RawTradeKeeper:
    def __init__(
        self,
        settings: Callable[[], RawTradeSettings],
        *,
        clock: Clock = SYSTEM_CLOCK,
        alert: Callable[[Notification], object] | None = None,
    ) -> None:
        self._read = settings
        self._clock = clock
        self._alert = alert
        self._settings = RawTradeSettings()
        self._read_at: datetime | None = None
        self._tickers: frozenset[str] = frozenset()
        self._store = RawTradeStore(self._settings.dir)
        self._recorder: StreamRecorder | None = None
        self._files_seen = 0
        #: The tickers this keeper holds, and those another stream keeps.
        self._mine: dict[str, FileLock] = {}
        self._elsewhere: set[str] = set()
        #: The UTC day a limit or a full disk stopped this store on.
        self._stopped_on: date | None = None
        self.state: KeeperState = "off"

    # ---- the stream -------------------------------------------------------------

    def __call__(self, event: StreamEvent) -> None:
        self._refresh()
        if not isinstance(event, (TradeTick, QuoteTick)) or event.ticker not in self._tickers:
            return
        if isinstance(event, QuoteTick) and event.delayed:
            return
        day = event.timestamp.astimezone(UTC).date()
        if self._stopped_on is not None:
            if day <= self._stopped_on:
                return
            self._stopped_on = None
        if not self._owns(event.ticker):
            return
        recorder = self._recorder or self._start()
        recorder.write(event)
        if len(recorder.files) != self._files_seen and recorder.stopped is None:
            self._files_seen = len(recorder.files)
            self._keep_limits(day)

    def close(self) -> None:
        """Write what is pending (the stream stops)."""
        if self._recorder is not None:
            self._recorder.close()
            self._recorder = None
        self._release()
        if self.state == "keeping":
            self._say("off")

    # ---- one keeper per ticker -----------------------------------------------------

    def _lock(self, ticker: str) -> FileLock:
        return FileLock(self._store.root / "locks" / f"{quote(ticker, safe='')}.lock", timeout=0)

    def _owns(self, ticker: str) -> bool:
        """Whether this keeper keeps ``ticker``. A ticker another stream
        keeps is asked for again with the next look at the settings."""
        if ticker in self._mine:
            return True
        if ticker in self._elsewhere:
            return False
        lock = self._lock(ticker)
        try:
            lock.acquire()
        except TimeoutError:
            self._elsewhere.add(ticker)
            return False
        except OSError as exc:  # the recorder meets the same disk and says so
            _log.warning("raw_trades.lock_failed", ticker=ticker, error=str(exc))
        self._mine[ticker] = lock
        return True

    def _release(self) -> None:
        for lock in self._mine.values():
            lock.release()
        self._mine = {}
        self._elsewhere = set()

    def _kept_elsewhere(self) -> bool:
        """Whether another stream keeps one of the chosen tickers now."""
        for ticker in self._tickers - self._mine.keys():
            try:
                with self._lock(ticker):
                    pass
            except TimeoutError:
                return True
            except OSError:
                continue
        return False

    # ---- settings ---------------------------------------------------------------

    def _refresh(self) -> None:
        now = self._clock.now()
        if self._read_at is not None and now - self._read_at < SETTINGS_EVERY:
            return
        self._read_at = now
        self._elsewhere.clear()
        try:
            settings = self._read()
        except Exception as exc:  # keep what we had
            _log.warning("raw_trades.settings_failed", error=str(exc))
            return
        if settings == self._settings:
            return
        if self._recorder is not None:
            self._recorder.close()  # the files so far keep their place
            self._recorder = None
        self._release()
        self._settings = settings
        self._store = RawTradeStore(settings.dir)
        self._stopped_on = None  # a new limit or a shorter list gets a new try
        self._tickers = frozenset(settings.tickers) if settings.keep else frozenset()
        self._say("keeping" if self._tickers else "off")

    def _start(self) -> StreamRecorder:
        cfg = self._settings
        self._recorder = StreamRecorder(
            cfg.dir,
            chunk_events=cfg.chunk_events,
            chunk_every=timedelta(seconds=cfg.chunk_seconds),
            clock=self._clock,
            on_stop=lambda reason: self._stop("disk", reason),
        )
        self._files_seen = 0
        if self.state != "keeping":
            self._say("keeping")
        return self._recorder

    # ---- limits -----------------------------------------------------------------

    def _keep_limits(self, today: date) -> None:
        cfg = self._settings
        self._store.prune(cfg.max_days, cfg.max_bytes, keep=today)
        used = self._store.usage().bytes
        if used > cfg.max_bytes:
            self._stop("size_limit", f"{used} bytes used of {cfg.max_bytes}")

    def _stop(self, state: KeeperState, detail: str) -> None:
        self._stopped_on = self._clock.now().astimezone(UTC).date()
        self._recorder = None
        self._say(state)
        _log.error("raw_trades.stopped", reason=state, detail=detail)
        if self._alert is None:
            return
        from stonks.notify import Notification

        try:
            self._alert(
                Notification(
                    level="warning",
                    title="Raw trades and quotes are no longer kept",
                    message=_STOPPED[state].format(gb=self._settings.max_gb),
                )
            )
        except Exception as exc:  # an alert never stops the stream
            _log.warning("raw_trades.alert_failed", error=str(exc))

    def _say(self, state: KeeperState) -> None:
        self.state = state
        if state == "off" and self._kept_elsewhere():
            return  # the other stream's word stands
        status: dict[str, Any] = {
            "state": state,
            "at": self._clock.now().astimezone(UTC).isoformat(),
            "tickers": sorted(self._tickers),
        }
        if self._settings.keep or state != "off":
            self._store.write_status(status)
