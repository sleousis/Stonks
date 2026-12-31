"""``[streaming]`` settings (roadmap 21.1). On by default (owner decision
LEAD7), inside ``stonks serve``, where the app picks the symbols itself.

Example::

    [streaming]
    enabled = true
    source = "eodhd"
    tickers = ["AAPL.US", "MSFT.US", "BTC-USD.CC"]

    [streaming.eodhd]
    quotes = true

    [streaming.record]
    enabled = true
    dir = "data/streams"

    [streaming.monitor]
    deadman_minutes = 5

No key lives here. The EODHD key comes from ``EODHD_API_KEY`` (the same
one the REST ingest reads) and the IBKR login stays in the gateway.
"""

from __future__ import annotations

from typing import Any, Literal, cast

from pydantic import BaseModel, ConfigDict, Field, model_validator

BarMode = Literal["auto", "trades", "quotes"]

#: The exchanges the vendor names on its one European feed. A listing can
#: still be missing there: the feed carries a part of each exchange.
EODHD_EUROPE: tuple[str, ...] = (
    "LSE", "XETRA", "AS", "PA", "BR", "LS", "MI", "MC", "ST", "CO", "HE", "OL", "VI", "WAR",
)  # fmt: skip
#: Ticker suffix to EODHD feed.
EODHD_FEEDS: dict[str, str] = {
    "US": "us",
    **dict.fromkeys(EODHD_EUROPE, "eu"),
    "CC": "crypto",
    "FOREX": "forex",
}

_SECRET_KEYS = ("api_key", "api_token", "token", "password")


def _refuse_secrets(data: Any) -> Any:
    if not isinstance(data, dict):
        return data
    table = cast("dict[str, Any]", data)
    found = [k for k in _SECRET_KEYS if k in table]
    if found:
        raise ValueError(
            f"{', '.join(found)} must not be set in [streaming]: keys come from the environment"
        )
    return table


class StreamBackoffSettings(BaseModel):
    """Growing waits between tries: ``initial * multiplier ** n``, capped at
    ``max``, each spread by up to ``jitter`` of itself."""

    model_config = ConfigDict(extra="forbid")

    initial_seconds: float = Field(default=1.0, gt=0)
    max_seconds: float = Field(default=60.0, gt=0)
    multiplier: float = Field(default=2.0, ge=1.0)
    jitter: float = Field(default=0.2, ge=0.0, le=1.0)


def _write_retry() -> StreamBackoffSettings:
    return StreamBackoffSettings(initial_seconds=5.0, max_seconds=60.0, jitter=0.0)


def _refill_retry() -> StreamBackoffSettings:
    return StreamBackoffSettings(initial_seconds=120.0, max_seconds=900.0, jitter=0.0)


class EodhdStreamSettings(BaseModel):
    """EODHD's websocket feeds. A ticker's suffix picks its feed."""

    model_config = ConfigDict(extra="forbid")

    url: str = "wss://ws.eodhistoricaldata.com/ws"
    #: Ticker suffix (``AAPL.US`` has ``US``) to EODHD feed name.
    feeds: dict[str, str] = Field(default_factory=lambda: dict(EODHD_FEEDS))
    #: Also subscribe US and European stocks to the ``us-quote`` and
    #: ``eu-quote`` feeds (bid and ask). The vendor counts a ticker on both
    #: feeds twice, so half as many tickers fit in the plan.
    quotes: bool = False
    open_timeout_seconds: float = Field(default=10.0, gt=0)
    #: The address beside the stream that serves a symbol's newest closed
    #: minutes, used to fill a gap in the same session (US and European
    #: stocks only).
    history_url: str = "https://ws.eodhistoricaldata.com/history"

    @model_validator(mode="before")
    @classmethod
    def _no_secrets(cls, data: Any) -> Any:
        return _refuse_secrets(data)


class IbkrStreamSettings(BaseModel):
    """Live prices through the IBKR adapter's market data snapshots."""

    model_config = ConfigDict(extra="forbid")

    #: The gateway to use (``[brokers.ibkr.gateways.<name>]``), else the only one.
    gateway: str | None = None
    #: Seconds between two snapshot requests.
    poll_seconds: float = Field(default=5.0, gt=0)


class ReplayStreamSettings(BaseModel):
    """Play a recording back as the source."""

    model_config = ConfigDict(extra="forbid")

    path: str = "data/streams"
    #: ``None`` replays as fast as possible, ``1.0`` at recorded speed.
    speed: float | None = Field(default=None, gt=0)


class StreamRecordSettings(BaseModel):
    """Save every event of a running stream to Parquet."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = False
    dir: str = "data/streams"
    #: A chunk file is written after this many events or seconds.
    chunk_events: int = Field(default=5000, ge=1)
    chunk_seconds: float = Field(default=60.0, gt=0)
    #: Day folders (one per UTC session day) older than this many days are
    #: removed when recording starts and at each new day. 0 keeps them all.
    retain_days: int = Field(default=30, ge=0)


class StreamMonitorSettings(BaseModel):
    """Engine monitoring (roadmap 21.3.4): the status row, its staleness and
    the engine dead-man."""

    model_config = ConfigDict(extra="forbid")

    #: Alert the operator when no bar close was dispatched for this long
    #: while the engine's market is open.
    deadman_minutes: int = Field(default=5, gt=0)
    #: An engine that has not written its status for this long is not live.
    stale_after_seconds: float = Field(default=120.0, gt=0)
    #: The engine writes its status at most this often.
    publish_seconds: float = Field(default=15.0, gt=0)


class StreamingSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: The install's one switch for live prices, also in the console
    #: (System settings). Without a key that includes the live stream the
    #: app runs on end-of-day prices and says so once.
    enabled: bool = True
    #: A registered streaming source (``python -m stonks.streaming sources``).
    source: str = "eodhd"
    #: Streamed besides the ones the app picks itself (orders, holdings,
    #: intraday portfolios, price alerts, watchlists).
    tickers: list[str] = Field(default_factory=list)
    #: The most symbols one stream subscribes (vendor connection limits: an
    #: EODHD websocket takes 50 by default). It counts subscriptions as the
    #: vendor does: a ticker with trades and quotes takes two. Extra tickers
    #: are refused with a logged reason and shown in the stream status.
    max_symbols: int = Field(default=50, ge=1)
    #: Run the ingest quality checks (``[ingest.quality]``) on streamed bars.
    #: Rejected bars go to ``quarantined_bars``, never to the bars.
    quality: bool = True
    #: A tick stamped more than this far ahead of the clock is dropped and
    #: counted (a vendor clock that runs ahead, a bad timestamp). ``None``
    #: turns the check off (a replay on a clock it does not drive).
    future_tolerance_seconds: float | None = Field(default=5.0, ge=0)
    #: Run the stream inside ``stonks serve``, writing bars through the
    #: app's ``lake_write`` lane, so it works beside the app on the DuckDB
    #: bar table. Off: ``python -m stonks.streaming run`` owns the lake.
    run_in_app: bool = True
    #: The exchange calendar of the startup gap, and of a ticker whose own
    #: exchange has no known calendar. A feed is judged silent on the
    #: calendars of its tickers.
    calendar: str = "XNYS"
    #: ``trades`` builds bars from trades only, ``quotes`` from the last
    #: price or the mid, ``auto`` from trades, and from quotes for tickers
    #: that never traded on the stream (forex, IBKR snapshots).
    bar_mode: BarMode = "auto"
    #: Build bars from delayed quotes too (an IBKR paper account often has
    #: only delayed data). Such bars are marked delayed: they never reach
    #: the lake and the engine's stale-price guard counts them as
    #: ``delayed_lag_seconds`` old. Off: delayed quotes build no bars.
    accept_delayed_quotes: bool = False
    #: How far a delayed feed runs behind the market (IBKR: 15 minutes).
    delayed_lag_seconds: float = Field(default=900.0, ge=0)
    #: While delayed bars are kept out of the lake, the REST backfill fills
    #: their minutes this often, so strategies that read the lake see them.
    delayed_backfill_seconds: float = Field(default=300.0, gt=0)
    #: A bar closes this long after its minute ends, for late ticks.
    bar_grace_seconds: float = Field(default=2.0, ge=0)
    #: Closed bars are written after this many seconds or bars.
    flush_seconds: float = Field(default=5.0, gt=0)
    flush_bars: int = Field(default=500, ge=1)
    #: How long a failed bar write waits before the next try (a busy write
    #: lane, a full disk). Its bars stay buffered.
    write_retry: StreamBackoffSettings = Field(default_factory=_write_retry)
    #: A source yields a heartbeat after this long without data.
    heartbeat_seconds: float = Field(default=5.0, gt=0)
    #: No data from a feed for this long while its market is open counts as a
    #: disconnect.
    stale_after_seconds: float = Field(default=60.0, gt=0)
    #: Fill a gap from the REST intraday ingest once data flows again.
    backfill: bool = True
    #: The REST source for backfills (``--source`` ids of the ingest).
    backfill_source: str = "eodhd"
    #: Shorter gaps are not backfilled.
    min_gap_seconds: float = Field(default=60.0, ge=0)
    #: A gap is backfilled this long after data flows again, so the vendor
    #: has finished the minute the stream came back in.
    backfill_delay_seconds: float = Field(default=120.0, ge=0)
    #: A gap in a ticker's running session is asked for again after this
    #: long, doubling up to the longest wait, until the source served it
    #: (REQ-LEAD-LIVE-10). The ticker opens nothing meanwhile.
    gap_retry_seconds: float = Field(default=30.0, gt=0)
    gap_retry_max_seconds: float = Field(default=300.0, gt=0)
    #: The same through the REST ingest, for tickers whose stream serves no
    #: recent minutes. It costs vendor calls, so it waits longer.
    gap_rest_retry_seconds: float = Field(default=900.0, gt=0)
    #: How long a failed backfill waits before the next try. Every gap still
    #: open is asked for in one call, only for the tickers that miss bars.
    refill_retry: StreamBackoffSettings = Field(default_factory=_refill_retry)
    #: A gap is given up this long after it ended (a US session is 6.5 hours).
    #: It stays counted as open in the stream status.
    refill_retry_hours: float = Field(default=8.0, ge=0)
    #: How long a lost connection waits before the next try.
    backoff: StreamBackoffSettings = Field(default_factory=StreamBackoffSettings)
    eodhd: EodhdStreamSettings = Field(default_factory=EodhdStreamSettings)
    ibkr: IbkrStreamSettings = Field(default_factory=IbkrStreamSettings)
    replay: ReplayStreamSettings = Field(default_factory=ReplayStreamSettings)
    record: StreamRecordSettings = Field(default_factory=StreamRecordSettings)
    monitor: StreamMonitorSettings = Field(default_factory=StreamMonitorSettings)

    @model_validator(mode="before")
    @classmethod
    def _no_secrets(cls, data: Any) -> Any:
        return _refuse_secrets(data)
