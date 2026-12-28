"""``[engine]`` settings: the intraday engine process (roadmap 21.2.5).

Example::

    [engine]
    enabled = true
    universe = ["AAPL.US", "MSFT.US"]

    [[engine.books]]
    id = "orb"
    portfolio_id = "pf_intraday"
    strategies = ["opening_range_breakout"]
    broker = "simulated"
    initial_cash = 100000
    sessions = { flatten_at_close = true, flatten_minutes = 5 }

Everything is off by default: the scheduler jobs ``engine_start`` and
``engine_stop`` skip while ``enabled = false``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from stonks.engine.sessions import SessionRules
from stonks.portfolio.settings import ConstructionSettings

EngineBrokerKind = Literal["simulated", "ibkr"]
#: What a stop during the session does with orders working at a broker.
StopOrdersPolicy = Literal["cancel", "cancel_openings", "keep"]


def strategy_base(name: str) -> str:
    """The strategy behind an engine book's entry. ``intraday_orb@AAPL.US``
    is ``intraday_orb`` trading AAPL.US: the intraday strategies trade one
    ticker each, so a book on several tickers runs one of each."""
    return name.partition("@")[0]


class EngineBookSettings(BaseModel):
    """One intraday book: a portfolio, its strategies and its broker."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, pattern=r"^[A-Za-z0-9_.-]+$")
    #: The portfolio its orders and fills belong to in the ledger.
    portfolio_id: str = Field(min_length=1)
    #: Registry strategy ids (their stored params) or catalog names
    #: (defaults), with ``@TICKER`` to trade another ticker with it.
    strategies: list[str] = Field(min_length=1)
    broker: EngineBrokerKind = "simulated"
    #: Starting cash of a simulated book. A restart rebuilds the book from
    #: this plus the ledger's fills.
    initial_cash: float = Field(default=100_000.0, gt=0)
    construction: ConstructionSettings = Field(default_factory=ConstructionSettings)
    sessions: SessionRules = Field(default_factory=SessionRules)
    #: The tickers this book owns in its portfolio (its sleeve, ADV10).
    #: Empty: every ticker of the engine universe, allowed only while no
    #: daily follow trades the same portfolio. When one does, the daily
    #: trading run leaves these tickers to the engine book.
    tickers: list[str] = Field(default_factory=list)
    #: The book's own daily loss limit: this far under the session's high it
    #: sends no new order. It only tightens the intraday rules every book
    #: runs under (``engine/book_defaults.py``).
    loss_limit: float | None = Field(default=None, gt=0.0, lt=1.0)
    #: Close every position too once the loss limit is reached.
    close_at_limit: bool = False

    @property
    def strategy_ids(self) -> list[str]:
        """The strategies without their tickers, each once."""
        return list(dict.fromkeys(strategy_base(s) for s in self.strategies))


class EngineSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: The install's switch for intraday trading, also in the console (System
    #: settings). Without an intraday portfolio nothing runs.
    enabled: bool = True
    #: Run the engine inside ``stonks serve`` (REQ-ADV-STREAM-13): it trades
    #: on the app's own stream and a copy of the bars in memory, so it works
    #: beside the app on the DuckDB bar table. The scheduler's
    #: ``engine_start`` and the console start it in the app. Off: a separate
    #: ``python -m stonks.engine run`` process opens the lake itself (the
    #: Parquet bar store beside the app).
    run_in_app: bool = True
    #: The decision bar (an intraday ``Interval`` code).
    interval: str = "1m"
    #: The calendar the scheduler jobs and the auto stop follow.
    calendar: str = "XNYS"
    #: The live stream source (``None``: ``[streaming].source``).
    source: str | None = None
    #: Tickers the engine decides on (``[]``: ``[streaming].tickers``).
    universe: list[str] = Field(default_factory=list)
    books: list[EngineBookSettings] = Field(default_factory=list)
    #: ``engine_start`` fires this many minutes before the open.
    start_before_open_minutes: int = Field(default=15, ge=0)
    #: ``engine_stop`` fires this many minutes after the close, and the
    #: process stops itself then too.
    stop_after_close_minutes: int = Field(default=10, ge=0)
    #: No new entries on a ticker whose last bar is older than this.
    stale_after_seconds: float | None = Field(default=180.0, gt=0)
    #: Read exchange halts (LULD pauses, regulatory halts) from the broker's
    #: feed on every bar close when a book trades at IBKR (ADV8). The
    #: stale-data gate above stays the second guard.
    halt_feed: bool = True
    #: Score threshold of the decision step.
    threshold: float = 0.0
    #: Control files (lock, stop request, log). Default: ``engine`` next
    #: to the state DB.
    control_dir: Path | None = None
    #: How long ``engine_stop`` waits for the process to exit.
    stop_timeout_seconds: float = Field(default=60.0, gt=0)
    #: All books should finish their decision step for one bar close
    #: within this many seconds. A breach is logged and counted
    #: (REQ-ADV-ENGINE-13). It never stops the engine.
    decision_budget_seconds: float = Field(default=5.0, gt=0)
    #: This many crashed or failed runs within ``crash_window_minutes``
    #: stop every further start, halt the engine books and alert the
    #: admins (REQ-ADV-PROC-9).
    crash_limit: int = Field(default=3, ge=1)
    crash_window_minutes: float = Field(default=10.0, gt=0)
    #: Orders still working at a broker when the engine stops during the
    #: session (REQ-ADV-PROC-10): ``cancel`` them all, ``cancel_openings``
    #: (closes go on working) or ``keep``. After the close every one ends,
    #: and a simulated book's orders always end with the process.
    on_stop_orders: StopOrdersPolicy = "cancel_openings"

    @model_validator(mode="after")
    def _unique_books(self) -> EngineSettings:
        ids = [b.id for b in self.books]
        dupes = sorted({i for i in ids if ids.count(i) > 1})
        if dupes:
            raise ValueError(f"duplicate engine book ids: {dupes}")
        pids = [b.portfolio_id for b in self.books]
        shared = sorted({p for p in pids if pids.count(p) > 1})
        if shared:
            raise ValueError(f"engine books must not share a portfolio: {shared}")
        return self


def control_dir_for(engine: EngineSettings, state_path: str | Path) -> Path:
    """Where the engine keeps its control files."""
    if engine.control_dir is not None:
        return Path(engine.control_dir)
    return Path(state_path).parent / "engine"
