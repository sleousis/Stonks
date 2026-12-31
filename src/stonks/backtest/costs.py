"""Transaction cost models for the ``SimulatedBroker``.

``CostModel`` is the seam: given a ``Trade`` (what is being traded, at what
reference price, in which asset class, against how much bar volume) it
returns a ``TradeCost`` — the fill price after spread / slippage / impact
and the fee charged for the fill. The broker applies it; strategies never
see it.

Implementations
---------------
- ``FixedCostModel`` — the legacy behaviour: ``slippage_bps`` in the adverse
  direction plus a flat ``fee_per_trade``. ``SimulatedBroker``'s
  ``slippage_bps`` / ``fee_per_trade`` arguments build one of these.
- ``AssetClassCostModel`` — built from ``CostModelSettings``:

  * per asset class (falling back to ``default``): a fee of
    ``fee_flat + fee_bps * fill notional``, at least ``fee_min`` per order
    (:meth:`AssetClassCosts.fee`), and a ``half_spread_bps`` paid in the
    adverse direction;
  * volume-aware market impact (``impact_model``), capped at
    ``max_impact_bps``:

    - ``"sqrt"`` (default, legacy) — ``impact_bps * sqrt(quantity /
      bar_volume)``; ``impact_bps`` is the impact of trading the whole
      bar's volume. A zero-volume bar pays the cap (nothing traded, so any
      fill is maximally illiquid). Unknown volume (``None``, e.g. a
      production tick that has no bar volume) adds no impact.
    - ``"sqrt_vol"`` — volatility-scaled square root (Bacidore; Almgren et
      al.): ``impact_gamma * sigma_daily_bps * sqrt(quantity / adv)``.
    - ``"istar"`` — Kissell's I-Star: ``I = a1 (Q/ADV)^a2 sigma^a3`` bps
      with ``sigma`` the **annualised** volatility (decimal), split into a
      temporary part ``b1 I pov^a4`` and a permanent part ``(1 - b1) I``;
      a fill pays both. The defaults are Kissell's published US-equity
      estimates and **need calibration** (against paper fills, BL-32)
      before they are trusted.

    ``sqrt_vol`` and ``istar`` read the trade's **lagged** ``adv`` and
    ``sigma_daily`` (``stonks.backtest.fills.MarketStats``; the fill bar's
    own volume is not used). When either is unknown they fall back to the
    ``sqrt`` formula; a zero ADV pays the cap.
  * per-ticker half-spread (``half_spread_model``): ``"class"`` (default)
    uses the asset class's ``half_spread_bps``; ``"corwin_schultz"`` /
    ``"abdi_ranaldo"`` use the trade's lagged OHLC estimate
    (``stonks.features.spread``) clipped to ``[class half_spread_bps,
    max_half_spread_bps]``, and the class value when there is none.

  The engine computes the lagged statistics only when a model asks for
  them (``market_stats_spec``), so the default settings behave exactly as
  before.
  * per asset class, a broker ``commission`` schedule (``ibkr_fixed``,
    ``ibkr_tiered``) and the US regulatory fees (``us_sell_fees``), added to
    the fee (:mod:`stonks.backtest.commissions`, roadmap 23.2). Both are off
    by default; ``CostModelSettings.ibkr()`` turns them on for equities.
  * taxes a market takes on share trades (``market_taxes``, off by default):
    the country, the day and the exemptions decide the rate
    (:mod:`stonks.backtest.market_taxes`). The tax is part of the fee and
    also apart in ``TradeCost.tax``;
  * the cost of changing currency (``conversion``, off by default): a book
    has one currency (REQ-LAB-DATA-15), so a trade in another one converts
    the money each way at a commission and a spread
    (:class:`CurrencyConversionCosts`). It is part of the fee and also apart
    in ``TradeCost.conversion``;
  * the execution algo assumption (``exec_algo``, roadmap 23.16, off by
    default): the half spread and the impact are scaled by the algo's
    ``spread_factor`` and ``impact_factor`` and its ``timing_bps`` is added
    (``stonks.execution.algos``). A book that trades with VWAP in
    production backtests with the same assumption, and TCA by algo checks
    it.

Contract: a model's fill price and fee must be non-decreasing in
``quantity`` on the adverse side. The broker relies on this to scale
unaffordable buys down (a smaller order never costs more per unit).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING, Any, Literal, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from stonks.backtest.commissions import (
    COMMISSIONS,
    CommissionSettings,
    CryptoExchangeChoice,
    commission_fee,
    regulatory_fee,
)
from stonks.backtest.fill_settings import MarketStatsSpec
from stonks.backtest.market_taxes import MarketTaxSettings
from stonks.core.types import AssetClass, OrderSide

if TYPE_CHECKING:
    from stonks.execution.algos import AlgoCostAssumption

_BPS = 10_000.0

#: The least fee of an order in the typical costs, in the price's currency.
#: A round figure near what brokers publish: IBKR Pro Fixed takes at least
#: USD 1.00 (:class:`~stonks.backtest.commissions.IbkrFixedFees`).
TYPICAL_LEAST_FEE = 1.0

ImpactModel = Literal["sqrt", "sqrt_vol", "istar"]
HalfSpreadModel = Literal["class", "corwin_schultz", "abdi_ranaldo"]


@dataclass(frozen=True)
class Trade:
    ticker: str
    side: OrderSide
    quantity: float
    #: Reference price before costs (the bar open the order fills at).
    price: float
    asset_class: AssetClass = "equity"
    #: Units traded in the bar the order fills in; ``None`` when unknown.
    bar_volume: float | None = None
    #: Median volume of the prior bars (lagged); ``None`` when unknown.
    adv: float | None = None
    #: Per-bar std of log returns over the prior bars (lagged, decimal).
    sigma_daily: float | None = None
    #: Per-ticker half-spread estimate in bps (lagged); ``None`` = unknown.
    half_spread_bps: float | None = None
    #: Half the spread of a recorded quote in bps, known for this fill. It
    #: replaces the guess per asset class, and a flat slippage when it is
    #: more (REQ-LEAD-TICK-4). ``None`` = no quote.
    quoted_half_spread_bps: float | None = None
    #: Bars per year of the backtest interval on this asset class's calendar
    #: (``backtest.calendar``), to annualise ``sigma_daily``; ``None`` falls
    #: back to ``IStarSettings.periods_per_year``.
    periods_per_year: float | None = None
    #: The day of the trade, which picks a market tax's rate. ``None``: the
    #: day in ``MarketTaxSettings.on``.
    day: date | None = None
    #: Units of the book's currency per unit of the price's, when the two
    #: differ and the trade converts money. ``None``: the same currency.
    fx_rate: float | None = None


@dataclass(frozen=True)
class TradeCost:
    fill_price: float
    #: Everything charged in cash, ``tax`` included.
    fee: float
    #: The part of ``fee`` a market takes as tax.
    tax: float = 0.0
    #: The part of ``fee`` the currency conversion takes.
    conversion: float = 0.0


@runtime_checkable
class CostModel(Protocol):
    def cost(self, trade: Trade) -> TradeCost: ...


def _adverse(price: float, side: OrderSide, bps: float) -> float:
    shift = price * bps / _BPS
    return price + shift if side == "buy" else price - shift


class FixedCostModel:
    """Flat per-trade fee plus constant adverse slippage in bps, or half a
    recorded quote's spread when that is more."""

    def __init__(self, slippage_bps: float = 0.0, fee_per_trade: float = 0.0) -> None:
        self._slippage_bps = slippage_bps
        self._fee = fee_per_trade

    def cost(self, trade: Trade) -> TradeCost:
        slippage = max(self._slippage_bps, _known(trade.quoted_half_spread_bps) or 0.0)
        return TradeCost(
            fill_price=_adverse(trade.price, trade.side, slippage),
            fee=self._fee,
        )


class AssetClassCosts(BaseModel):
    """Fee and spread for one asset class."""

    model_config = ConfigDict(frozen=True)

    fee_flat: float = Field(
        default=0.0, ge=0.0, description="Per order, in the instrument's currency."
    )
    fee_bps: float = Field(default=0.0, ge=0.0)
    half_spread_bps: float = Field(default=0.0, ge=0.0)
    #: The least ``fee_flat + fee_bps`` comes to on one order, in the price's
    #: currency (0: none). A broker commission has its own minimum.
    fee_min: float = Field(
        default=0.0, ge=0.0, description="The least fee per order, in the instrument's currency."
    )
    #: The least fee never takes more than this share of the trade's value.
    fee_min_share: float = Field(default=0.01, gt=0.0, le=1.0)
    #: Broker commission schedule (``stonks.backtest.commissions.COMMISSIONS``).
    commission: str = "none"
    #: Pay the US regulatory fees (SEC and FINRA TAF on sales, CAT on both).
    us_sell_fees: bool = False

    @field_validator("commission")
    @classmethod
    def _known_commission(cls, name: str) -> str:
        if name not in COMMISSIONS:
            raise ValueError(f"unknown commission {name!r}; choose from {sorted(COMMISSIONS)}")
        return name

    def fee(self, value: float) -> float:
        """The fee on a trade of ``value``, before any commission schedule."""
        least = min(self.fee_min, self.fee_min_share * value)
        return max(self.fee_flat + self.fee_bps / _BPS * value, least)


class IStarSettings(BaseModel):
    """Kissell's I-Star parameters: ``I = a1 (Q/ADV)^a2 sigma^a3`` bps, with
    a temporary part ``b1 I pov^a4`` and a permanent part ``(1 - b1) I``.
    The defaults are Kissell's published US-equity estimates, **not
    calibrated** for this system; treat them as a starting point."""

    model_config = ConfigDict(frozen=True)

    a1: float = Field(default=708.0, ge=0.0)
    a2: float = Field(default=0.55, gt=0.0)
    a3: float = Field(default=0.71, ge=0.0)
    a4: float = Field(default=0.5, ge=0.0)
    b1: float = Field(default=0.98, ge=0.0, le=1.0)
    #: Assumed participation rate of the execution (percent of volume).
    pov: float = Field(default=0.10, gt=0.0, le=1.0)
    #: Bars per year, to annualise ``sigma_daily`` when the trade does not
    #: carry its own (RS-19: the broker fills it per interval and class).
    periods_per_year: float = Field(default=252.0, gt=0.0)


class ExecAlgoAssumption(BaseModel):
    """``[backtest.costs.exec_algo]``: the execution algo the fills assume."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    params: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _known(self) -> ExecAlgoAssumption:
        from stonks.execution.algos import cost_assumption_of

        cost_assumption_of(self.name, self.params)  # AlgoParamsError is a ValueError
        return self


class CurrencyConversionCosts(BaseModel):
    """``[backtest.costs.conversion]``: what a trade in another currency than
    the book's pays to convert the money, on the way in and on the way out.
    Free by default. The typical figures are the ones a live book plans with
    (``stonks.execution.fx_conversion``)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    #: The broker's commission on the converted value.
    commission_bps: float = Field(default=0.0, ge=0.0)
    #: The least commission per conversion, in the book's currency.
    commission_min: float = Field(default=0.0, ge=0.0)
    #: The least commission never takes more than this share of the value.
    commission_min_share: float = Field(default=0.01, gt=0.0, le=1.0)
    #: The spread paid on the rate.
    spread_bps: float = Field(default=0.0, ge=0.0)

    @property
    def charges(self) -> bool:
        return self.commission_bps > 0 or self.commission_min > 0 or self.spread_bps > 0

    def cost(self, value: float) -> float:
        """What converting ``value`` costs, both in the book's currency."""
        least = min(self.commission_min, self.commission_min_share * value)
        return max(self.commission_bps / _BPS * value, least) + self.spread_bps / _BPS * value

    def scaled(self, m: float) -> CurrencyConversionCosts:
        return self.model_copy(
            update={
                "commission_bps": self.commission_bps * m,
                "commission_min": self.commission_min * m,
                "commission_min_share": (
                    min(self.commission_min_share * m, 1.0)
                    if self.commission_min * m > 0
                    else self.commission_min_share
                ),
                "spread_bps": self.spread_bps * m,
            }
        )

    @classmethod
    def typical(cls) -> CurrencyConversionCosts:
        from stonks.execution.fx_conversion import FxConversionSettings

        live = FxConversionSettings()
        return cls(
            commission_bps=live.commission_bps,
            commission_min=live.commission_min,
            spread_bps=live.spread_bps,
        )


class CostModelSettings(BaseModel):
    """Settings for ``AssetClassCostModel``. Zero costs by default;
    ``CostModelSettings.realistic()`` is a sensible starting point."""

    model_config = ConfigDict(frozen=True)

    default: AssetClassCosts = AssetClassCosts()
    asset_classes: dict[AssetClass, AssetClassCosts] = Field(default_factory=dict)
    #: Square-root-law impact, in bps, of an order the size of the whole bar.
    impact_bps: float = Field(default=0.0, ge=0.0)
    #: Cap on the impact term, in bps.
    max_impact_bps: float = Field(default=500.0, ge=0.0)
    impact_model: ImpactModel = "sqrt"
    #: ``sqrt_vol``: impact of trading one ADV, in daily sigmas.
    impact_gamma: float = Field(default=1.0, ge=0.0)
    istar: IStarSettings = IStarSettings()
    #: Rates of the commission schedules and regulatory fees (23.2).
    commissions: CommissionSettings = CommissionSettings()
    #: Taxes on share trades, such as UK stamp duty (REQ-LAB-DATA-21).
    market_taxes: MarketTaxSettings = MarketTaxSettings()
    #: Converting money for a trade in another currency (REQ-LAB-DATA-15).
    conversion: CurrencyConversionCosts = CurrencyConversionCosts()
    half_spread_model: HalfSpreadModel = "class"
    #: Cap on a per-ticker half-spread estimate, in bps.
    max_half_spread_bps: float = Field(default=200.0, ge=0.0)
    #: Lagged-statistics windows, in bars (see ``MarketStatsSpec``).
    adv_window: int = Field(default=20, ge=1)
    vol_window: int = Field(default=20, ge=2)
    spread_window: int = Field(default=20, ge=1)
    #: The execution algo the fills assume (``None``: plain orders).
    exec_algo: ExecAlgoAssumption | None = None

    @model_validator(mode="after")
    def _sell_prices_stay_positive(self) -> CostModelSettings:
        for costs in (self.default, *self.asset_classes.values()):
            half_spread = costs.half_spread_bps
            if self.half_spread_model != "class":
                half_spread = max(half_spread, self.max_half_spread_bps)
            if half_spread + self.max_impact_bps >= _BPS:
                raise ValueError(
                    "half_spread_bps (or max_half_spread_bps) + max_impact_bps must be "
                    "below 10000 or sell fills would be at a non-positive price"
                )
        return self

    def for_asset_class(self, asset_class: AssetClass) -> AssetClassCosts:
        return self.asset_classes.get(asset_class, self.default)

    def one_way_cost_bps(self, asset_class: AssetClass, notional: float | None = None) -> float:
        """Cost of one small trade in bps of its notional: the class's
        half-spread plus ``fee_bps``. With a ``notional`` the flat fee and
        the least fee count too. Impact is left out (it depends on size)
        and so is a market tax (it depends on the company).
        Used for a rule's cost in Sharpe units (roadmap 22.7)."""
        costs = self.for_asset_class(asset_class)
        size = notional if notional is not None and notional > 0 else None
        fee_bps = costs.fee_bps if size is None else costs.fee(size) / size * _BPS
        if costs.commission == "crypto_exchange":
            # The route's rate, with its minimum and cap on a known size.
            rates = self.commissions
            route = (
                rates.crypto.rate_bps() if size is None else rates.crypto.fee(size) / size * _BPS
            )
            fee_bps += route * rates.commission_multiplier
        return costs.half_spread_bps + fee_bps

    def market_stats_spec(self) -> MarketStatsSpec | None:
        """The lagged statistics these settings read; ``None`` for the
        legacy ``sqrt`` + ``class`` combination, which reads none."""
        if self.impact_model == "sqrt" and self.half_spread_model == "class":
            return None
        return MarketStatsSpec(
            adv_window=self.adv_window,
            vol_window=self.vol_window,
            spread_window=self.spread_window,
            spread_estimator=None if self.half_spread_model == "class" else self.half_spread_model,
        )

    def build(self) -> AssetClassCostModel:
        return AssetClassCostModel(self)

    def scaled(self, multiplier: float) -> CostModelSettings:
        """A copy with every cost scaled by ``multiplier`` (the cost stress,
        P19). It scales ``fee_flat``, ``fee_bps``, the least fee and
        ``half_spread_bps`` per class, the impact coefficients
        (``impact_bps``, ``impact_gamma`` and
        ``istar.a1``) and ``commissions.commission_multiplier``, which the
        commission schedules, the US regulatory fees and the market taxes
        read, and the currency conversion. Every other
        setting (impact model, spread model, windows, schedules, exec algo)
        is kept. ``max_impact_bps`` scales too, but stays below the bound
        that keeps sell fills at a positive price. ``scaled(1.0)`` costs
        exactly what ``self`` costs."""
        m = float(multiplier)
        if m < 0:
            raise ValueError(f"a cost multiplier must be >= 0, got {m}")
        if m == 1.0:
            return self

        def scale(c: AssetClassCosts) -> AssetClassCosts:
            return c.model_copy(
                update={
                    "fee_flat": c.fee_flat * m,
                    "fee_bps": c.fee_bps * m,
                    "fee_min": c.fee_min * m,
                    "fee_min_share": (
                        min(c.fee_min_share * m, 1.0) if c.fee_min * m > 0 else c.fee_min_share
                    ),
                    "half_spread_bps": c.half_spread_bps * m,
                }
            )

        default = scale(self.default)
        classes = {k: scale(v) for k, v in self.asset_classes.items()}
        widest = max(c.half_spread_bps for c in (default, *classes.values()))
        if self.half_spread_model != "class":
            widest = max(widest, self.max_half_spread_bps)
        if widest >= _BPS:
            raise ValueError(f"a {m:g}x half spread reaches 100% of the price")
        headroom = (_BPS - widest) * 0.999
        return self.model_copy(
            update={
                "default": default,
                "asset_classes": classes,
                "impact_bps": self.impact_bps * m,
                "max_impact_bps": min(self.max_impact_bps * m, headroom),
                "impact_gamma": self.impact_gamma * m,
                "istar": self.istar.model_copy(update={"a1": self.istar.a1 * m}),
                "commissions": self.commissions.model_copy(
                    update={"commission_multiplier": self.commissions.commission_multiplier * m}
                ),
                "conversion": self.conversion.scaled(m),
            }
        )

    def charges_nothing(self) -> bool:
        """True when no trade can cost anything: no fee, spread, impact,
        commission, regulatory fee, market tax or exec algo cost. A
        commission schedule or ``us_sell_fees`` alone is a cost. Market taxes
        are one once they cover a ticker (``MarketTaxSettings.charges``). A
        conversion cost alone is not counted: it needs a foreign share."""
        algo = _algo_assumption(self.exec_algo)
        if algo is not None and algo.timing_bps != 0:
            return False
        commissions_off = self.commissions.commission_multiplier == 0
        if self.market_taxes.charges and not commissions_off:
            return False
        for c in (self.default, *self.asset_classes.values()):
            if c.fee_flat > 0 or c.fee_bps > 0 or c.fee_min > 0 or c.half_spread_bps > 0:
                return False
            if not commissions_off and (c.commission != "none" or c.us_sell_fees):
                return False
        if self.half_spread_model != "class" and self.max_half_spread_bps > 0:
            return False
        if self.impact_bps > 0:
            return False
        # the volume-aware models pay the cap on a zero ADV
        return self.impact_model == "sqrt" or self.max_impact_bps == 0

    @classmethod
    def realistic(cls) -> CostModelSettings:
        """Retail-broker-ish defaults: a tight spread and a small percentage
        on equities with a least fee per order, taker fees on crypto, a
        per-contract-style flat fee on commodities, wider spreads on bonds,
        and 100 bps of impact at full bar participation (roughly half a daily
        volatility).

        The least fee (:data:`TYPICAL_LEAST_FEE`, at most 1% of the trade) is
        what makes a small order dear. Without it a 200 order cost one cent
        in fees and a small book looked almost free."""
        least = TYPICAL_LEAST_FEE
        return cls(
            default=AssetClassCosts(half_spread_bps=2.0, fee_bps=0.5, fee_min=least),
            asset_classes={
                "equity": AssetClassCosts(half_spread_bps=2.0, fee_bps=0.5, fee_min=least),
                # The highest planned first-tier taker fee (REQ-LEAD-COIN-1).
                "crypto": AssetClassCosts(half_spread_bps=5.0, fee_bps=80.0),
                "commodity": AssetClassCosts(half_spread_bps=3.0, fee_flat=1.0),
                "bond": AssetClassCosts(half_spread_bps=5.0, fee_bps=1.0, fee_min=least),
            },
            impact_bps=100.0,
            max_impact_bps=500.0,
            market_taxes=MarketTaxSettings(enabled=True),
            conversion=CurrencyConversionCosts.typical(),
        )

    @classmethod
    def ibkr(cls, schedule: Literal["tiered", "fixed"] = "tiered") -> CostModelSettings:
        """``realistic()`` with IBKR Pro commissions (each with its own
        minimum) and the US regulatory fees on equities in place of
        ``fee_bps`` and the least fee (roadmap 23.2).
        Other asset classes keep their ``realistic()`` fees."""
        base = cls.realistic()
        equity = base.for_asset_class("equity").model_copy(
            update={
                "fee_bps": 0.0,
                "fee_min": 0.0,
                "commission": f"ibkr_{schedule}",
                "us_sell_fees": True,
            }
        )
        return base.model_copy(update={"asset_classes": {**base.asset_classes, "equity": equity}})

    @classmethod
    def for_crypto_exchange(
        cls,
        exchange: str | None,
        *,
        liquidity: Literal["taker", "maker"] = "taker",
        base: CostModelSettings | None = None,
    ) -> CostModelSettings:
        """``base`` (``realistic()`` when ``None``) with crypto charged the
        fees of route ``exchange`` (:mod:`stonks.backtest.crypto_fees`) in
        place of ``fee_bps`` and the least fee, or the highest planned first-tier
        taker fee when ``exchange`` is ``None`` (REQ-LEAD-COIN-1). The
        spread and every other class are kept."""
        base = cls.realistic() if base is None else base
        crypto = base.for_asset_class("crypto").model_copy(
            update={"fee_bps": 0.0, "fee_min": 0.0, "commission": "crypto_exchange"}
        )
        choice = CryptoExchangeChoice(exchange=exchange, liquidity=liquidity)
        return base.model_copy(
            update={
                "asset_classes": {**base.asset_classes, "crypto": crypto},
                "commissions": base.commissions.model_copy(update={"crypto": choice}),
            }
        )


class AssetClassCostModel:
    """Per-asset-class fee and half-spread (or a per-ticker estimate) plus
    market impact (square root, volatility-scaled square root or I-Star)."""

    def __init__(self, settings: CostModelSettings) -> None:
        self._settings = settings
        self._spec = settings.market_stats_spec()
        self._algo = _algo_assumption(settings.exec_algo)

    @property
    def market_stats_spec(self) -> MarketStatsSpec | None:
        return self._spec

    @property
    def settings(self) -> CostModelSettings:
        return self._settings

    @property
    def algo(self) -> AlgoCostAssumption | None:
        """The execution algo's cost factors, ``None`` for plain orders."""
        return self._algo

    def cost(self, trade: Trade) -> TradeCost:
        costs = self._settings.for_asset_class(trade.asset_class)
        temporary, permanent = self.impact_components(trade)
        spread = self._half_spread_bps(trade, costs)
        impact = temporary + permanent
        algo = self._algo
        if algo is not None:
            spread *= algo.spread_factor
            impact *= algo.impact_factor
        adverse_bps = spread + impact + (algo.timing_bps if algo is not None else 0.0)
        fill_price = _adverse(trade.price, trade.side, adverse_bps)
        fee = costs.fee(fill_price * trade.quantity)
        rates = self._settings.commissions
        if costs.commission != "none":
            fee += commission_fee(costs.commission, trade, fill_price, rates)
        if costs.us_sell_fees:
            fee += regulatory_fee(
                trade, fill_price, rates.us_regulatory, rates.commission_multiplier
            )
        tax = 0.0
        taxes = self._settings.market_taxes
        if taxes.charges and trade.asset_class == "equity":
            rate = taxes.bps(trade.ticker, trade.side, trade.day)
            tax = fill_price * trade.quantity * rate / _BPS * rates.commission_multiplier
        conversion = 0.0
        if trade.fx_rate is not None and self._settings.conversion.charges:
            value = fill_price * trade.quantity * trade.fx_rate
            conversion = self._settings.conversion.cost(value) / trade.fx_rate
        return TradeCost(
            fill_price=fill_price, fee=fee + tax + conversion, tax=tax, conversion=conversion
        )

    def impact_components(self, trade: Trade) -> tuple[float, float]:
        """``(temporary, permanent)`` impact in bps, capped together at
        ``max_impact_bps``. The square-root models are all temporary."""
        s = self._settings
        adv, sigma = _known(trade.adv), _known(trade.sigma_daily)
        if s.impact_model == "sqrt" or adv is None or sigma is None:
            return self._sqrt_bps(trade), 0.0
        if adv <= 0:
            return s.max_impact_bps, 0.0
        size = trade.quantity / adv
        if not math.isfinite(size):  # an ADV too small to divide by (BL-49)
            return s.max_impact_bps, 0.0
        if s.impact_model == "sqrt_vol":
            return min(s.impact_gamma * sigma * _BPS * math.sqrt(size), s.max_impact_bps), 0.0
        p = s.istar
        periods = trade.periods_per_year or p.periods_per_year
        sigma_annual = sigma * math.sqrt(periods)
        i_star = p.a1 * size**p.a2 * sigma_annual**p.a3
        temporary = p.b1 * i_star * p.pov**p.a4
        permanent = (1.0 - p.b1) * i_star
        total = temporary + permanent
        if not math.isfinite(total):
            return s.max_impact_bps * p.b1, s.max_impact_bps * (1.0 - p.b1)
        if total > s.max_impact_bps:
            scale = s.max_impact_bps / total
            return temporary * scale, permanent * scale
        return temporary, permanent

    def _sqrt_bps(self, trade: Trade) -> float:
        s = self._settings
        volume = trade.bar_volume
        if s.impact_bps == 0.0 or volume is None or math.isnan(volume):
            return 0.0
        if volume <= 0:
            return s.max_impact_bps
        return min(s.impact_bps * math.sqrt(trade.quantity / volume), s.max_impact_bps)

    def _half_spread_bps(self, trade: Trade, costs: AssetClassCosts) -> float:
        quoted = _known(trade.quoted_half_spread_bps)
        if quoted is not None:
            return min(quoted, self._settings.max_half_spread_bps)
        floor = costs.half_spread_bps
        estimate = _known(trade.half_spread_bps)
        if self._settings.half_spread_model == "class" or estimate is None:
            return floor
        return max(floor, min(estimate, self._settings.max_half_spread_bps))


def _algo_assumption(spec: ExecAlgoAssumption | None) -> AlgoCostAssumption | None:
    if spec is None:
        return None
    from stonks.execution.algos import cost_assumption_of

    return cost_assumption_of(spec.name, spec.params)


def _known(value: float | None) -> float | None:
    return None if value is None or math.isnan(value) else value
