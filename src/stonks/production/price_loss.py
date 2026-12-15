"""What a portfolio may still do when prices stop coming (REQ-DATA-LOSS-2,
REQ-DATA-LOSS-4, owner decision DATA11; the plan is ``docs/vendor-loss.md``).

Two rules, both for new positions only. Closes always go out (P28).

- **No fresh price for a position.** A portfolio, paper or real money, that
  holds a ticker no source has a fresh price for opens nothing new. Its
  value rests on an old price, so every size and limit would too. Fresh is
  the tick's own window (``max_price_staleness_days``).
- **The real-money source is gone.** Real money opens only on bars of the
  sources in ``[production.live] price_sources`` (EODHD). :func:`watch_vendor`
  reads who wrote each series (``bar_series_writes``, REQ-DATA-STORE-13):

  - a market is *lost* when those sources gave no daily bar for its last
    full session. When every market a portfolio trades is lost the portfolio
    opens nothing (:attr:`VendorWatch.gone`). When one of several is lost,
    its tickers are held back;
  - a ticker whose newest bar came from another source (the
    ``[ingest.fallback]`` one) is held back, whatever its market.

  A series that names no source (stored before migration 031, or written
  untagged) is not judged: the freshness rules cover it.

The tick and manual orders ask when they decide (the ``price_loss`` trade
gate). Every other order path (tickets, algo slices, the intraday engine,
options) reads stored halts, so :func:`sync_vendor_halt` keeps an
``operational`` halt on new buys open on each real-money portfolio while the
source is gone, and closes it when the bars are back. The health run and the
tick both call it.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from typing import TYPE_CHECKING, Any

import pandas as pd

from stonks.core.options import is_option_id
from stonks.logging import get_logger
from stonks.production.halts import (
    Halt,
    clear_halt,
    halts_enabled,
    list_halts,
    notify_trip,
    trip_halt,
)
from stonks.store.bar_writes import UNKNOWN_SOURCE
from stonks.store.state import SqliteState

if TYPE_CHECKING:
    from stonks.production.health import HealthCheck
    from stonks.store.lake import DuckDBLake

__all__ = [
    "VENDOR_ACTOR",
    "MarketLoss",
    "PriceEvidence",
    "VendorWatch",
    "stale_positions",
    "stale_reason",
    "sync_real_money_halts",
    "sync_vendor_halt",
    "vendor_checks",
    "watch_book",
    "watch_vendor",
]

_log = get_logger("stonks.production.price_loss")

#: Who opens and closes the halt of a lost price source.
VENDOR_ACTOR = "service:vendor_loss"
#: A session nobody asked about is judged this long after its close: past
#: every market's gap between its close and the daily prices job.
SETTLE = timedelta(hours=24)
#: The scheduler action that asks for the day's prices.
PRICES_ACTION = "ingest_prices"
#: Tickers a reason names before "and N more".
MAX_NAMED = 5


@dataclass(frozen=True)
class MarketLoss:
    """A market with no bar from the real-money sources for ``due``."""

    market: str
    due: date
    #: The newest session those sources did give.
    newest: date


@dataclass(frozen=True)
class VendorWatch:
    sources: tuple[str, ...]
    #: The markets that could be judged.
    markets: frozenset[str] = frozenset()
    lost: tuple[MarketLoss, ...] = ()
    #: Tickers whose newest bar another source wrote, with that source.
    other_source: Mapping[str, str] = field(default_factory=dict)
    #: The lake could not say who wrote the bars: real money waits.
    unreadable: bool = False

    @property
    def gone(self) -> bool:
        """No judged market got its last full session, or nobody can tell."""
        return self.unreadable or (bool(self.lost) and len(self.lost) == len(self.markets))

    @property
    def name(self) -> str:
        return " or ".join(s.upper() for s in self.sources) or "No source"

    def held_back(self, tickers: Iterable[str]) -> frozenset[str]:
        """The ``tickers`` real money may not open now."""
        lost = {m.market for m in self.lost}
        return frozenset(t for t in tickers if t in self.other_source or _market(t) in lost)

    @property
    def reason(self) -> str:
        """Why nothing opens, in plain words."""
        if self.unreadable:
            return (
                "Stonks could not check where the prices came from, so new real-money buys"
                " wait. Sells still go out"
            )
        due = min(m.due for m in self.lost) if self.lost else None
        return (
            f"{self.name} gave no prices for the session of {due}, so new real-money buys"
            " wait until it is back. Sells still go out"
        )


@dataclass(frozen=True)
class PriceEvidence:
    """The price facts of one book, as the ``price_loss`` gate reads them."""

    #: Held tickers without a fresh price, with the day of their last one.
    stale: Mapping[str, date | None] = field(default_factory=dict)
    #: ``None`` for a portfolio that trades no real money.
    vendor: VendorWatch | None = None


def _market(ticker: str) -> str:
    return ticker.rsplit(".", 1)[1].upper() if "." in ticker else ""


# ---- positions without a fresh price ------------------------------------------------------


def stale_positions(
    held: Iterable[str], fresh: Collection[str], last_dates: Mapping[str, date]
) -> dict[str, date | None]:
    """The ``held`` tickers with no fresh price and the day of their last one.
    Option contracts are priced by their own quotes, so they are left out."""
    return {
        t: last_dates.get(t) for t in sorted(set(held)) if t not in fresh and not is_option_id(t)
    }


def stale_reason(stale: Mapping[str, date | None]) -> str:
    names = [
        f"{t} (last price {day})" if day is not None else f"{t} (no price at all)"
        for t, day in list(stale.items())[:MAX_NAMED]
    ]
    more = len(stale) - len(names)
    listed = ", ".join(names) + (f" and {more} more" if more > 0 else "")
    return (
        f"no source has a fresh price for {listed}, so this portfolio opens nothing new."
        " It can still be closed"
    )


# ---- the real-money price source ----------------------------------------------------------


def _asked_at(state: SqliteState | None, now: datetime) -> datetime:
    """Up to when a closed session counts as full: the last prices job that
    ended, or :data:`SETTLE` ago when none ran since."""
    settled = now - SETTLE
    if state is None:
        return settled
    try:
        rows = state.sql(
            "SELECT scheduled_for FROM scheduled_runs WHERE action = ?"
            " AND status IN ('succeeded', 'failed')",
            [PRICES_ACTION],
        )
        fired = [_utc(datetime.fromisoformat(str(r["scheduled_for"]))) for r in rows]
    except Exception as exc:  # no scheduler table, or an unreadable row
        _log.warning("price_loss.prices_job_unreadable", error=str(exc))
        return settled
    return max([settled, *(f for f in fired if f <= now)])


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def watch_vendor(
    lake: DuckDBLake,
    tickers: Iterable[str],
    sources: Sequence[str],
    now: datetime,
    *,
    state: SqliteState | None = None,
    as_of: date | None = None,
) -> VendorWatch:
    """Whether ``sources`` still supply the daily bars of ``tickers``.
    ``as_of``: a decision for an earlier day is judged on that day."""
    from stonks.scheduling.calendar import last_closed_session

    names = sorted({t for t in tickers if _market(t) and not is_option_id(t)})
    watch = VendorWatch(sources=tuple(sources))
    if not names:
        return watch
    at = _asked_at(state, _utc(now))
    if as_of is not None:
        at = min(at, datetime.combine(as_of + timedelta(days=1), time(), UTC))
    writes = lake.bar_writes(names)
    if "last_bar" not in writes.columns:  # a lake before migration 031
        return watch
    writes = writes.query("interval == '1d'")
    last_day = at.date() if as_of is None else as_of
    newest = lake.newest_bars_by_market(list(sources))
    classes = lake.get_asset_classes(names)
    markets: set[str] = set()
    lost: dict[str, MarketLoss] = {}
    for ticker in names:
        market = _market(ticker)
        if market in markets or market not in newest:
            continue
        due = last_closed_session(ticker, classes.get(ticker), at)
        if due is None:
            continue
        markets.add(market)
        if newest[market] < due:
            lost[market] = MarketLoss(market, due, newest[market])
    return VendorWatch(
        sources=tuple(sources),
        markets=frozenset(markets),
        lost=tuple(lost[m] for m in sorted(lost)),
        other_source=_other_sources(writes, frozenset(sources), last_day, as_of is not None),
    )


def _other_sources(
    writes: pd.DataFrame, sources: frozenset[str], day: date, bounded: bool
) -> dict[str, str]:
    """Per ticker whose newest bar came from outside ``sources``, its writer.
    ``writes`` has a series' newest write first."""
    out: dict[str, str] = {}
    for ticker, rows in writes.groupby("ticker", sort=True):
        days = pd.to_datetime(rows["last_bar"]).dt.date
        if bounded:  # a writer that reached past the day also wrote the day
            days = days.map(lambda d: min(d, day))
        writer = str(rows.loc[days == days.max(), "source"].iloc[0])
        if writer not in sources and writer != UNKNOWN_SOURCE:
            out[str(ticker)] = writer
    return out


def watch_book(
    lake: DuckDBLake,
    tickers: Iterable[str],
    sources: Sequence[str],
    now: datetime,
    *,
    state: SqliteState,
    as_of: date,
) -> VendorWatch:
    """:func:`watch_vendor` for one real-money decision. A failed read holds
    new positions back and never stops the closes (P28)."""
    try:
        return watch_vendor(lake, tickers, sources, now, state=state, as_of=as_of)
    except Exception as exc:
        _log.error("price_loss.vendor_unreadable", error=str(exc), error_type=type(exc).__name__)
        return VendorWatch(sources=tuple(sources), unreadable=True)


# ---- the stored halt ----------------------------------------------------------------------


def sync_vendor_halt(
    state: SqliteState, portfolio_id: str, watch: VendorWatch | None, *, on: date
) -> Halt | None:
    """Open the portfolio's halt on new buys while the source is gone, and
    close it when ``watch`` says it is back (``None``: the portfolio trades
    no real money any more). Only halts this module opened are closed. The
    owner is told once per halt."""
    if not halts_enabled(state):
        return None
    if watch is not None and watch.unreadable:
        return None  # nobody can tell: the decision itself waits, the halt stays as it is
    if watch is not None and watch.gone:
        halt, created = trip_halt(
            state,
            "operational",
            reason=watch.reason,
            actor=VENDOR_ACTOR,
            portfolio_id=portfolio_id,
            on=on,
        )
        if created:
            notify_trip(state, halt)
        return halt
    for halt in list_halts(state, on=on):
        if halt.tripped_by == VENDOR_ACTOR and halt.portfolio_id == portfolio_id:
            clear_halt(state, halt.id, actor=VENDOR_ACTOR, reason="the prices are back")
    return None


def sync_real_money_halts(
    state: SqliteState, lake: DuckDBLake, settings: Any, universe: Sequence[str], now: datetime
) -> None:
    """:func:`sync_vendor_halt` for every real-money portfolio, over the
    production ``universe`` and what each one holds."""
    from stonks.production.live.real_money import real_money_portfolios
    from stonks.production.price_check import held_by_portfolio

    if not halts_enabled(state):
        return
    live = real_money_portfolios(state, settings)
    held = held_by_portfolio(state) if live else {}
    for portfolio_id in live:
        watch = watch_vendor(
            lake,
            [*universe, *held.get(portfolio_id, [])],
            settings.production.live.price_sources,
            now,
            state=state,
        )
        sync_vendor_halt(state, portfolio_id, watch, on=now.date())
    left = {
        h.portfolio_id
        for h in list_halts(state, on=now.date())
        if h.tripped_by == VENDOR_ACTOR and h.portfolio_id not in live
    }
    for portfolio_id in sorted(p for p in left if p):
        sync_vendor_halt(state, portfolio_id, None, on=now.date())


# ---- health -------------------------------------------------------------------------------


def vendor_checks(
    state: SqliteState, lake: DuckDBLake, settings: Any, universe: Sequence[str], now: datetime
) -> list[HealthCheck]:
    """``vendor_prices``: the real-money source gave the last full session.
    It fails when every market is lost and warns when some are.
    ``price_fallback``: a warning while production tickers run on another
    source's bars. Neither opens the global operational halt: paper
    portfolios go on."""
    from stonks.production.health import HealthCheck

    watch = watch_vendor(lake, universe, settings.production.live.price_sources, now, state=state)
    if not watch.markets:
        return []
    missing = "; ".join(f"{m.market}: no bars for {m.due}, newest {m.newest}" for m in watch.lost)
    checks = [
        HealthCheck(
            name="vendor_prices",
            ok=not watch.lost,
            detail=f"{watch.name} {missing}" if watch.lost else "the last full session is stored",
            warning=bool(watch.lost) and not watch.gone,
            alert_key=f"{watch.name} lost {','.join(m.market for m in watch.lost)}",
        )
    ]
    by_source: dict[str, list[str]] = {}
    for ticker, source in watch.other_source.items():
        if _market(ticker) in watch.markets:
            by_source.setdefault(source, []).append(ticker)
    detail = "; ".join(
        f"{source} supplies {_tickers(len(names))}: {', '.join(names[:MAX_NAMED])}"
        + (f" and {len(names) - MAX_NAMED} more" if len(names) > MAX_NAMED else "")
        for source, names in sorted(by_source.items())
    )
    checks.append(
        HealthCheck(
            name="price_fallback",
            ok=not by_source,
            detail=f"{detail}. Real money opens nothing on them" if by_source else "not in use",
            warning=bool(by_source),
        )
    )
    return checks


def _tickers(n: int) -> str:
    """``n`` with the word after it: 1 ticker, 2 tickers."""
    return f"{n} ticker" if n == 1 else f"{n} tickers"
