"""Does a heavy books read slow the production tick? (REQ-BOOKS-PERF-4)

    uv run python -m tools.benchmark books-tick [--count 50000 --ticks 4]

Seeds one portfolio with ``--count`` fills beside the books the tick trades,
then runs ticks in pairs on the same day layout: one alone, one while the
journal of the big book is read again and again in the same process. Pairs
swap their order, so a machine that warms up or slows down does not favour
either side. The report holds both medians and the slowdown between them.

Over the 10% bar prints a warning and still exits 0 (owner decision BOOKS4:
a benchmark warns and never blocks a release).
"""

from __future__ import annotations

import statistics
import sys
import threading
import time
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pandas as pd

#: How much longer a tick may take beside a books read (REQ-BOOKS-PERF-4).
SLOWDOWN_BAR = 0.10
#: Fills of the big book.
FILLS = 50_000


def seed_fills(state: Any, portfolio_id: str, names: Sequence[str], count: int) -> None:
    """``count`` fills as round trips of 10 shares over four years."""
    start = datetime(2022, 9, 1, 15, 0, tzinfo=UTC)
    step = timedelta(days=4 * 365) / max(1, count)
    orders, fills = [], []
    for i in range(count):
        # buy then sell of the same ticker, so half the fills close a trade
        ticker = names[(i // 2) % len(names)]
        side = "buy" if i % 2 == 0 else "sell"
        at = (start + i * step).isoformat()
        cid = f"books_{i:06d}"
        price = 100.0 + (i % 37) * 0.25
        orders.append((cid, ticker, side, 10.0, "market", "filled", at, at, portfolio_id))
        fills.append((cid, ticker, 10.0, price, 0.1, at, portfolio_id))
    with state.transaction():
        state.con.executemany(
            "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status,"
            " created_at, updated_at, portfolio_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            orders,
        )
        state.con.executemany(
            "INSERT INTO fills (order_client_id, ticker, quantity, price, fee, filled_at,"
            " portfolio_id) VALUES (?, ?, ?, ?, ?, ?, ?)",
            fills,
        )


class _Reader:
    """Reads the big book's journal over and over on its own thread."""

    def __init__(self, journal: Any, portfolio_id: str) -> None:
        self._journal, self._portfolio = journal, portfolio_id
        self._stop = threading.Event()
        self._started = threading.Event()
        self._thread = threading.Thread(target=self._run, name="books-read", daemon=True)
        self.seconds: list[float] = []
        self.error: BaseException | None = None

    def _run(self) -> None:
        try:
            while not self._stop.is_set():
                self._started.set()
                began = time.perf_counter()
                self._journal.trades(self._portfolio)
                self.seconds.append(time.perf_counter() - began)
        except BaseException as exc:
            self.error = exc

    def __enter__(self) -> _Reader:
        self._thread.start()
        self._started.wait(10)
        return self

    def __exit__(self, *_exc: object) -> None:
        self._stop.set()
        self._thread.join(120)


def bench_books_tick(
    count: int = FILLS,
    *,
    ticks: int = 6,
    n_strategies: int = 5,
    n_portfolios: int = 5,
    n_tickers: int = 30,
    keep: Path | None = None,
) -> dict[str, Any]:
    """Median seconds per tick alone and beside a journal read of a book of
    ``count`` fills, over ``ticks`` pairs."""
    from stonks.accounts import DEFAULT_OWNER_ID, Role, Scope
    from stonks.accounts.portfolios import PortfolioRepository
    from stonks.app.context import AppContext
    from stonks.app.journal import JournalService
    from stonks.app.services import Services
    from stonks.app.ticks import TickRequest
    from stonks.store.state import SqliteState
    from tools import benchmark as bench

    with bench.workdir(keep) as root:
        universe = bench.tickers(n_tickers)
        bench.seed_lake(root / "lake.duckdb", universe, 320)
        settings = bench.settings_for(root, universe)
        bench._seed_book(settings, universe, n_strategies, n_portfolios)
        with SqliteState(settings.state.path) as state:
            owner = Scope(user_id=DEFAULT_OWNER_ID, role=Role.ADMIN)
            big = PortfolioRepository(state).create(owner, name="big book").id
            seed_fills(state, big, universe, count)
        services = Services.create(AppContext(settings))
        services.start()
        journal = JournalService(services.context)
        days: list[date] = [
            d.date() for d in pd.bdate_range(end=date(2026, 9, 25), periods=2 * ticks + 1)
        ]
        alone: list[float] = []
        beside: list[float] = []
        reads: list[float] = []

        def tick(day: date) -> float:
            began = time.perf_counter()
            services.ticks.run(TickRequest(as_of=day))
            return time.perf_counter() - began

        def tick_beside(day: date) -> float:
            with _Reader(journal, big) as reader:
                seconds = tick(day)
            if reader.error is not None:
                raise reader.error
            reads.extend(reader.seconds)
            return seconds

        before = sys.getswitchinterval()
        sys.setswitchinterval(settings.api.switch_interval_ms / 1000)  # as `stonks serve` does
        try:
            journal.trades(big)  # warm-up: imports, caches
            services.ticks.run(TickRequest(as_of=days[0]))
            for pair in range(ticks):
                first, second = days[1 + 2 * pair], days[2 + 2 * pair]
                if pair % 2 == 0:
                    alone.append(tick(first))
                    beside.append(tick_beside(second))
                else:
                    beside.append(tick_beside(first))
                    alone.append(tick(second))
        finally:
            sys.setswitchinterval(before)
            services.shutdown()
        slowdown = statistics.median(beside) / statistics.median(alone) - 1.0
        return {
            "fills": count,
            "ticks": ticks,
            "tick_alone_seconds": round(statistics.median(alone), 3),
            "tick_beside_read_seconds": round(statistics.median(beside), 3),
            "journal_read_seconds": round(statistics.median(reads), 3),
            "journal_reads": len(reads),
            "slowdown": round(slowdown, 3),
            "bar": SLOWDOWN_BAR,
            "over_bar": slowdown > SLOWDOWN_BAR,
        }
