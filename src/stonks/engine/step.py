"""The decision step: decide on every bar close (roadmap 21.2.2).

:class:`DecisionStep` is an :class:`~stonks.engine.driver.EventDriver`
handler. On each :class:`~stonks.engine.driver.BarClose` it:

1. updates the marks (the last close per ticker, carried forward);
2. opens a point-in-time view of the lake for the bar that just closed
   (:class:`~stonks.store.pit.PointInTimeLake`, decision interval = the
   driver's interval), so a strategy sees only bars closed by the event
   time (P12);
3. scores every strategy on every universe ticker once
   (``estimate_return``), shared by all books. A ticker a strategy raises
   on is skipped, and a position in it is held, not sold;
4. runs :func:`stonks.portfolio.pipeline.build_orders` per book, the one
   pipeline the daily tick and the bar backtester share;
5. gates the orders with the book's session rules
   (:mod:`stonks.engine.sessions`): no entries at the edges, nothing in a
   halted or closed ticker, and every position closed in the flatten
   window. A book without session rules is not gated (research parity);
6. hands one :class:`StepDecision` per book to ``on_decision`` (the
   intraday backtest's fills, the router of 21.2.3).

Time: strategies get ``as_of`` = the start of the bar that just closed, in
naive UTC, the same ``as_of`` the bar backtester passes. The session rules
and ``Order.decided_at`` use the event's close time (aware UTC), the same
instant in a replay and live.

The step never places an order and never writes the lake. Fills come back
through :meth:`DecisionStep.record_fill`, so the owner of a holding can
still exit it when nothing is picked.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import pandas as pd

from stonks.core.interval import Interval
from stonks.core.protocols import Strategy
from stonks.core.stream import StreamBar
from stonks.core.timing import timed
from stonks.core.types import Order, Portfolio
from stonks.engine.driver import BarClose
from stonks.engine.sessions import (
    NO_HALTS,
    DroppedOrder,
    HaltTable,
    SessionRulebook,
    SessionRules,
    flatten_orders,
    gate_orders,
)
from stonks.execution.orders import SideToken
from stonks.logging import get_logger
from stonks.portfolio.settings import ConstructionSettings
from stonks.store.pit import PitSession, PointInTimeLake
from stonks.strategies.soft_fail import ScoreFailure, TickerScorer

if TYPE_CHECKING:
    # The pipeline imports ``stonks.config``, which reaches the lab and the
    # backtest: imported where it runs.
    from stonks.config import RiskPolicy
    from stonks.portfolio.pipeline import FillCosts, PipelineResult

_log = get_logger("stonks.engine.step")

_HISTORY_COLUMNS = ["open", "high", "low", "close", "volume"]


@dataclass(frozen=True, kw_only=True)
class StepBook:
    """One book the step decides for."""

    id: str
    #: Stamped on the orders and in their client ids (``None``: the only book).
    portfolio_id: str | None = None
    construction: ConstructionSettings = field(default_factory=ConstructionSettings)
    risk: RiskPolicy | None = None
    strategy_weights: Mapping[str, float] | None = None
    risk_overrides: Mapping[str, RiskPolicy] = field(default_factory=dict)
    costs: FillCosts | None = None
    allow_short: bool = False
    #: ``None``: no session gate (a research run, parity with the bar backtester).
    sessions: SessionRules | None = None
    #: The tickers this book owns in its portfolio (its sleeve, ADV10).
    #: ``None``: every universe ticker. With a sleeve the book decides only
    #: on its own tickers and never trades another sleeve's position.
    tickers: frozenset[str] | None = None
    #: The only currency its coins trade in (REQ-LEAD-COIN-13), if one is set.
    coin_currency: str | None = None


@dataclass(frozen=True)
class StepDecision:
    """What one book decided on one bar close."""

    book_id: str
    #: The bar close (aware UTC): the decision instant.
    at: datetime
    #: The start of the decision bar (naive UTC), the ``as_of`` strategies saw.
    as_of: datetime
    orders: list[Order]
    dropped: list[DroppedOrder] = field(default_factory=list)
    #: Tickers closed in full by the flatten window.
    flattened: list[str] = field(default_factory=list)
    result: PipelineResult | None = None
    #: What the book held when it decided, and what each position cost.
    portfolio: Portfolio | None = None
    #: The strategy that owned the holdings' exit when it decided.
    exit_owner: str | None = None


class DecisionStep:
    """See the module doc. ``portfolio(book_id)`` returns the book's current
    portfolio. ``stale_after`` stops opening orders on a ticker whose last
    bar is older than that at the decision (``None``: no check, as in the bar
    backtester). A delayed bar (built from delayed quotes) counts as
    ``delayed_lag`` older than its close, so with the default guard a
    delayed price never opens a position, and orders on it carry
    ``delayed_price`` in their decision context. ``fresh_reads`` opens a new point-in-time session per bar
    close, for a live lake that grows while the step runs; a replay reads
    each history once. ``listed`` are the names a strategy that ranks sees,
    the universe when left out."""

    name = "decision_step"

    def __init__(
        self,
        strategies: Mapping[str, Strategy],
        books: Sequence[StepBook],
        lake: Any,
        *,
        universe: Sequence[str],
        portfolio: Callable[[str], Portfolio],
        interval: Interval = Interval.MIN_1,
        on_decision: Callable[[StepDecision], object] | None = None,
        threshold: float = 0.0,
        asset_classes: Mapping[str, str] | None = None,
        halts: HaltTable = NO_HALTS,
        stale_after: timedelta | None = None,
        delayed_lag: timedelta = timedelta(minutes=15),
        history_bars: int = 260,
        fresh_reads: bool = False,
        intraday: Callable[[str, datetime], Any] | None = None,
        members: Callable[[datetime], set[str] | None] | None = None,
        listed: Sequence[str] | None = None,
    ) -> None:
        if not strategies:
            raise ValueError("the decision step needs at least one strategy")
        if not books:
            raise ValueError("the decision step needs at least one book")
        ids = [b.id for b in books]
        if len(set(ids)) != len(ids):
            raise ValueError(f"book ids must be unique, got {ids}")
        self.strategies = dict(strategies)
        #: A ticker a strategy raises on is logged and skipped.
        self._scorers = {
            sid: TickerScorer(s, strategy_id=sid) for sid, s in self.strategies.items()
        }
        self.books = list(books)
        self.lake = lake
        self.universe = list(dict.fromkeys(universe))
        self.interval = interval
        self.threshold = threshold
        self.halts = halts
        self.stale_after = stale_after
        self.delayed_lag = delayed_lag
        self.history_bars = history_bars
        self.fresh_reads = fresh_reads
        self._portfolio = portfolio
        self._on_decision = on_decision
        #: ``intraday(book_id, at)``: the book's intraday risk state at the
        #: event (``production.rules._intraday.IntradayContext``), set on
        #: ``RiskContext.intraday`` so the intraday rules act (21.3.2).
        self._intraday = intraday
        #: ``members(as_of)``: the point-in-time universe members at the
        #: decision (``None``: every universe ticker). Only members are
        #: scored, as in the bar backtester (RS-05, P14).
        self._members = members
        self._asset_classes = dict(asset_classes) if asset_classes is not None else None
        #: The names a strategy that ranks sees, besides the tickers it
        #: declares: the universe, and the caller's benchmark (REQ-PORT-TICK-25).
        self._listed = list(self.universe if listed is None else listed)
        self._pit = PitSession(lake, listed=self._listed, traded=self.universe)
        self._marks: dict[str, float] = {}
        self._last_bar: dict[str, datetime] = {}
        #: Tickers whose latest bar was delayed.
        self._delayed: set[str] = set()
        #: The latest bar per ticker: its start and source (REQ-DATA-GOV-5).
        self._bar_data: dict[str, tuple[datetime, str]] = {}
        self._attribution: dict[str, dict[str, dict[str, float]]] = {b.id: {} for b in books}
        self._fill_owner: dict[str, dict[str, tuple[int, str]]] = {b.id: {} for b in books}
        self._fill_seq = 0

    # ---- state -----------------------------------------------------------------------

    @property
    def marks(self) -> dict[str, float]:
        """The last close per ticker (a copy)."""
        return dict(self._marks)

    @property
    def last_bar_at(self) -> dict[str, datetime]:
        """The close of the latest bar seen per ticker (a copy)."""
        return dict(self._last_bar)

    @property
    def asset_classes(self) -> dict[str, str]:
        if self._asset_classes is None:
            reader: Any = getattr(self.lake, "get_asset_classes", None)
            found: Any = reader(self.universe) if callable(reader) else {}
            self._asset_classes = {t: str(found.get(t) or "equity") for t in self.universe}
        return dict(self._asset_classes)

    def record_fill(self, book_id: str, ticker: str, strategy_id: str | None) -> None:
        """A fill of ``book_id`` in ``ticker`` for ``strategy_id``: the most
        recent filler owns the holding's exit when nothing is picked."""
        if strategy_id is None:
            return
        self._fill_seq += 1
        self._fill_owner[book_id][ticker] = (self._fill_seq, strategy_id)

    def take_over(self, book_id: str, tickers: Iterable[str], owner: str | None) -> None:
        """``owner`` owns the exit of the holdings in ``tickers`` and nobody
        else does (``None``: nobody). A replay without fills of its own says
        so before each decision."""
        self._fill_owner[book_id].clear()
        for ticker in tickers:
            self.record_fill(book_id, ticker, owner)

    # ---- the handler -----------------------------------------------------------------

    def observe(self, event: BarClose) -> datetime:
        """Take the marks of ``event``'s bars without deciding. Returns the
        close in UTC."""
        at = event.at.astimezone(UTC)
        for bar in event.bars:
            self._marks[bar.ticker] = bar.close
            self._last_bar[bar.ticker] = self.price_time(bar, at)
            self._bar_data[bar.ticker] = (bar.timestamp, bar.source)
            if bar.delayed:
                self._delayed.add(bar.ticker)
            else:
                self._delayed.discard(bar.ticker)
        return at

    def on_bar_close(self, event: BarClose) -> list[StepDecision]:
        if event.interval != self.interval:
            return []
        at = self.observe(event)
        as_of = (at - self.interval.to_timedelta()).replace(tzinfo=None)
        if self.fresh_reads:
            self._pit = PitSession(self.lake, listed=self._listed, traded=self.universe)
        view = self._pit.at(as_of, decision_interval=self.interval)
        from stonks.strategies._common import decision_interval, strategy_view

        decisions: list[StepDecision] = []
        # held here until every book decided: a strategy recalls its view
        views = {
            sid: strategy_view(self._pit, s, as_of, decision_interval=self.interval)
            for sid, s in self.strategies.items()
        }
        with decision_interval(self.interval):
            signals, unscored = self._signals(as_of, views)
            for book in self.books:
                decision = self._decide_book(book, signals, unscored, at, as_of, view)
                decisions.append(decision)
                if self._on_decision is not None:
                    self._on_decision(decision)
        return decisions

    # ---- internals -------------------------------------------------------------------

    @timed("scoring")
    def _signals(
        self, as_of: datetime, views: Mapping[str, PointInTimeLake]
    ) -> tuple[dict[str, dict[str, float]], dict[str, ScoreFailure]]:
        """Every strategy's scores above the threshold (below minus it too
        for a strategy that may short), and the tickers it could not score,
        once per bar for all books."""
        out: dict[str, dict[str, float]] = {}
        members = self._members(as_of) if self._members is not None else None
        tradable = [t for t in self.universe if members is None or t in members]
        unscored: dict[str, ScoreFailure] = {}
        for sid, strategy in self.strategies.items():
            shorts = bool(getattr(strategy, "supports_short", False))
            scores: dict[str, float] = {}
            scorer = self._scorers[sid]
            scorer.start_pass()
            for ticker in tradable:
                r = scorer.estimate(ticker, as_of, views[sid])
                if r is None or not math.isfinite(r):
                    continue
                if r > self.threshold or (shorts and r < -self.threshold):
                    scores[ticker] = float(r)
            scorer.raise_if_all_failed()
            failure = scorer.pass_failure(tradable)
            if failure is not None:
                unscored[sid] = failure
            out[sid] = scores
        return out, unscored

    @timed("orders")
    def _decide_book(
        self,
        book: StepBook,
        signals: Mapping[str, Mapping[str, float]],
        unscored: Mapping[str, ScoreFailure],
        at: datetime,
        as_of: datetime,
        view: PointInTimeLake,
    ) -> StepDecision:
        from stonks.portfolio.pipeline import (
            PORTFOLIO_STRATEGY,
            BookInput,
            FillCosts,
            build_orders,
        )

        portfolio = self._portfolio(book.id)
        book_signals = {
            sid: {
                t: r
                for t, r in scores.items()
                if (book.allow_short or r > self.threshold)
                and (book.tickers is None or t in book.tickers)
            }
            for sid, scores in signals.items()
        }
        market = self._market(book, as_of, at, view, portfolio, book_signals)
        inputs = BookInput(
            portfolio=portfolio,
            construction=book.construction,
            risk=book.risk,
            strategy_weights=book.strategy_weights,
            risk_overrides=book.risk_overrides,
            prior_attribution=self._owners(book.id),
            costs=book.costs or FillCosts(),
            risk_context=self.risk_context(book, portfolio, market.prices, at),
            allow_short=book.allow_short,
            unscored=unscored,
        )
        prefix = f"{book.portfolio_id}:" if book.portfolio_id else ""
        stamp = as_of.isoformat()

        def client_id(strategy_id: str | None, ticker: str, side: SideToken) -> str:
            return f"{prefix}{strategy_id or PORTFOLIO_STRATEGY}:{stamp}:{ticker}:{side}"

        result = build_orders(
            book_signals,
            inputs,
            market,
            strategies=lambda sid: self.strategies[sid],  # type: ignore[arg-type, return-value]
            exit_owner=lambda: self._exit_owner(book.id, portfolio.positions),
            client_id=client_id,
        )
        self._attribution[book.id] = {**self._attribution[book.id], **result.attribution}
        orders = [
            o if stamp in o.client_id else replace(o, client_id=f"{o.client_id}@{stamp}")
            for o in result.orders
        ]
        orders = [
            replace(
                o,
                portfolio_id=book.portfolio_id,
                decided_at=at,
                decision_price=self._marks.get(o.ticker),
            )
            for o in orders
        ]
        orders = [self.with_interval(o) for o in orders]
        orders = [self._mark_delayed(o) for o in orders]
        dropped: list[DroppedOrder] = []
        flattened: list[str] = []
        if book.sessions is not None:
            orders, dropped, flattened = self._gate(book, book.sessions, orders, portfolio, at)
        held = replace(portfolio, positions=dict(portfolio.positions))
        owner = self._exit_owner(book.id, held.positions)
        return StepDecision(book.id, at, as_of, orders, dropped, flattened, result, held, owner)

    def _gate(
        self,
        book: StepBook,
        rules: SessionRules,
        orders: list[Order],
        portfolio: Portfolio,
        at: datetime,
    ) -> tuple[list[Order], list[DroppedOrder], list[str]]:
        rulebook = SessionRulebook(rules, halts=self.halts)
        classes = self.asset_classes

        def state_for(ticker: str):
            return rulebook.state(at, ticker, asset_class=classes.get(ticker))

        kept, dropped = gate_orders(orders, portfolio.positions, state_for)
        flat = flatten_orders(
            portfolio.positions,
            state_for,
            portfolio_id=book.portfolio_id,
            prices=self._marks,
            market_minutes=rules.flatten_market_minutes,
        )
        if not flat:
            return kept, dropped, []
        closing = {o.ticker for o in flat}
        kept = [o for o in kept if o.ticker not in closing]
        flat = [
            self._mark_delayed(
                self.with_interval(replace(o, decision_price=self._marks.get(o.ticker)))
            )
            for o in flat
        ]
        return kept + flat, dropped, sorted(closing)

    def _market(
        self,
        book: StepBook,
        as_of: datetime,
        at: datetime,
        view: PointInTimeLake,
        portfolio: Portfolio,
        signals: Mapping[str, Mapping[str, float]],
    ):
        from stonks.portfolio import returns as portfolio_returns
        from stonks.portfolio.pipeline import MarketView, vols_from_history

        buyable = None
        if self.stale_after is not None:
            buyable = [t for t, seen in self._last_bar.items() if at - seen <= self.stale_after]
        market = MarketView(
            as_of=as_of,
            prices=dict(self._marks),
            buyable=buyable,
            asset_classes=self.asset_classes,
        )
        if book.construction.is_single_winner:
            return market
        names = {t for scores in signals.values() for t in scores} | set(portfolio.positions)
        market = replace(market, vols_annual=vols_from_history(self._daily(view, names)))
        lookback = portfolio_returns.returns_lookback(book.construction)
        if lookback is not None:
            past = portfolio_returns.market_history(view, names, lookback=lookback)
            market = replace(market, returns_history=past.returns, volumes=past.volumes)
        return market

    def price_time(self, bar: StreamBar, at: datetime) -> datetime:
        """When ``bar``'s price was true: its close ``at``, less the lag of
        a delayed feed."""
        return at - self.delayed_lag if bar.delayed else at

    @property
    def delayed_tickers(self) -> frozenset[str]:
        """Tickers whose latest bar was built from delayed quotes."""
        return frozenset(self._delayed)

    def _mark_delayed(self, order: Order) -> Order:
        if order.ticker not in self._delayed:
            return order
        context = dict(order.decision_context or {})
        context["delayed_price"] = True
        return replace(order, decision_context=context)

    def with_interval(self, order: Order) -> Order:
        """``order`` with the decision bar in its decision context:
        ``interval``, which intraday TCA selects orders by (21.3.5), and
        ``data``, the bar it was priced from and its source (REQ-DATA-GOV-5,
        the same block the daily tick stamps)."""
        context = dict(order.decision_context or {})
        bar = self._bar_data.get(order.ticker)
        if context.get("interval") == self.interval.code and ("data" in context or bar is None):
            return order
        context["interval"] = self.interval.code
        if bar is not None and "data" not in context:
            start, source = bar
            context["data"] = {
                "bar_time": start.isoformat(),
                "bar_interval": self.interval.code,
                "source": source or None,
            }
        return replace(order, decision_context=context)

    def risk_context(
        self, book: StepBook, portfolio: Portfolio, prices: Mapping[str, float], at: datetime
    ):
        """The risk rules' view of ``book`` at the bar close ``at``, with
        its intraday state when the step has an ``intraday`` source.
        ``None`` for a book without a risk policy."""
        if book.risk is None:
            return None
        from stonks.production.rules import RiskContext

        return RiskContext(
            portfolio=portfolio,
            prices=prices,
            asset_classes=self.asset_classes,
            policy=book.risk,
            as_of=at.astimezone(UTC).date(),
            portfolio_id=book.portfolio_id,
            allow_short=book.allow_short,
            coin_currency=book.coin_currency,
            intraday=self._intraday(book.id, at) if self._intraday is not None else None,
        )

    def _daily(self, view: PointInTimeLake, tickers: set[str]) -> dict[str, pd.DataFrame]:
        """Adjusted daily bars known at the decision, date indexed (the
        shape ``production.prices.load_history`` returns)."""
        out: dict[str, pd.DataFrame] = {}
        for ticker in sorted(tickers):
            bars = view.get_bars(ticker, Interval.DAY_1, None, None)
            if bars is None or bars.empty:
                continue
            bars = bars.tail(self.history_bars).copy()
            close = bars["close"].astype(float)
            adj = bars["adj_close"].astype(float) if "adj_close" in bars else close
            factor = (adj / close).where(close > 0).fillna(1.0)
            for col in ("open", "high", "low", "close"):
                bars[col] = bars[col].astype(float) * factor
            bars.index = pd.DatetimeIndex(pd.to_datetime(bars["timestamp"]).dt.normalize())
            out[ticker] = bars[_HISTORY_COLUMNS].rename_axis("date")
        return out

    def _owners(self, book_id: str) -> dict[str, dict[str, float]]:
        """Each ticker's strategy shares: the last decision on it, else, for
        a book the engine resumed, the strategy behind its last fill."""
        fills = {t: {sid: 1.0} for t, (_, sid) in self._fill_owner[book_id].items()}
        return {**fills, **self._attribution[book_id]}

    def _exit_owner(self, book_id: str, positions: Mapping[str, float]) -> str | None:
        owners = self._fill_owner[book_id]
        held = [owners[t] for t, q in positions.items() if q and t in owners]
        return max(held)[1] if held else None
