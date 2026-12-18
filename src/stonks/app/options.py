"""OptionsService: options research for the console and MCP (roadmap 17.6).

Reads stored chains with our implied vol and Greeks (the
:class:`~stonks.options.pricing.PricingModel` seam), lists the options
strategies and structures, draws a structure's expiry payoff, and runs an
options backtest with its validation as a background job.

Research only: nothing here places an order or writes to the lake. The
job writes nothing but its own row.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from datetime import date
from typing import Any, Literal, Self

from pydantic import BaseModel, Field, model_validator

from stonks.app.catalog import ParameterInfo
from stonks.app.context import AppContext
from stonks.app.errors import NotFoundError, ValidationError
from stonks.app.jobs import Job, JobContext, JobRunner
from stonks.app.lab_outcome import price_currency
from stonks.app.portfolio import PortfolioService
from stonks.app.serialize import FiniteFloat, to_jsonable
from stonks.app.strategies import SurvivalReportView
from stonks.core.options import OptionContract
from stonks.core.progress import current, plan, step
from stonks.fx.units import quote_units
from stonks.options.analytics import IvReason, analyze, shown_iv
from stonks.options.chain import ChainSnapshot, OptionQuote
from stonks.options.covered_calls import covered_call_yield
from stonks.options.data.evidence import SYNTHETIC_SOURCE, check_evidence
from stonks.options.data.freshness import (
    STALE_AFTER_TRADING_DAYS,
    market_today,
    trading_days_since,
)
from stonks.options.data.iv_history import (
    DEFAULT_LOOKBACK_DAYS,
    MIN_HISTORY_DAYS,
    IvHistoryStore,
    IvStats,
)
from stonks.options.market import PricingMarket, pricing_note
from stonks.options.payoff import (
    MAX_DTE,
    PayoffLeg,
    dated_payoff,
    payoff_structures,
    structure_payoff,
)
from stonks.options.pricing import default_model_for
from stonks.options.rates import TreasuryRateCurve
from stonks.options.risk import OptionRiskView, stress_grid
from stonks.options.store import OptionStore, UnderlyingSummary
from stonks.options.strategies import option_strategy_catalog
from stonks.options.strategy import OptionStrategy
from stonks.options.term import expiry_skew, term_structure

OPTIONS_BACKTEST_JOB = "options_backtest"

#: The expiry a chain shows when none is asked for: nearest this many days.
DEFAULT_CHAIN_DTE = 30
MAX_UNDERLYINGS = 10

Ticker = Field(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9._\-]+$")

# ---- views ---------------------------------------------------------------------------


class OptionUnderlyingView(BaseModel):
    underlying: str
    first_day: date
    last_day: date
    #: Days with a stored chain.
    days: int
    contracts: int
    sources: list[str]
    #: Generated chains only: fine for trying the tools, never evidence.
    synthetic: bool
    #: Stored quote rows and their size before compression, in bytes
    #: (an estimate, REQ-ADV-OPTDATA-16).
    rows: int = 0
    bytes: int = 0


class OptionQuoteView(BaseModel):
    contract_id: str
    bid: FiniteFloat = None
    ask: FiniteFloat = None
    #: The mid, else the last trade.
    mark: FiniteFloat = None
    volume: FiniteFloat = None
    open_interest: FiniteFloat = None
    #: Our implied vol: the vendor's when it sent one, else solved from the mark.
    iv: FiniteFloat = None
    #: Why ``iv`` is ``null``: ``no_two_sided_quote``, ``below_intrinsic``
    #: (the price is at or below what exercise is worth), ``no_spot``,
    #: ``expired`` or ``no_solution``. ``null`` when there is a vol.
    iv_reason: IvReason | None = None
    delta: FiniteFloat = None
    gamma: FiniteFloat = None
    #: Money per share per calendar day.
    theta: FiniteFloat = None
    #: Money per share per vol point.
    vega: FiniteFloat = None


class OptionChainRow(BaseModel):
    strike: float
    call: OptionQuoteView | None = None
    put: OptionQuoteView | None = None


class OptionChainView(BaseModel):
    underlying: str
    #: The chain's day: the last stored day on or before the one asked for.
    as_of: date
    spot: FiniteFloat = None
    #: Every expiry listed that day.
    expiries: list[date]
    #: The expiry the rows show.
    expiry: date | None = None
    days_to_expiry: int | None = None
    rows: list[OptionChainRow]
    #: Pricing models behind the Greeks.
    models: list[str]
    synthetic: bool
    #: ISO 4217 code the prices are in: the underlying's, null when unknown.
    currency: str | None = None
    #: US trading days from ``as_of`` to today (REQ-ADV-OPTDATA-14).
    trading_days_old: int = 0
    #: The quotes are more than ``STALE_AFTER_TRADING_DAYS`` trading days old.
    stale: bool = False
    #: One line when the vols and Greeks are priced at the flat fallback
    #: rate because no recent Treasury yields are stored (REQ-ADV-OPTPRICE-11).
    pricing_note: str | None = None


class OptionStrategyView(BaseModel):
    id: str
    hypothesis: str
    structures: list[str]
    parameters: list[ParameterInfo]


class OptionStructureView(BaseModel):
    name: str
    #: The parameters it reads (``dte``, ``delta``, ``long_delta``, ...).
    params: list[str]
    #: Its payoff includes one contract's worth of shares held.
    holds_shares: bool


_Delta = Field(default=None, gt=0.0, lt=1.0)


class OptionPayoffRequest(BaseModel):
    underlying: str = Ticker
    #: The chain's day (the last stored day on or before it); latest if unset.
    as_of: date | None = None
    structure: str = Field(min_length=1, max_length=64)
    dte: int = Field(default=35, ge=1, le=MAX_DTE)
    delta: float | None = _Delta
    long_delta: float | None = _Delta
    short_delta: float | None = _Delta
    wing_delta: float | None = _Delta
    #: Also draw the value on this day before expiry (after the chain's day,
    #: on or before the first leg's expiry), REQ-ADV-OPTVIEW-5.
    value_date: date | None = None

    def params(self) -> dict[str, float]:
        raw = {
            "dte": self.dte,
            "delta": self.delta,
            "long_delta": self.long_delta,
            "short_delta": self.short_delta,
            "wing_delta": self.wing_delta,
        }
        return {k: v for k, v in raw.items() if v is not None}


class PayoffLegView(BaseModel):
    instrument: str
    kind: Literal["option", "shares"]
    right: Literal["call", "put"] | None = None
    strike: float | None = None
    expiry: date | None = None
    #: Signed: contracts for an option, shares for stock. Negative is short.
    quantity: float
    #: Per share, now (the option's mark or the stock's close).
    price: float


class PayoffPointView(BaseModel):
    #: Underlying price at expiry.
    spot: float
    profit: float


class StressRowView(BaseModel):
    #: The underlying's move, e.g. -0.1 for minus 10 percent.
    spot_move: float
    #: Profit now against the structure's value today, one per vol shift.
    profits: list[float]


class StressGridView(BaseModel):
    """The structure repriced today under spot moves and vol shifts
    (REQ-ADV-OPTRISK-6). Vol shifts are absolute: 0.1 is 10 vol points."""

    vol_shifts: list[float]
    rows: list[StressRowView]
    #: The worst profit on the grid.
    worst: float


class OptionPayoffView(BaseModel):
    underlying: str
    as_of: date
    spot: float
    structure: str
    legs: list[PayoffLegView]
    points: list[PayoffPointView]
    #: Paid to open: positive for a debit, negative for a credit.
    cost: float
    #: ``null`` when the loss has no bound.
    max_loss: FiniteFloat = None
    #: ``null`` when the gain has no bound.
    max_gain: FiniteFloat = None
    breakevens: list[float]
    synthetic: bool
    #: ISO 4217 code of every amount: the underlying's, null when unknown.
    currency: str | None = None
    #: ``null`` when a leg has no spot to stress.
    stress: StressGridView | None = None
    #: Profit today by the underlying's price, from the pricing model at
    #: each leg's own implied vol (REQ-ADV-OPTVIEW-5). ``null`` when a leg
    #: has no vol.
    today: list[PayoffPointView] | None = None
    #: The same on ``value_date``, when one was asked for.
    value_date: date | None = None
    dated: list[PayoffPointView] | None = None
    #: US trading days from ``as_of`` to today (REQ-ADV-OPTDATA-14).
    trading_days_old: int = 0
    #: The chain is more than ``STALE_AFTER_TRADING_DAYS`` trading days old.
    stale: bool = False
    #: One line when the stress grid is priced at the flat fallback rate
    #: (REQ-ADV-OPTPRICE-11).
    pricing_note: str | None = None


class TermPointView(BaseModel):
    expiry: date
    days: int
    #: At-the-money implied vol, ``null`` when the expiry has none.
    atm_iv: FiniteFloat = None
    #: The strike of the straddle, nearest the spot.
    strike: FiniteFloat = None
    #: Call mid plus put mid at ``strike``, per share.
    straddle: FiniteFloat = None
    #: The move to expiry the straddle prices in, per share and over the spot.
    expected_move: FiniteFloat = None
    expected_move_pct: FiniteFloat = None


class SkewPointView(BaseModel):
    strike: float
    #: ``ln(strike / forward)``.
    log_moneyness: float
    iv: float
    #: The out-of-the-money side the vol is read from.
    right: Literal["call", "put"]


class IvRankView(BaseModel):
    """IV rank and IV percentile of the at-the-money vol of one expiry
    bucket, from the stored daily history (REQ-ADV-OPTVIEW-7,
    REQ-ADV-OPTDATA-10). Point in time: only history days on or before the
    chain's day are read."""

    #: Days to expiry of the bucket the vol is read at.
    bucket_days: int
    #: The last history day on or before the chain's day.
    as_of: date
    iv: float
    low: float
    high: float
    #: The calendar days of history the rank and percentile look back over.
    lookback_days: int
    #: History days inside the lookback, the last one included.
    days: int
    #: Days of history needed before a rank or percentile is given.
    min_days: int
    #: 0 to 100. ``null`` until ``days`` reaches ``min_days``.
    rank: FiniteFloat = None
    percentile: FiniteFloat = None


class OptionVolatilityView(BaseModel):
    """At-the-money term structure, one expiry's skew and the expected move
    to each expiry (REQ-ADV-OPTVIEW-6). Research only."""

    underlying: str
    as_of: date
    spot: FiniteFloat = None
    term: list[TermPointView]
    #: The expiry the skew is for: the one asked for, else nearest 30 days.
    skew_expiry: date | None = None
    skew: list[SkewPointView]
    synthetic: bool
    currency: str | None = None
    #: ``null`` when no IV history is stored on or before the chain's day.
    iv_rank: IvRankView | None = None


class CoveredCallRowView(BaseModel):
    """One held underlying and the call it could be written against."""

    underlying: str
    shares: float
    #: ``ok``, ``too_few_shares`` (under one contract, the yield still
    #: shows), ``no_call`` (no liquid call near the targets) or
    #: ``no_chain`` (no stored chain for the underlying).
    status: Literal["ok", "too_few_shares", "no_call", "no_chain"]
    as_of: date | None = None
    spot: float | None = None
    contracts: int = 0
    contract_id: str | None = None
    strike: float | None = None
    expiry: date | None = None
    days: int | None = None
    delta: FiniteFloat = None
    #: The call's bid per share, what a sale would get.
    premium: FiniteFloat = None
    #: Premium over the spot, and that times 365 over the days.
    premium_yield: FiniteFloat = None
    annualized_yield: FiniteFloat = None
    #: Premium of every contract the shares cover.
    income: float = 0.0
    #: The underlying's currency, null when unknown.
    currency: str | None = None


class CoveredCallsView(BaseModel):
    """Covered call yield on a portfolio's holdings (REQ-ADV-OPTVIEW-8).
    Research only: nothing is sold."""

    portfolio_id: str
    delta: float
    dte: int
    rows: list[CoveredCallRowView]
    #: Premium of every covered contract, in each underlying's currency.
    income: float


class OptionsBacktestRequest(BaseModel):
    strategy: str = Field(min_length=1, max_length=64)
    underlyings: list[str] = Field(min_length=1, max_length=MAX_UNDERLYINGS)
    start: date
    end: date
    cash: float = Field(default=100_000.0, gt=0, le=1e10)
    params: dict[str, Any] = Field(default_factory=dict[str, Any])
    #: Also run the validation checks (out of sample, deflated Sharpe,
    #: wider fills, missing quote days, doubled fees).
    validation: bool = True
    #: Trials run so far on this strategy, for the deflated Sharpe.
    trials: int = Field(default=1, ge=1, le=100_000)

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.start > self.end:
            raise ValueError("start must be on or before end")
        cleaned = [t.strip() for t in self.underlyings if t.strip()]
        if not cleaned:
            raise ValueError("name at least one underlying")
        self.underlyings = list(dict.fromkeys(cleaned))
        return self


class EquityPointView(BaseModel):
    date: date
    value: float


class OptionsBacktestView(BaseModel):
    strategy: str
    underlyings: list[str]
    start: date
    end: date
    days: int
    final_return: FiniteFloat = None
    sharpe: FiniteFloat = None
    max_drawdown: FiniteFloat = None
    cagr: FiniteFloat = None
    #: Combo fills.
    fills: int
    rejected: int
    #: Why combos were not filled, with counts.
    rejection_reasons: dict[str, int]
    equity: list[EquityPointView]
    #: The currency the underlyings share, null when they differ or it is unknown.
    currency: str | None = None
    sources: list[str]
    synthetic: bool
    validation: list[SurvivalReportView]
    #: ``passed`` when every check passed, ``not_run`` without validation.
    verdict: Literal["passed", "failed", "not_run"]
    #: Days of real (not generated) chains in the window, for the
    #: underlying with the fewest (REQ-ADV-OPTDATA-12).
    real_quote_days: int = 0
    #: Real quote days a result needs before it is evidence.
    min_real_quote_days: int = 0
    #: The result may be read as evidence: every underlying has enough real
    #: quote days. A passed verdict without it is still not evidence.
    evidence: bool = False
    #: Why the result is not evidence, in one line (``null`` when it is).
    evidence_note: str | None = None


# ---- helpers -------------------------------------------------------------------------


def _underlying_view(s: UnderlyingSummary) -> OptionUnderlyingView:
    return OptionUnderlyingView(
        underlying=s.underlying,
        first_day=s.first_day,
        last_day=s.last_day,
        days=s.days,
        contracts=s.contracts,
        sources=list(s.sources),
        synthetic=set(s.sources) == {SYNTHETIC_SOURCE},
        rows=s.rows,
        bytes=s.bytes,
    )


def _view_market(lake: Any) -> PricingMarket:
    """The Treasury market a view is priced in. It falls back to the flat
    rate on a day without recent yields, and the view says so."""
    return PricingMarket(TreasuryRateCurve.from_lake(lake))


def _age(day: date) -> tuple[int, bool]:
    """Trading days since ``day`` and whether that is stale."""
    old = trading_days_since(day, market_today())
    return old, old > STALE_AFTER_TRADING_DAYS


def _quote_view(
    quote: OptionQuote, spot: float | None, market: PricingMarket | None = None
) -> OptionQuoteView:
    a = analyze(quote, spot, market=market)
    g = a.greeks
    iv, iv_reason = shown_iv(a)
    return OptionQuoteView(
        contract_id=quote.contract_id,
        bid=quote.bid,
        ask=quote.ask,
        mark=a.mark,
        volume=quote.volume,
        open_interest=quote.open_interest,
        iv=iv,
        iv_reason=iv_reason,
        delta=g.delta if g else None,
        gamma=g.gamma if g else None,
        theta=g.theta_per_day if g else None,
        vega=g.vega_per_point if g else None,
    )


def _stress_view(
    legs: Sequence[PayoffLeg], snap: ChainSnapshot, market: PricingMarket | None = None
) -> StressGridView | None:
    """The structure's stress grid, its option legs at their own implied vol."""
    if snap.spot is None:
        return None
    positions: dict[str, float] = {}
    contracts: dict[str, OptionContract] = {}
    ivs: dict[str, float] = {}
    quotes = {q.contract_id: q for q in snap}
    for leg in legs:
        if leg.contract is None:
            positions[leg.shares or snap.underlying] = (
                positions.get(leg.shares or snap.underlying, 0.0) + leg.quantity
            )
            continue
        cid = leg.contract.contract_id
        positions[cid] = positions.get(cid, 0.0) + leg.quantity
        contracts[cid] = leg.contract
        quote = quotes.get(cid)
        iv = analyze(quote, snap.spot, market=market).iv if quote is not None else None
        if iv is not None:
            ivs[cid] = iv
    view = OptionRiskView(
        as_of=snap.as_of,
        contracts=contracts,
        ivs=ivs,
        spots={snap.underlying: snap.spot},
        market=market,
    )
    grid = stress_grid(positions, view)
    if grid is None:
        return None
    return StressGridView(
        vol_shifts=list(grid.vol_shifts),
        rows=[
            StressRowView(spot_move=m, profits=list(r))
            for m, r in zip(grid.spot_moves, grid.rows, strict=True)
        ],
        worst=grid.worst,
    )


def _leg_ivs(legs: Sequence[PayoffLeg], snap: ChainSnapshot) -> dict[str, float]:
    """Each option leg's implied vol on the chain's day, where it has one."""
    quotes = snap.by_id()
    out: dict[str, float] = {}
    for leg in legs:
        if leg.contract is None:
            continue
        quote = quotes.get(leg.contract.contract_id)
        iv = analyze(quote, snap.spot).iv if quote is not None else None
        if iv is not None:
            out[leg.contract.contract_id] = iv
    return out


def _points(points: Sequence[tuple[float, float]] | None) -> list[PayoffPointView] | None:
    if points is None:
        return None
    return [PayoffPointView(spot=s, profit=v) for s, v in points]


def _nearest_expiry(chain: ChainSnapshot, dte: int) -> date | None:
    listed = [e for e in chain.expiries() if e >= chain.as_of]
    if not listed:
        return None
    return min(listed, key=lambda e: (abs((e - chain.as_of).days - dte), e))


def _reason_kind(reason: str) -> str:
    """A rejection reason without its contract ids and amounts, so counts group."""
    if reason.startswith("no two-sided quote"):
        return "no two-sided quote"
    if reason.startswith("no price"):
        return "no underlying price"
    if "beyond the limit" in reason:
        return "net price beyond the limit"
    if reason.startswith("needs"):
        return "not enough cash"
    return reason.split(" for ")[0][:80]


def _strategy_view(cls: type[OptionStrategy]) -> OptionStrategyView:
    return OptionStrategyView(
        id=cls.id,
        hypothesis=cls.hypothesis,
        structures=list(cls.structures),
        parameters=[
            ParameterInfo(
                name=spec.name,
                kind=spec.kind,
                default=to_jsonable(spec.default),
                bounds=None if spec.bounds is None else to_jsonable(list(spec.bounds)),
                tunable=spec.tunable,
                description=spec.description,
            )
            for spec in cls.parameter_spec()
        ],
    )


# ---- the service ---------------------------------------------------------------------


class OptionsService:
    def __init__(
        self,
        context: AppContext,
        runner: JobRunner | None = None,
        portfolio: PortfolioService | None = None,
    ) -> None:
        self._ctx = context
        self._runner = runner
        self._portfolio = portfolio
        if runner is not None:
            runner.register(OPTIONS_BACKTEST_JOB, self._handle_backtest, restart="wait")

    # ---- reads ---------------------------------------------------------------------

    def underlyings(self) -> list[OptionUnderlyingView]:
        """Underlyings with stored chains, and the days they cover."""
        with self._ctx.lake() as lake:
            return [_underlying_view(s) for s in OptionStore(lake).underlyings()]

    def _snapshot(self, store: OptionStore, underlying: str, as_of: date | None) -> ChainSnapshot:
        day = store.latest_day(underlying, as_of)
        if day is None:
            when = f" on or before {as_of}" if as_of else ""
            raise NotFoundError(f"no stored option chain for {underlying}{when}")
        return store.chain(underlying, day)

    def chain(
        self, underlying: str, *, as_of: date | None = None, expiry: date | None = None
    ) -> OptionChainView:
        """One expiry of a stored chain with our implied vol and Greeks,
        calls and puts side by side by strike."""
        with self._ctx.lake() as lake:
            store = OptionStore(lake)
            snap = self._snapshot(store, underlying, as_of)
            sources = store.sources([underlying], snap.as_of, snap.as_of)
            currency = _underlying_currency(lake, underlying)
            market = _view_market(lake)
        expiries = snap.expiries()
        if expiry is not None and expiry not in expiries:
            raise NotFoundError(
                f"{underlying} lists no {expiry} expiry on {snap.as_of}; "
                f"listed: {', '.join(str(e) for e in expiries)}"
            )
        shown = expiry or _nearest_expiry(snap, DEFAULT_CHAIN_DTE)
        old, stale = _age(snap.as_of)
        by_strike: dict[float, OptionChainRow] = {}
        models: set[str] = set()
        for quote in snap.filter(expiry=shown) if shown else []:
            row = by_strike.setdefault(
                quote.contract.strike, OptionChainRow(strike=quote.contract.strike)
            )
            view = _quote_view(quote, snap.spot, market)
            if quote.contract.right == "call":
                row.call = view
            else:
                row.put = view
            models.add(default_model_for(quote.contract).name)
        return OptionChainView(
            underlying=underlying,
            as_of=snap.as_of,
            spot=snap.spot,
            expiries=expiries,
            expiry=shown,
            days_to_expiry=(shown - snap.as_of).days if shown else None,
            rows=[by_strike[k] for k in sorted(by_strike)],
            models=sorted(models),
            synthetic=set(sources) == {SYNTHETIC_SOURCE},
            currency=currency,
            trading_days_old=old,
            stale=stale,
            pricing_note=pricing_note(market, snap.as_of),
        )

    def strategies(self) -> list[OptionStrategyView]:
        """The options strategy catalog with each hypothesis and parameters."""
        return [_strategy_view(cls) for cls in option_strategy_catalog().values()]

    def structures(self) -> list[OptionStructureView]:
        """Structures a payoff can be drawn for."""
        return [
            OptionStructureView(name=s.name, params=list(s.params), holds_shares=s.holds_shares)
            for s in payoff_structures()
        ]

    def payoff(self, request: OptionPayoffRequest) -> OptionPayoffView:
        """One unit of a structure picked from a stored chain, and its
        profit at expiry over a range of underlying prices."""
        names = {s.name for s in payoff_structures()}
        if request.structure not in names:
            raise ValidationError(
                f"unknown structure {request.structure!r}; choose one of {sorted(names)}"
            )
        with self._ctx.lake() as lake:
            store = OptionStore(lake)
            snap = self._snapshot(store, request.underlying, request.as_of)
            sources = store.sources([request.underlying], snap.as_of, snap.as_of)
            currency = _underlying_currency(lake, request.underlying)
            market = _view_market(lake)
        built = structure_payoff(request.structure, snap, request.params())
        if built is None or snap.spot is None:
            raise ValidationError(
                f"the {snap.as_of} chain of {request.underlying} has no liquid legs for "
                f"{request.structure} near {request.dte} days"
            )
        p = built.payoff
        old, stale = _age(snap.as_of)
        first_expiry = min(
            (leg.contract.expiry for leg in built.legs if leg.contract is not None),
            default=None,
        )
        if request.value_date is not None and (
            request.value_date <= snap.as_of
            or (first_expiry is not None and request.value_date > first_expiry)
        ):
            raise ValidationError(
                f"pick a value date after {snap.as_of} and on or before {first_expiry}, "
                "the first leg's expiry"
            )
        spots = [s for s, _ in p.points]
        ivs = _leg_ivs(built.legs, snap)
        today = dated_payoff(built.legs, ivs, as_of=snap.as_of, value_date=snap.as_of, spots=spots)
        dated = (
            dated_payoff(
                built.legs, ivs, as_of=snap.as_of, value_date=request.value_date, spots=spots
            )
            if request.value_date is not None
            else None
        )
        return OptionPayoffView(
            underlying=request.underlying,
            as_of=snap.as_of,
            spot=snap.spot,
            structure=request.structure,
            legs=[
                PayoffLegView(
                    instrument=leg.contract.contract_id if leg.contract else str(leg.shares),
                    kind="option" if leg.contract else "shares",
                    right=leg.contract.right if leg.contract else None,
                    strike=leg.contract.strike if leg.contract else None,
                    expiry=leg.contract.expiry if leg.contract else None,
                    quantity=leg.quantity,
                    price=leg.price,
                )
                for leg in built.legs
            ],
            points=[PayoffPointView(spot=s, profit=v) for s, v in p.points],
            cost=p.cost,
            max_loss=p.max_loss,
            max_gain=p.max_gain,
            breakevens=list(p.breakevens),
            synthetic=set(sources) == {SYNTHETIC_SOURCE},
            stress=_stress_view(built.legs, snap, market),
            currency=currency,
            today=_points(today),
            value_date=request.value_date,
            dated=_points(dated),
            trading_days_old=old,
            stale=stale,
            pricing_note=pricing_note(market, snap.as_of),
        )

    def volatility(
        self,
        underlying: str,
        *,
        as_of: date | None = None,
        expiry: date | None = None,
        lookback_days: int = DEFAULT_LOOKBACK_DAYS,
    ) -> OptionVolatilityView:
        """The at-the-money term structure, the expected move to each expiry
        and one expiry's skew of a stored chain (REQ-ADV-OPTVIEW-6), and the
        IV rank and percentile of its day over ``lookback_days``
        (REQ-ADV-OPTVIEW-7)."""
        with self._ctx.lake() as lake:
            store = OptionStore(lake)
            snap = self._snapshot(store, underlying, as_of)
            sources = store.sources([underlying], snap.as_of, snap.as_of)
            currency = _underlying_currency(lake, underlying)
            stats = IvHistoryStore(lake).stats(underlying, snap.as_of, lookback_days=lookback_days)
        expiries = snap.expiries()
        if expiry is not None and expiry not in expiries:
            raise NotFoundError(
                f"{underlying} lists no {expiry} expiry on {snap.as_of}; "
                f"listed: {', '.join(str(e) for e in expiries)}"
            )
        shown = expiry or _nearest_expiry(snap, DEFAULT_CHAIN_DTE)
        return OptionVolatilityView(
            underlying=underlying,
            as_of=snap.as_of,
            spot=snap.spot,
            term=[
                TermPointView.model_validate(p, from_attributes=True) for p in term_structure(snap)
            ],
            skew_expiry=shown,
            skew=[
                SkewPointView.model_validate(p, from_attributes=True)
                for p in (expiry_skew(snap, shown) if shown else [])
            ],
            synthetic=set(sources) == {SYNTHETIC_SOURCE},
            currency=currency,
            iv_rank=_iv_rank_view(stats),
        )

    def covered_calls(
        self, portfolio_id: str, *, delta: float = 0.30, dte: int = 30
    ) -> CoveredCallsView:
        """For each long stock holding of the portfolio, the call nearest
        ``delta`` and ``dte`` on its latest stored chain and the premium
        yield of writing it (REQ-ADV-OPTVIEW-8)."""
        if self._portfolio is None:  # pragma: no cover - wired in services
            raise ValidationError("covered calls need the portfolio service")
        book = self._portfolio.current(portfolio_id)
        held = [p for p in book.positions if p.quantity > 0 and p.multiplier == 1.0]
        rows: list[CoveredCallRowView] = []
        with self._ctx.lake() as lake:
            store = OptionStore(lake)
            for position in sorted(held, key=lambda p: p.ticker):
                day = store.latest_day(position.ticker)
                if day is None:
                    rows.append(
                        CoveredCallRowView(
                            underlying=position.ticker,
                            shares=position.quantity,
                            status="no_chain",
                            currency=position.currency,
                        )
                    )
                    continue
                found = covered_call_yield(
                    store.chain(position.ticker, day), position.quantity, delta=delta, dte=dte
                )
                row = CoveredCallRowView.model_validate(found, from_attributes=True)
                row.currency = position.currency
                rows.append(row)
        return CoveredCallsView(
            portfolio_id=portfolio_id,
            delta=delta,
            dte=dte,
            rows=rows,
            income=sum(r.income for r in rows),
        )

    # ---- backtests -----------------------------------------------------------------

    def _strategy(self, request: OptionsBacktestRequest) -> type[OptionStrategy]:
        catalog = option_strategy_catalog()
        cls = catalog.get(request.strategy)
        if cls is None:
            raise ValidationError(
                f"unknown options strategy {request.strategy!r}; choose one of {sorted(catalog)}"
            )
        try:
            cls(request.params or None)
        except (TypeError, ValueError) as exc:
            raise ValidationError(f"bad parameters for {request.strategy}: {exc}") from None
        return cls

    def submit_backtest(
        self, request: OptionsBacktestRequest, *, owner_id: str | None = None
    ) -> Job:
        if self._runner is None:  # pragma: no cover - wiring error
            raise RuntimeError("OptionsService has no job runner")
        self._strategy(request)
        with self._ctx.lake() as lake:
            sources = OptionStore(lake).sources(request.underlyings, request.start, request.end)
        if not sources:
            raise ValidationError(
                f"no stored option chains for {', '.join(request.underlyings)} between "
                f"{request.start} and {request.end}; load them with stonks options ingest"
            )
        return self._runner.submit(
            OPTIONS_BACKTEST_JOB, request.model_dump(mode="json"), owner_id=owner_id
        )

    def run_backtest(
        self, request: OptionsBacktestRequest, progress: JobContext | None = None
    ) -> OptionsBacktestView:
        from stonks.backtest.options_engine import (
            OptionMarketData,
            OptionsBacktestConfig,
            OptionsBacktester,
        )
        from stonks.options.validation import (
            OptionValidationSettings,
            validate_option_strategy,
        )

        cls = self._strategy(request)
        params = request.params or None
        with self._ctx.lake() as lake:
            data = OptionMarketData.from_lake(lake, request.underlyings, request.start, request.end)
            sources = OptionStore(lake).sources(request.underlyings, request.start, request.end)
            currency = price_currency(lake, request.underlyings)
            proof = check_evidence(
                lake,
                request.underlyings,
                request.start,
                request.end,
                minimum=OptionValidationSettings().min_real_quote_days,
            )
        config = OptionsBacktestConfig(
            start=request.start,
            end=request.end,
            underlyings=request.underlyings,
            initial_cash=request.cash,
        )
        plan([("backtest", "Backtesting", 5), ("checks", "Running the validation checks", 5)])
        with step("backtest", "Backtesting", weight=5, detail=request.strategy):
            result = OptionsBacktester(cls(params), data, config).run()
        reports: list[SurvivalReportView] = []
        if request.validation:
            with step("checks", "Running the validation checks", weight=5):
                reports = [
                    SurvivalReportView(
                        test_id=r.test_id, passed=r.passed, metrics=dict(r.metrics), notes=r.notes
                    )
                    for r in validate_option_strategy(
                        cls, params, data, config, OptionValidationSettings(n_trials=request.trials)
                    )
                ]
        else:
            current().child_status("checks", "skipped")
        r = result.report
        verdict: Literal["passed", "failed", "not_run"] = (
            "not_run" if not reports else "passed" if all(x.passed for x in reports) else "failed"
        )
        return OptionsBacktestView(
            strategy=request.strategy,
            underlyings=request.underlyings,
            start=request.start,
            end=request.end,
            days=r.n_bars,
            final_return=r.final_return,
            sharpe=r.sharpe,
            max_drawdown=r.max_drawdown,
            cagr=r.cagr,
            fills=result.n_fills,
            rejected=len(result.rejections),
            rejection_reasons=dict(Counter(_reason_kind(x.reason) for x in result.rejections)),
            equity=[
                EquityPointView(date=d, value=v)
                for d, v in zip(r.equity_dates, r.equity_curve, strict=True)
            ],
            sources=sources,
            synthetic=set(sources) == {SYNTHETIC_SOURCE},
            validation=reports,
            verdict=verdict,
            currency=currency,
            real_quote_days=proof.real_days,
            min_real_quote_days=proof.minimum,
            evidence=proof.evidence,
            evidence_note=proof.note,
        )

    def _handle_backtest(self, params: dict[str, Any], ctx: JobContext) -> OptionsBacktestView:
        return self.run_backtest(OptionsBacktestRequest.model_validate(params), progress=ctx)


def _underlying_currency(lake: Any, underlying: str) -> str | None:
    """The unit the underlying is quoted in; ``None`` when the lake does not say."""
    try:
        return quote_units(lake, [underlying]).get(underlying)
    except Exception:  # a lake without the table still shows a chain
        return None


def _iv_rank_view(stats: IvStats | None) -> IvRankView | None:
    if stats is None:
        return None
    return IvRankView(
        bucket_days=stats.bucket_days,
        as_of=stats.as_of,
        iv=stats.iv,
        low=stats.low,
        high=stats.high,
        lookback_days=stats.lookback_days,
        days=stats.days,
        min_days=MIN_HISTORY_DAYS,
        rank=stats.rank,
        percentile=stats.percentile,
    )
