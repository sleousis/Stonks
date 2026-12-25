"""Ticker-level soft failure (REQ-STRAT-XC-1).

Every place that scores a universe asks a strategy for one ticker at a
time. :class:`TickerScorer` is that one call with the rule all of them
share: a strategy that raises on a ticker is logged (once per ticker, then
counted) and has no signal for it, and the run goes on.

Two failures are not about one ticker and are never swallowed here:

- a sandbox worker that timed out or died, or a model that is not installed.
  The next ticker would fail the same way, after the same wait, so it
  propagates;
- a strategy that has not scored a single ticker yet. The caller asks with
  :meth:`TickerScorer.raise_if_never_scored` (a backtest, a lab run) or
  :meth:`TickerScorer.raise_if_all_failed` (one pass of the intraday
  engine), so a broken strategy fails its run with its own error instead of
  finishing with no trades.

A failed score is not "no opinion". A strategy with no opinion on a name it
holds sells it, so every pass also says what it could not score, as a
:class:`ScoreFailure`. Whoever decides from the scores hands it on, and what
the strategy holds stays held (:mod:`stonks.portfolio.unscored`).
:func:`score_tickers` is one whole pass with both answers, for the callers
that go on with their other strategies when one fails: the tick's signal
phase, its worker processes and the replay.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from stonks.core.types import Order
from stonks.features.forecasters._pretrained import ModelUnavailableError
from stonks.logging import get_logger
from stonks.sandbox.base import SandboxCallError, SandboxError

__all__ = [
    "PRICE_EXIT",
    "ScoreFailure",
    "TickerScorer",
    "is_price_exit",
    "is_ticker_failure",
    "score_tickers",
]

_log = get_logger("stonks.strategies.soft_fail")

#: The ``decision_context`` of a sale a strategy decides from the price and
#: what was paid alone: its own stop-loss, trailing stop or take-profit. It
#: needs no score, so a failed one never holds it back.
PRICE_EXIT: Mapping[str, Any] = {"price_exit": True}


def is_price_exit(order: Order) -> bool:
    return bool((order.decision_context or {}).get("price_exit"))


def is_ticker_failure(exc: Exception) -> bool:
    """Whether ``exc`` says something about one ticker only. An error the
    user code raised in the sandbox does. A stopped worker or a model that
    is not installed does not."""
    if isinstance(exc, SandboxError):
        return isinstance(exc, SandboxCallError)
    return not isinstance(exc, ModelUnavailableError)


@dataclass(frozen=True)
class ScoreFailure:
    """What one pass over the universe could not score."""

    #: The first error, raw: for logs and admins, never shown as is.
    error: str
    #: The tickers whose own estimate failed. ``None``: the strategy could
    #: not be scored at all, so it has no opinion on anything.
    tickers: frozenset[str] | None = None

    @property
    def whole(self) -> bool:
        return self.tickers is None

    def covers(self, ticker: str) -> bool:
        return self.tickers is None or ticker in self.tickers

    def over(self, asked: Collection[str]) -> ScoreFailure:
        """This failure for a strategy asked about ``asked``: the whole
        strategy when every one of them failed."""
        if self.tickers is not None and asked and self.tickers.issuperset(asked):
            return replace(self, tickers=None)
        return self

    @staticmethod
    def of(exc: BaseException, tickers: Iterable[str] | None = None) -> ScoreFailure:
        return ScoreFailure(
            error=f"{type(exc).__name__}: {exc}",
            tickers=None if tickers is None else frozenset(tickers),
        )

    @staticmethod
    def join(parts: Iterable[ScoreFailure], asked: Collection[str]) -> ScoreFailure | None:
        """The failures of one strategy scored in parts (one per worker
        task) as one :meth:`over` ``asked``, or ``None`` when all scored."""
        found = list(parts)
        if not found:
            return None
        tickers: set[str] = set()
        for part in found:
            if part.tickers is None:
                return part
            tickers |= part.tickers
        return ScoreFailure(error=found[0].error, tickers=frozenset(tickers)).over(asked)


class TickerScorer:
    """``strategy.estimate_return`` that skips a ticker it raises on."""

    def __init__(self, strategy: Any, *, strategy_id: str | None = None) -> None:
        self._strategy = strategy
        self.strategy_id = strategy_id or str(getattr(strategy, "id", type(strategy).__name__))
        #: Failed calls per ticker.
        self.failures: Counter[str] = Counter()
        self._first: Exception | None = None
        self._scored = False
        self._pass_first: Exception | None = None
        self._pass_scored = False
        self._pass_failed: set[str] = set()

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
                    strategy_id=self.strategy_id,
                    ticker=ticker,
                    as_of=str(as_of),
                    error=str(exc),
                    error_type=type(exc).__name__,
                )
            self.failures[ticker] += 1
            if not self._scored:  # never kept longer: it holds its frames
                self._first = self._first or exc
            self._pass_first = self._pass_first or exc
            self._pass_failed.add(ticker)
            return None
        self._scored = self._pass_scored = True
        self._first = None
        return value

    def start_pass(self) -> None:
        self._pass_first, self._pass_scored, self._pass_failed = None, False, set()

    def pass_failure(self, asked: Collection[str] = ()) -> ScoreFailure | None:
        """The tickers the strategy raised on since :meth:`start_pass`, or
        ``None`` when it raised on none. With ``asked``, the tickers of the
        whole pass, it is the strategy's failure :meth:`~ScoreFailure.over`
        them."""
        if self._pass_first is None:
            return None
        return ScoreFailure.of(self._pass_first, self._pass_failed).over(asked)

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
                strategy_id=self.strategy_id,
                tickers=len(self.failures),
                calls=sum(self.failures.values()),
                worst=[t for t, _ in self.failures.most_common(5)],
            )


def score_tickers(
    scorer: TickerScorer,
    tickers: Sequence[str],
    as_of: Any,
    lake: Any,
    *,
    check: Callable[[], None] | None = None,
) -> tuple[dict[str, float], ScoreFailure | None]:
    """One pass over ``tickers``: every estimate the strategy gave, and what
    it could not score. A failure that is not about one ticker ends the pass
    with no scores at all, because the rest was never asked. ``check`` runs
    before each estimate and raises to stop the caller (a time limit). Ask
    :meth:`ScoreFailure.over` whether the tickers that failed are all of
    them, which only the caller knows when it scores in parts."""
    out: dict[str, float] = {}
    scorer.start_pass()
    for ticker in tickers:
        if check is not None:
            check()
        try:
            value = scorer.estimate(ticker, as_of, lake)
        except Exception as exc:
            failure = ScoreFailure.of(exc)
            _log.warning("strategy.not_scored", strategy_id=scorer.strategy_id, ticker=ticker,
                         as_of=str(as_of), error=failure.error)  # fmt: skip
            return {}, failure
        if value is not None:
            out[ticker] = value
    return out, scorer.pass_failure()
