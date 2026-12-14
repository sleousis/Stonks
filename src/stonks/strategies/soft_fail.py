"""Ticker-level soft failure (REQ-STRAT-XC-1).

Every place that scores a universe asks a strategy for one ticker at a
time. :class:`TickerScorer` is that one call with the rule all of them
share: a strategy that raises on a ticker is logged (once per ticker, then
counted) and has no signal for it, and the run goes on.

Two failures are not about one ticker and are never swallowed here:

- a sandbox worker that timed out or died. The next ticker would fail the
  same way, after the same wait, so it propagates;
- a strategy that has not scored a single ticker yet. The caller asks with
  :meth:`TickerScorer.raise_if_never_scored` (a backtest, a lab run) or
  :meth:`TickerScorer.raise_if_all_failed` (one pass of the intraday
  engine), so a broken strategy fails its run with its own error instead of
  finishing with no trades.
"""

from __future__ import annotations

from collections import Counter
from typing import Any

from stonks.logging import get_logger
from stonks.sandbox.base import SandboxCallError, SandboxError

__all__ = ["TickerScorer", "is_ticker_failure"]

_log = get_logger("stonks.strategies.soft_fail")


def is_ticker_failure(exc: Exception) -> bool:
    """Whether ``exc`` says something about one ticker only. An error the
    user code raised in the sandbox does, a stopped worker does not."""
    return isinstance(exc, SandboxCallError) or not isinstance(exc, SandboxError)


class TickerScorer:
    """``strategy.estimate_return`` that skips a ticker it raises on."""

    def __init__(self, strategy: Any, *, strategy_id: str | None = None) -> None:
        self._strategy = strategy
        self._id = strategy_id or str(getattr(strategy, "id", type(strategy).__name__))
        #: Failed calls per ticker.
        self.failures: Counter[str] = Counter()
        self._first: Exception | None = None
        self._scored = False
        self._pass_first: Exception | None = None
        self._pass_scored = False

    def estimate(self, ticker: str, as_of: Any, lake: Any) -> float | None:
        """The score, or ``None`` when the strategy raised on ``ticker``."""
        try:
            value = self._strategy.estimate_return(ticker, as_of, lake)
        except Exception as exc:
            if not is_ticker_failure(exc):
                raise
            if not self.failures[ticker]:
                _log.warning(
                    "strategy.ticker_skipped",
                    strategy_id=self._id,
                    ticker=ticker,
                    as_of=str(as_of),
                    error=str(exc),
                    error_type=type(exc).__name__,
                )
            self.failures[ticker] += 1
            if not self._scored:  # never kept longer: it holds its frames
                self._first = self._first or exc
            self._pass_first = self._pass_first or exc
            return None
        self._scored = self._pass_scored = True
        self._first = None
        return value

    def start_pass(self) -> None:
        self._pass_first, self._pass_scored = None, False

    def raise_if_all_failed(self) -> None:
        """Raise the first error when no ticker scored since
        :meth:`start_pass`."""
        if self._pass_first is not None and not self._pass_scored:
            raise self._pass_first

    def raise_if_never_scored(self) -> None:
        """Raise the first error while no ticker has ever scored."""
        if self._first is not None:
            raise self._first

    def log_summary(self) -> None:
        """One line at the end of a run that skipped anything."""
        if self.failures:
            _log.warning(
                "strategy.tickers_skipped",
                strategy_id=self._id,
                tickers=len(self.failures),
                calls=sum(self.failures.values()),
                worst=[t for t, _ in self.failures.most_common(5)],
            )
