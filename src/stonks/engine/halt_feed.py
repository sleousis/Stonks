"""Exchange trading halts from the broker into the engine's ``HaltTable``
(owner decision ADV8, REQ-ADV-ENGINE-8).

A :class:`HaltFeed` answers, per ticker, whether the exchange halts it now
(a LULD pause, a regulatory or news halt). The engine asks on every bar
close and keeps its :class:`~stonks.engine.sessions.HaltTable` in step:

- a halted ticker with no open halt gets one, starting now: it gets no
  orders at all, exits included, because the exchange would not take them;
- a ticker the feed reports trading again has its feed halt ended now.

The feed is the first guard. The stale-data gate (``[engine]
stale_after_seconds``) stays the second: a ticker the feed cannot answer
for and whose bars stopped gets no new entries either. A feed that fails
is logged and changes nothing.

:class:`IbkrHaltFeed` reads IBKR's halted tick (tick type 49: 1 a general
halt, 2 a volatility pause) from market data snapshots. It is not yet
confirmed against a live gateway.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

from stonks.engine.sessions import HaltReason, HaltTable, TradingHalt
from stonks.logging import get_logger

_log = get_logger("stonks.engine.halt_feed")

#: The halt reasons a feed opens. A halt of any other reason (``stale``,
#: one a test or the operator added) is never ended by the feed.
FEED_REASONS: frozenset[str] = frozenset({"luld", "exchange", "regulatory", "news"})


@dataclass(frozen=True)
class HaltStatus:
    """One ticker's state now. ``halted=None``: the feed has no answer."""

    ticker: str
    halted: bool | None
    reason: HaltReason = "exchange"


class HaltFeed(ABC):
    """Where exchange halts come from (a broker's market data)."""

    @abstractmethod
    def statuses(self, tickers: Sequence[str]) -> Mapping[str, HaltStatus]:
        """The halt state of each ticker it can answer for."""


def apply_statuses(
    table: HaltTable, statuses: Mapping[str, HaltStatus], at: datetime
) -> tuple[HaltTable, list[str], list[str]]:
    """``(table, started, ended)``: ``table`` with the feed's news applied
    at ``at``, and the tickers whose halt started or ended."""
    started: list[str] = []
    ended: list[str] = []
    for ticker, status in sorted(statuses.items()):
        if status.halted is None:
            continue
        open_halt = table.active(ticker, at)
        if status.halted and open_halt is None:
            table = table.add(TradingHalt(ticker, at, None, status.reason))
            started.append(ticker)
        elif (
            not status.halted
            and open_halt is not None
            and open_halt.reason in FEED_REASONS
            and open_halt.end is None
        ):
            table = table.resume(ticker, at)
            ended.append(ticker)
    return table, started, ended


#: IBKR's halted tick values: 0 trading, 1 a general halt, 2 a volatility
#: (LULD) pause. Anything else, or none, is no answer.
_IBKR_HALTED: dict[int, tuple[bool, HaltReason]] = {
    0: (False, "exchange"),
    1: (True, "exchange"),
    2: (True, "luld"),
}


class IbkrHaltFeed(HaltFeed):
    """IBKR's halted tick per ticker. ``read`` returns the raw value per
    ticker (``IbkrBroker.halted``), ``None`` where IBKR sent none."""

    def __init__(self, read: Callable[[Sequence[str]], Mapping[str, float | None]]) -> None:
        self._read = read

    def statuses(self, tickers: Sequence[str]) -> Mapping[str, HaltStatus]:
        out: dict[str, HaltStatus] = {}
        for ticker, raw in self._read(tickers).items():
            known = _IBKR_HALTED.get(int(raw)) if raw is not None else None
            if known is None:
                out[ticker] = HaltStatus(ticker, None)
            else:
                out[ticker] = HaltStatus(ticker, known[0], known[1])
        return out


def poll_feed(feed: HaltFeed, table: HaltTable, tickers: Sequence[str], at: datetime) -> HaltTable:
    """Ask ``feed`` and apply what it says. A failing feed changes nothing
    (the stale-data gate still guards)."""
    try:
        statuses = feed.statuses(tickers)
    except Exception as exc:
        _log.warning("engine.halt_feed_failed", error=str(exc))
        return table
    table, started, ended = apply_statuses(table, statuses, at)
    if started:
        _log.warning("engine.trading_halt_started", tickers=started, at=at.isoformat())
    if ended:
        _log.info("engine.trading_halt_ended", tickers=ended, at=at.isoformat())
    return table
