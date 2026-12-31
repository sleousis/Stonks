"""The one construction pipeline, shared by the tick and the backtest (BL-12).

:func:`build_orders` turns one decision date's raw strategy signals into the
orders of one book:

1. keep the signals of the book's strategies (``strategy_weights``; ``None``
   means every strategy that sent signals);
2. normalise them with the constructor's ``signal_method``;
3. run the registered :class:`~stonks.portfolio.base.PortfolioConstructor`
   (``[production.construction].method``, per portfolio);
4. turn the target book into orders;
5. drop opening orders of tickers without a fresh price, then apply the risk rules;
6. size the orders to tradable lots (``BookInput.lots``, roadmap 23.1):
   whole shares where the broker needs them, so the backtest, the paper
   books and the live books trade the same shares (P21). The risk re-check
   of :func:`apply_book_risk` sizes to lots as well.

Step 4 has two routes:

- ``single_winner`` (the default, today's behaviour kept exactly): the
  strategy owning the best pick takes the book, and its own ``decide`` makes
  the orders from its picks. With nothing picked, the owner of the holdings
  (``exit_owner``) decides with no picks, so its exits still happen.
- every other constructor: the target weights are diffed against the book
  with the no-trade buffer (:func:`~stonks.portfolio.orders.orders_from_targets`).
  A held ticker no strategy targets any more is sold, so exits need no owner.
  A strategy with a separate sell rank (``band_scores``, REQ-LEAD-RANK-12)
  still targets the names it owns until they fall below that rank.

The result carries the target book and, per ticker, each strategy's share of
it (``attribution``), so P&L can be attributed per strategy per portfolio.
An order belongs to the strategy with the largest share of its ticker (for a
full exit, the largest share recorded before, ``prior_attribution``); an
order no strategy owns is the portfolio's own (``strategy_id=None``,
client-id segment :data:`PORTFOLIO_STRATEGY`).

A failed score is not a signal to sell. ``BookInput.unscored`` names what the
book's strategies could not score today, and a position they own is held
until they can (:mod:`stonks.portfolio.unscored`): the orders made from the
signals never reduce it, while the risk rules after them still may. What is
held counts toward the book's limits, and a strategy that failed as a whole
keeps its part of the capital: the others open less, and each order that was
cut for it has an adjustment under :data:`UNSCORED_RULE`.

The pipeline is pure: no database, no lake. Callers bring the market view
(prices, fresh tickers, volumes, volatilities) and the strategies.

Currencies (REQ-PORT-CON-19)
----------------------------
A book's cash is in its own currency (``BookInput.currency``). When the
caller also brings each ticker's quote currency (``MarketView.currencies``)
and the FX rates known at the decision (``MarketView.fx``, loaded up to
``as_of``, P12), every price is converted into the book's currency before
anything is sized: the constructor, the strategy's ``decide``, the target
diff, the risk rules and the lot rule all work in that one currency. An
opening order on a ticker with no rate is dropped and its currency named
(``PipelineResult.fx_missing``); a closing order still goes. The orders
leave the pipeline priced in the instrument's currency again (limit, stop
and decision price), as the broker and the ledger expect. Without a book
currency or rates nothing is converted.

Sizes of its own (REQ-FLOW-BLOCK-8, -9)
---------------------------------------
Every strategy decides through :func:`stonks.core.sizes.decide_for_book`,
which tells it whether the book follows it alone and may short. Rules with
sizes of their own use them only when alone. Sizes that no book may trade
raise :class:`~stonks.core.sizes.SizesRefused`: the tick then fails this book
only, as for a failed constructor. The orders still pass every step below.

Shorts (roadmap 16.1)
---------------------
A short opens only when the book allows it (``BookInput.allow_short``) and
the strategy does (``supports_short``, read with ``getattr``). Otherwise
everything is exactly as above. In a short book the target-weight route
keeps negative scores of the strategies that support shorts (the others
are clipped at 0), lets the constructor keep negative weights (its
long/short mode, roadmap 16.3: its own normalisation, gross and net
limits, neutrality), and diffs signed targets
(``orders_from_targets(allow_short=True)``). A book that cannot short runs
its constructor long-only at no more than 1.0 gross, whatever its
settings say. In
``single_winner`` the winner's orders are split at zero
(:func:`stonks.execution.orders.classify`) and the opening sell legs are
dropped unless the winner supports shorts. Client ids carry the side token
(``short``, ``cover``) so the two legs of a split stay distinct.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from typing import Any, Literal, Protocol, cast

import pandas as pd

from stonks.backtest.costs import CostModel, CostModelSettings
from stonks.config import RiskPolicy
from stonks.core.sizes import decide_for_book, drop_lone_shorts
from stonks.core.types import Order, Portfolio
from stonks.execution.orders import SideToken, classify_all, make_client_id, side_token
from stonks.features.library import log_prices
from stonks.features.volatility import annualize, ewma_vol
from stonks.fx import FxRates
from stonks.fx.book import BookFx, book_fx
from stonks.logging import get_logger
from stonks.portfolio.base import (
    ConstructionInput,
    PortfolioConstructor,
    TargetBook,
)
from stonks.portfolio.lots import LotResult, LotRule
from stonks.portfolio.orders import orders_from_targets
from stonks.portfolio.settings import ConstructionSettings
from stonks.portfolio.signals import SignalContext, normalize
from stonks.portfolio.unscored import (
    fit_openings,
    hold_decided,
    hold_targets,
    still_held,
    unscored_holdings,
    without_closes,
)
from stonks.production.asked_price import with_asked
from stonks.production.prices import drop_stale_opens
from stonks.production.risk import RiskAdjustment, RiskContext, RiskResult, apply_risk
from stonks.strategies.soft_fail import ScoreFailure

_log = get_logger("stonks.portfolio.pipeline")

#: Client-id segment of an order no single strategy owns.
PORTFOLIO_STRATEGY = "portfolio"

#: The rule tag of an opening order dropped for a missing or old FX rate.
FX_RATE_RULE = "fx_rate"
#: The rule tag of an opening order cut to leave room for what is held
#: because it could not be scored.
UNSCORED_RULE = "unscored"

NoTradeReason = Literal["no_candidates", "no_active_owner", "no_signals", "not_scored"]


class ConstructorFailed(RuntimeError):
    """The book's constructor raised or gave weights no book may trade:
    non-finite, or negative in a long-only book (REQ-PORT-CON-17). The
    tick fails only this book, which keeps its holdings and places no
    orders."""

    def __init__(self, constructor: str, problem: str) -> None:
        super().__init__(f"constructor {constructor} failed: {problem}")
        self.constructor = constructor


@dataclass(frozen=True)
class FillCosts:
    """How the risk layer prices its cash estimate: a cost model, or the
    legacy flat slippage and fee (exclusive)."""

    slippage_bps: float = 0.0
    fee_per_trade: float = 0.0
    model: CostModel | CostModelSettings | None = None


@dataclass(frozen=True, kw_only=True)
class MarketView:
    """Market data of one decision date, shared by every book.

    ``buyable``: tickers with a fresh price (``None`` = every priced one).
    ``vols_annual`` and ``returns_history`` feed the volatility-aware
    constructors (the history from :mod:`stonks.portfolio.returns`); nothing
    in them may be dated after ``as_of``."""

    as_of: date | datetime
    prices: Mapping[str, float]
    buyable: Collection[str] | None = None
    volumes: Mapping[str, float] | None = None
    asset_classes: Mapping[str, str] = field(default_factory=dict)
    vols_annual: Mapping[str, float] = field(default_factory=dict)
    returns_history: pd.DataFrame | None = None
    #: Raw style exposures known at ``as_of``, rows tickers (roadmap 22.4).
    factor_exposures: pd.DataFrame | None = None
    #: The currency each ticker's ``prices`` are in (REQ-PORT-CON-19). A
    #: ticker left out is taken to be in the book's currency.
    currencies: Mapping[str, str] = field(default_factory=dict)
    #: FX rates known at ``as_of``; the caller loads none dated later (P12).
    fx: FxRates | None = None
    #: The day whose rates to read when it is not ``as_of``: a decision
    #: inside a day knows only the rate of the day before.
    fx_day: date | None = None


@dataclass(frozen=True, kw_only=True)
class BookInput:
    """One book as the pipeline sees it.

    ``risk=None`` skips the risk layer (a backtest without a policy).
    ``risk_overrides``: a tighter policy per strategy slice, used when that
    strategy decides alone (``single_winner``). ``prior_attribution``: the
    last recorded strategy shares per held ticker."""

    portfolio: Portfolio
    construction: ConstructionSettings = field(default_factory=ConstructionSettings)
    risk: RiskPolicy | None = None
    strategy_weights: Mapping[str, float] | None = None
    risk_overrides: Mapping[str, RiskPolicy] = field(default_factory=dict)
    prior_attribution: Mapping[str, Mapping[str, float]] = field(default_factory=dict)
    costs: FillCosts = field(default_factory=FillCosts)
    risk_context: RiskContext | None = None
    #: The book may hold short positions (``portfolios.allow_short``).
    allow_short: bool = False
    #: Round order sizes to tradable lots (``None``: no rounding).
    lots: LotRule | None = None
    #: The book's currency (``portfolios.base_currency``). With
    #: ``MarketView.fx`` every order is sized in it (REQ-PORT-CON-19).
    currency: str | None = None
    #: Money a plan added for the book's strategies to invest. It is not held
    #: back by the no-trade band or the smallest change (REQ-LEAD-BUY-2).
    plan_cash: float = 0.0
    #: What the book's strategies could not score today: the positions they
    #: own are held. A strategy that failed as a whole sends no signals.
    unscored: Mapping[str, ScoreFailure] = field(default_factory=dict)

    def strategies(self, signals: Mapping[str, Any]) -> list[str]:
        """The book's strategies that sent signals, in signal order."""
        if self.strategy_weights is None:
            return list(signals)
        return [s for s in signals if float(self.strategy_weights.get(s, 0.0)) > 0.0]

    def follows_one(self, signals: Mapping[str, Any]) -> bool:
        """Whether the book follows a single strategy, which may then pick
        its own sizes (REQ-FLOW-BLOCK-9). One that sent nothing today or
        failed counts: it is still followed."""
        if self.strategy_weights is None:
            return len({*signals, *self.unscored}) == 1
        return sum(float(w) > 0.0 for w in self.strategy_weights.values()) == 1


class Decider(Protocol):
    def decide(
        self,
        my_picks: Sequence[tuple[float, str]],
        portfolio: Portfolio,
        prices: Mapping[str, float],
        as_of: Any,
    ) -> list[Order]: ...


#: ``(strategy_id or None, ticker, side token) -> client id``.
ClientIdFn = Callable[[str | None, str, SideToken], str]


@dataclass(frozen=True)
class PipelineResult:
    orders: list[Order]
    target_book: TargetBook
    adjustments: list[RiskAdjustment] = field(default_factory=list)
    #: Tickers whose opening orders were dropped for a stale price.
    stale_buys: list[str] = field(default_factory=list)
    #: ``single_winner``: the strategy whose ``decide`` made the orders.
    decided_by: str | None = None
    winner_return: float | None = None
    #: The owner of the holdings decided without picks.
    exit_only: bool = False
    #: Why nothing was decided (no orders at all).
    reason: NoTradeReason | None = None
    #: Per ticker, each strategy's share of what this decision targeted.
    attribution: dict[str, dict[str, float]] = field(default_factory=dict)
    #: What the lot rule rounded or skipped (``None`` without a rule).
    lots: LotResult | None = None
    #: The orders before the stale-price guard and the risk rules (23.7).
    proposed: list[Order] = field(default_factory=list)
    #: Tickers whose opening orders were dropped for want of an FX rate
    #: into the book's currency, with that currency (REQ-PORT-CON-19).
    fx_missing: dict[str, str] = field(default_factory=dict)
    #: Positions held because a strategy that owns them could not score them.
    held_unscored: list[str] = field(default_factory=list)


def build_orders(
    signals: Mapping[str, Mapping[str, float]],
    book: BookInput,
    market: MarketView,
    *,
    strategies: Callable[[str], Decider] | None = None,
    exit_owner: Callable[[], str | None] | None = None,
    client_id: ClientIdFn | None = None,
) -> PipelineResult:
    """See the module doc. ``strategies(sid)`` returns the strategy that
    decides in the ``single_winner`` route; ``exit_owner()`` names the owner
    of the holdings when nothing was picked (``None``: nobody active)."""
    if book.unscored:
        mine = book.strategies(book.unscored)
        book = replace(book, unscored={sid: book.unscored[sid] for sid in mine})
    ids = book.strategies(signals)
    book_signals = {sid: dict(signals[sid]) for sid in ids}
    make_id = client_id or _default_client_id(market.as_of)
    constructor = book.construction.build()
    fx = _book_fx(book, market, book_signals)
    if fx is not None:
        book, market = _in_book_currency(book, market, fx)
    if book.construction.is_single_winner:
        result = _single_winner(
            constructor, book_signals, book, market, strategies, exit_owner, make_id, fx
        )
    else:
        result = _from_targets(constructor, book_signals, book, market, make_id, strategies, fx)
    if fx is None:
        return result
    return replace(
        result,
        orders=orders_to_native(result.orders, fx),
        proposed=orders_to_native(result.proposed, fx),
    )


def apply_book_risk(
    orders: Sequence[Order],
    book: BookInput,
    market: MarketView,
    policy: RiskPolicy | None = None,
) -> RiskResult:
    """The risk layer as the pipeline runs it (``book.risk`` unless a slice
    ``policy`` is given); the tick re-checks its buys after the sells with
    this. ``None`` everywhere passes the orders through. The result is
    sized to the book's lots (``book.lots``). With the book's FX view the
    orders go in and come out priced in the instrument's currency, and the
    rules work in the book's currency in between (REQ-PORT-CON-19)."""
    fx = _book_fx(book, market, {}, orders)
    if fx is None:
        return _risk_and_lots(orders, book, market, policy)[0]
    book, market = _in_book_currency(book, market, fx)
    risk = _risk_and_lots(orders_to_book(orders, fx), book, market, policy)[0]
    return replace(risk, orders=orders_to_native(risk.orders, fx))


def _risk_and_lots(
    orders: Sequence[Order],
    book: BookInput,
    market: MarketView,
    policy: RiskPolicy | None = None,
) -> tuple[RiskResult, LotResult | None]:
    """The risk layer, then the lot rule on what it kept."""
    risk = _risk(orders, book, market, policy)
    if book.lots is None:
        return risk, None
    sized = book.lots.size(
        risk.orders, book.portfolio.positions, market.prices, market.asset_classes
    )
    if sized.changes:
        _log.info(
            "pipeline.lots",
            rounded=[c.ticker for c in sized.changes if not c.skipped],
            skipped=[c.ticker for c in sized.skipped],
        )
    return replace(risk, orders=sized.orders), sized


def _risk(
    orders: Sequence[Order],
    book: BookInput,
    market: MarketView,
    policy: RiskPolicy | None = None,
) -> RiskResult:
    policy = policy if policy is not None else book.risk
    if policy is None:
        return RiskResult(orders=list(orders), adjustments=[])
    return apply_risk(
        orders,
        book.portfolio,
        market.prices,
        market.asset_classes,
        policy,
        slippage_bps=book.costs.slippage_bps,
        fee_per_trade=book.costs.fee_per_trade,
        cost_model=book.costs.model,
        volumes=market.volumes,
        context=book.risk_context,
        allow_short=book.allow_short,
    )


def vols_from_history(
    history: Mapping[str, pd.DataFrame],
    *,
    span: int = 35,
    periods_per_year: float = 252.0,
) -> dict[str, float]:
    """Annualised EWMA sigma of daily close-to-close returns per ticker,
    from each frame's last row (tickers without enough bars are left out).
    Callers pass history ending at the decision date, never later."""
    out: dict[str, float] = {}
    for ticker, frame in history.items():
        if frame is None or "close" not in frame or len(frame) <= span:
            continue
        returns = log_prices(frame["close"].astype(float)).diff()
        sigma = ewma_vol(returns, span=span).iloc[-1]
        if sigma is not None and math.isfinite(sigma) and sigma > 0:
            out[str(ticker)] = float(annualize(sigma, periods_per_year))
    return out


# ---- routes ----------------------------------------------------------------------


def _single_winner(
    constructor: PortfolioConstructor,
    signals: dict[str, dict[str, float]],
    book: BookInput,
    market: MarketView,
    strategies: Callable[[str], Decider] | None,
    exit_owner: Callable[[], str | None] | None,
    make_id: ClientIdFn,
    fx: BookFx | None = None,
) -> PipelineResult:
    target = _checked_targets(
        constructor, _construction_input(signals, book, market), book.construction.method
    )
    winner: str | None = target.meta.get("winner_strategy_id")
    picks: list[tuple[float, str]] = list(target.meta.get("picks", []))
    exit_only = False
    failed = {sid for sid, failure in book.unscored.items() if failure.whole}
    if winner is None:
        if not _held(book.portfolio):
            reason: NoTradeReason = "not_scored" if failed else "no_candidates"
            return PipelineResult(orders=[], target_book=target, reason=reason)
        winner = exit_owner() if exit_owner is not None else None
        if winner is None:
            return PipelineResult(orders=[], target_book=target, reason="no_active_owner")
        if winner in failed:
            # it has no opinion today, so another owner decides on the exits
            other = _scored_owner(book, market, signals, failed)
            if other is None:
                return _hold_all(target, book, market, book.risk_overrides.get(winner))
            winner = other
        exit_only, picks = True, []
    if strategies is None:
        raise ValueError("the single_winner route needs the strategies that decide")
    decider = strategies(winner)
    asked = decide_for_book(
        decider,
        picks,
        book.portfolio,
        dict(market.prices),
        market.as_of,
        alone=book.follows_one(signals),
        may_short=book.allow_short,
    )
    # a limit the strategy set itself is not the price band's
    decided = [with_asked(o) if o.order_type == "limit" else o for o in asked]
    if book.allow_short:
        decided = _split_at_zero(decided, book.portfolio, _supports_short(decider))
    keep = unscored_holdings(
        book.portfolio,
        book.unscored,
        book.prior_attribution,
        signals,
        decider=winner,
        decided=decided,
    )
    proposed = hold_decided(
        decided, book.portfolio, market.prices, keep, limit=constructor.settings.max_gross
    )
    room_cuts = _room_cuts(decided, proposed, book.portfolio)
    kept, stale = _drop_stale(proposed, market, book.portfolio)
    kept, unrated, fx_cuts = drop_unrated(kept, fx, book.portfolio)
    risk, lots = _risk_and_lots(kept, book, market, book.risk_overrides.get(winner))
    # Orders a risk rule created (e.g. a max_holding forced sell) keep the
    # rule's client id and no strategy; the winner's own orders take its ids.
    own = {o.client_id for o in kept}
    orders = [
        replace(o, strategy_id=winner, client_id=make_id(winner, o.ticker, side_token(o)))
        if o.client_id in own
        else o
        for o in risk.orders
    ]
    # a short leg goes only with its bought leg, whatever cut that one
    orders = drop_lone_shorts(orders, book.portfolio.positions, lambda o: _opens(o, book.portfolio))
    return PipelineResult(
        orders=orders,
        target_book=target,
        adjustments=[*room_cuts, *fx_cuts, *risk.adjustments],
        stale_buys=stale,
        decided_by=winner,
        winner_return=None if exit_only else picks[0][0],
        exit_only=exit_only,
        proposed=list(proposed),
        # every opening order, long or short, is the winner's share (BE-50)
        attribution={o.ticker: {winner: 1.0} for o in orders if _opens(o, book.portfolio)},
        lots=lots,
        fx_missing=unrated,
        held_unscored=still_held(keep, risk.orders, book.portfolio.positions),
    )


def _from_targets(
    constructor: PortfolioConstructor,
    signals: dict[str, dict[str, float]],
    book: BookInput,
    market: MarketView,
    make_id: ClientIdFn,
    strategies: Callable[[str], Decider] | None = None,
    fx: BookFx | None = None,
) -> PipelineResult:
    if not signals:
        # Not one of the book's strategies was scored (failed to load, not
        # subscribed): hold rather than read it as "exit everything".
        _log.warning("pipeline.no_signals", held=sorted(_held(book.portfolio)))
        if book.unscored:
            return _hold_all(TargetBook(), book, market)
        return PipelineResult(orders=[], target_book=TargetBook(), reason="no_signals")
    signals = _with_sell_band(signals, book, market, strategies)
    shorting = book.allow_short and _any_shorts(signals, strategies)
    if shorting:
        constructor = _long_short(book.construction)
    elif not constructor.settings.long_only:
        constructor = _long_only(book.construction)
    method = book.construction.signal_method or constructor.normalization()
    normalised = normalize(
        signals,
        method,
        long_only=constructor.settings.long_only,
        context=SignalContext(vols_annual=market.vols_annual),
    )
    if shorting:
        normalised = {
            sid: scores
            if _supports_short(strategies(sid) if strategies else None)
            else {t: max(v, 0.0) for t, v in scores.items()}
            for sid, scores in normalised.items()
        }
    # a strategy that failed as a whole keeps its part of the capital
    normalised = {**normalised, **{sid: {} for sid in book.unscored if sid not in normalised}}
    inputs = _construction_input(normalised, book, market)
    target = _checked_targets(constructor, inputs, book.construction.method)
    decision_date = market.as_of.date() if isinstance(market.as_of, datetime) else market.as_of
    keep = unscored_holdings(book.portfolio, book.unscored, book.prior_attribution, signals)
    raw = orders_from_targets(
        hold_targets(target.weights, book.portfolio, market.prices, keep, allow_short=shorting),
        book.portfolio,
        market.prices,
        buffer_fraction=book.construction.buffer_fraction,
        min_trade_weight=book.construction.min_trade_weight,
        as_of=decision_date,
        allow_short=shorting,
        plan_cash=0.0 if shorting else book.plan_cash,
    )
    owned = []
    wanted = without_closes(raw, book.portfolio.positions, keep)
    limits = constructor.settings
    shares = inputs.normalized_strategy_weights() if book.unscored else {}
    fitted = fit_openings(
        wanted,
        book.portfolio,
        market.prices,
        keep,
        limit=limits.max_gross,
        waiting=sum(shares[sid] for sid, failure in book.unscored.items() if failure.whole),
        net=(limits.min_net, limits.max_net) if shorting else (-math.inf, math.inf),
    )
    room_cuts = _room_cuts(wanted, fitted, book.portfolio)
    for order in fitted:
        owner = _dominant(target.attribution.get(order.ticker)) or _dominant(
            book.prior_attribution.get(order.ticker)
        )
        owned.append(
            replace(
                order, strategy_id=owner, client_id=make_id(owner, order.ticker, side_token(order))
            )
        )
    kept, stale = _drop_stale(owned, market, book.portfolio)
    kept, unrated, fx_cuts = drop_unrated(kept, fx, book.portfolio)
    risk, lots = _risk_and_lots(kept, book, market)
    return PipelineResult(
        orders=list(risk.orders),
        target_book=target,
        adjustments=[*room_cuts, *fx_cuts, *risk.adjustments],
        stale_buys=stale,
        # a held position keeps the shares it had: what was not scored today
        # would drop out of them
        attribution={
            t: dict(s)
            for t, s in target.attribution.items()
            if t in target.weights and not (t in keep and book.prior_attribution.get(t))
        },
        lots=lots,
        proposed=owned,
        fx_missing=unrated,
        held_unscored=still_held(keep, risk.orders, book.portfolio.positions),
    )


def _with_sell_band(
    signals: dict[str, dict[str, float]],
    book: BookInput,
    market: MarketView,
    strategies: Callable[[str], Decider] | None,
) -> dict[str, dict[str, float]]:
    """``signals`` plus, for a strategy with a separate sell rank, its score
    of each held name it owns that left the top slice and is still inside
    the band. A name nobody of the book's strategies owns is never added, so
    nothing is bought from the band."""
    if strategies is None:
        return signals
    out = dict(signals)
    for sid, scores in signals.items():
        band_scores = getattr(strategies(sid), "band_scores", None)
        if not callable(band_scores):
            continue
        band = cast(dict[str, float], band_scores(market.as_of))
        kept = {
            t: band[t]
            for t, quantity in book.portfolio.positions.items()
            if quantity > 0
            and t in band
            and t not in scores
            and book.prior_attribution.get(t, {}).get(sid)
        }
        if kept:
            out[sid] = {**scores, **kept}
    return out


# ---- helpers ---------------------------------------------------------------------


def _hold_all(
    target: TargetBook, book: BookInput, market: MarketView, policy: RiskPolicy | None = None
) -> PipelineResult:
    """Nobody could judge the book today, so nothing is decided and every
    position is held. The risk rules still run: a sell one of them forces (a
    margin call, a holding limit) never waits for a score."""
    risk, lots = _risk_and_lots([], book, market, policy)
    return PipelineResult(
        orders=list(risk.orders),
        target_book=target,
        adjustments=list(risk.adjustments),
        reason=None if risk.orders else "not_scored",
        lots=lots,
        held_unscored=still_held(_held(book.portfolio), risk.orders, book.portfolio.positions),
    )


def _scored_owner(
    book: BookInput,
    market: MarketView,
    signals: Mapping[str, Mapping[str, float]],
    failed: Collection[str],
) -> str | None:
    """The strategy that was scored today and owns the most of the book."""
    values: dict[str, float] = {}
    for ticker, quantity in book.portfolio.positions.items():
        for sid, share in book.prior_attribution.get(ticker, {}).items():
            if share and sid in signals and sid not in failed:
                worth = abs(share * quantity * market.prices.get(ticker, 0.0))
                values[sid] = values.get(sid, 0.0) + worth
    return min(values, key=lambda sid: (-values[sid], sid)) if values else None


def _room_cuts(
    before: Sequence[Order], after: Sequence[Order], portfolio: Portfolio
) -> list[RiskAdjustment]:
    """One adjustment per opening order of ``before`` that is smaller, or
    gone, in ``after``. A close that was held is in ``held_unscored``."""
    left = {o.client_id: o.quantity for o in after}
    return [
        RiskAdjustment(
            ticker=o.ticker,
            side=o.side,
            rule=UNSCORED_RULE,
            original_quantity=o.quantity,
            adjusted_quantity=left.get(o.client_id, 0.0),
            reason="the room is kept for what could not be scored today",
        )
        for o in before
        if _opens(o, portfolio) and left.get(o.client_id, 0.0) < o.quantity
    ]


def _checked_targets(
    constructor: PortfolioConstructor, inp: ConstructionInput, name: str
) -> TargetBook:
    """``constructor``'s target book, or :class:`ConstructorFailed` naming
    it when it raised or returned weights no book may trade (P28)."""
    try:
        target = constructor.target_weights(inp)
    except Exception as exc:
        raise ConstructorFailed(name, f"{type(exc).__name__}: {exc}") from exc
    bad = sorted(t for t, w in target.weights.items() if not math.isfinite(float(w)))
    if bad:
        raise ConstructorFailed(name, f"non-finite target weights for {', '.join(bad)}")
    if constructor.settings.long_only:
        short = sorted(t for t, w in target.weights.items() if float(w) < 0.0)
        if short:
            raise ConstructorFailed(
                name, f"negative target weights in a long-only book for {', '.join(short)}"
            )
    return target


def _construction_input(
    signals: Mapping[str, Mapping[str, float]], book: BookInput, market: MarketView
) -> ConstructionInput:
    weights = None
    if book.strategy_weights is not None:
        weights = {sid: float(book.strategy_weights[sid]) for sid in signals}
    decision_date = market.as_of.date() if isinstance(market.as_of, datetime) else market.as_of
    return ConstructionInput(
        signals=signals,
        portfolio=book.portfolio,
        prices=market.prices,
        as_of=decision_date,
        strategy_weights=weights,
        vols_annual=market.vols_annual,
        asset_classes=market.asset_classes,  # type: ignore[arg-type]
        returns_history=market.returns_history,
        volumes=market.volumes or {},
        factor_exposures=market.factor_exposures,
    )


def _supports_short(strategy: object) -> bool:
    return bool(getattr(strategy, "supports_short", False))


def _any_shorts(
    signals: Mapping[str, Mapping[str, float]], strategies: Callable[[str], Decider] | None
) -> bool:
    """Any of the book's signalling strategies may short."""
    return strategies is not None and any(_supports_short(strategies(s)) for s in signals)


def _long_short(construction: ConstructionSettings) -> PortfolioConstructor:
    """The book's constructor with negative weights allowed."""
    params = {**construction.params, "long_only": False}
    return construction.model_copy(update={"params": params}).build()


def _long_only(construction: ConstructionSettings) -> PortfolioConstructor:
    """The book's constructor as a cash book: long-only, at most 1.0 gross,
    no neutrality (a book that cannot short, or has no strategy that may)."""
    params = {
        **construction.params,
        "long_only": True,
        "max_gross": min(float(construction.params.get("max_gross", 1.0)), 1.0),
        "neutral": "none",
    }
    return construction.model_copy(update={"params": params}).build()


def _split_at_zero(orders: Sequence[Order], portfolio: Portfolio, may_short: bool) -> list[Order]:
    """Orders split at zero against the book; opening sells are dropped
    unless the strategy may short. A leg whose token matches the order's
    side keeps its client id."""
    out: list[Order] = []
    for leg in classify_all(orders, portfolio.positions):
        if leg.side == "sell" and leg.position_effect == "open" and not may_short:
            _log.info("pipeline.short_dropped", ticker=leg.ticker, quantity=leg.quantity)
            continue
        out.append(leg)
    return out


def _opens(order: Order, portfolio: Portfolio) -> bool:
    if order.position_effect is not None:
        return order.position_effect == "open"
    held = portfolio.positions.get(order.ticker, 0.0)
    return held >= 0 if order.side == "buy" else held <= 0


def _drop_stale(
    orders: Sequence[Order], market: MarketView, portfolio: Portfolio
) -> tuple[list[Order], list[str]]:
    """Opening orders on tickers without a fresh price are dropped; closes
    always go (BE-11)."""
    if market.buyable is None:
        return list(orders), []
    return drop_stale_opens(orders, market.buyable, portfolio.positions)


def _book_fx(
    book: BookInput,
    market: MarketView,
    signals: Mapping[str, Mapping[str, float]],
    orders: Sequence[Order] = (),
) -> BookFx | None:
    """The book's FX view of every ticker this decision touches, or
    ``None`` when the book has no currency or the market no rates."""
    if not book.currency or market.fx is None:
        return None
    tickers = [
        *market.prices,
        *book.portfolio.positions,
        *(t for scores in signals.values() for t in scores),
        *(o.ticker for o in orders),
    ]
    decision_date = market.as_of.date() if isinstance(market.as_of, datetime) else market.as_of
    day = market.fx_day or decision_date
    return book_fx(market.currencies, tickers, book.currency, market.fx, day)


def _in_book_currency(
    book: BookInput, market: MarketView, fx: BookFx
) -> tuple[BookInput, MarketView]:
    """The book and market with every price in the book's currency, what
    each position cost included. A ticker with no rate keeps its own price:
    only its closes can trade."""
    if fx.missing:
        _log.warning("pipeline.fx_missing", currency=fx.currency, missing=dict(fx.missing))
    market = replace(market, prices=fx.convert_prices(market.prices))
    context = book.risk_context
    if context is not None:
        context = replace(context, prices=fx.convert_prices(context.prices), fx=fx)
    portfolio = book.portfolio
    if portfolio.entries is not None:
        entries = {t: e.converted(fx.rate(t) or 1.0) for t, e in portfolio.entries.items()}
        portfolio = replace(portfolio, entries=entries)
    units = {t: portfolio.unit(t) * (fx.rate(t) or 1.0) for t in market.prices}
    portfolio = replace(portfolio, price_units=units)
    return replace(book, portfolio=portfolio, risk_context=context), market


def scale_order(order: Order, rate: float) -> Order:
    """``order`` with every price times ``rate`` (its size never changes)."""

    def scaled(value: float | None) -> float | None:
        return None if value is None else value * rate

    return replace(
        order,
        limit_price=scaled(order.limit_price),
        stop_price=scaled(order.stop_price),
        decision_price=scaled(order.decision_price),
    )


def orders_to_book(orders: Sequence[Order], fx: BookFx) -> list[Order]:
    """Orders priced in the instrument's currency, priced in the book's."""
    out = []
    for order in orders:
        rate = fx.rate(order.ticker)
        out.append(order if rate is None or rate == 1.0 else scale_order(order, rate))
    return out


def orders_to_native(orders: Sequence[Order], fx: BookFx) -> list[Order]:
    """Orders priced in the book's currency, priced in the instrument's
    again (the broker and the ledger read the instrument's)."""
    out = []
    for order in orders:
        rate = fx.rate(order.ticker)
        out.append(order if rate is None or rate == 1.0 else scale_order(order, 1.0 / rate))
    return out


def drop_unrated(
    orders: Sequence[Order], fx: BookFx | None, portfolio: Portfolio
) -> tuple[list[Order], dict[str, str], list[RiskAdjustment]]:
    """Opening orders on tickers with no FX rate into the book's currency,
    or one too old to measure a limit with (REQ-EXEC-SAFE-14), are dropped.
    The dict names the currency of each ticker with no rate, and every drop
    is an adjustment that names the pair. Closes always go."""
    if fx is None or not (fx.missing or fx.stale):
        return list(orders), {}, []
    kept: list[Order] = []
    missing: dict[str, str] = {}
    cuts: list[RiskAdjustment] = []
    for order in orders:
        problem = fx.problem(order.ticker)
        if problem is None or not _opens(order, portfolio):
            kept.append(order)
            continue
        if order.ticker in fx.missing:
            missing[order.ticker] = fx.missing[order.ticker]
        cuts.append(
            RiskAdjustment(
                ticker=order.ticker,
                side=order.side,
                rule=FX_RATE_RULE,
                original_quantity=order.quantity,
                adjusted_quantity=0.0,
                reason=problem,
            )
        )
    if cuts:
        _log.info(
            "pipeline.fx_opens_dropped",
            currency=fx.currency,
            reasons={c.ticker: c.reason for c in cuts},
        )
    return kept, dict(sorted(missing.items())), cuts


def _held(portfolio: Portfolio) -> list[str]:
    return [t for t, q in portfolio.positions.items() if abs(q) > 1e-12]


def _dominant(shares: Mapping[str, float] | None) -> str | None:
    """The strategy with the largest share (ties: lowest id)."""
    if not shares:
        return None
    return min(shares, key=lambda sid: (-abs(shares[sid]), sid))


def _default_client_id(as_of: date | datetime) -> ClientIdFn:
    def make(strategy_id: str | None, ticker: str, side: SideToken) -> str:
        return make_client_id(
            as_of=as_of,  # type: ignore[arg-type]
            strategy_id=strategy_id or PORTFOLIO_STRATEGY,
            ticker=ticker,
            side=side,
        )

    return make
