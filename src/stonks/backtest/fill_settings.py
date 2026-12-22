"""Settings models of the fill models in :mod:`stonks.backtest.fills`.

A leaf module: pydantic only, so :mod:`stonks.config` loads them without
numpy or pandas (performance plan row 4). ``stonks.backtest.fills``
re-exports every name here.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, ConfigDict, Field

if TYPE_CHECKING:  # pragma: no cover
    from stonks.backtest.fills import BarFillModel, FillModel, MinuteFillModel

SpreadEstimator = Literal["corwin_schultz", "abdi_ranaldo"]


class MarketStatsSpec(BaseModel):
    """Which lagged statistics a model needs, and over how many bars."""

    model_config = ConfigDict(frozen=True)

    adv_window: int = Field(default=20, ge=1)
    vol_window: int = Field(default=20, ge=2)
    #: Pairs of bars in the spread estimate (``spread_window + 1`` bars).
    spread_window: int = Field(default=20, ge=1)
    #: ``None`` skips the spread estimate.
    spread_estimator: SpreadEstimator | None = None

    @property
    def lookback_bars(self) -> int:
        """Bars before the first fill bar needed to fill every window."""
        spread = self.spread_window + 1 if self.spread_estimator else 0
        return max(self.adv_window, self.vol_window + 1, spread)

    def merge(self, other: MarketStatsSpec | None) -> MarketStatsSpec:
        if other is None:
            return self
        return MarketStatsSpec(
            adv_window=max(self.adv_window, other.adv_window),
            vol_window=max(self.vol_window, other.vol_window),
            spread_window=max(self.spread_window, other.spread_window),
            spread_estimator=self.spread_estimator or other.spread_estimator,
        )


class FillModelSettings(BaseModel):
    """Settings for ``BarFillModel``; see the module docstring."""

    model_config = ConfigDict(frozen=True)

    #: Largest fraction of the basis volume one order may take per bar;
    #: ``None`` disables the cap.
    max_participation: float | None = Field(default=0.10, gt=0.0, le=1.0)
    participation_basis: Literal["bar_volume", "adv"] = "bar_volume"
    carry_unfilled: bool = True
    allow_zero_volume: bool = False
    honour_limits: bool = True
    #: Longest decision-to-fill gap, in calendar days; ``None`` disables.
    #: Never shorter than two bars of the backtest interval (RS-14), so
    #: weekly, monthly and yearly bars still fill.
    max_gap_days: float | None = Field(default=7.0, gt=0.0)
    adv_window: int = Field(default=20, ge=1)

    def build(self) -> BarFillModel:
        from stonks.backtest.fills import BarFillModel

        return BarFillModel(self)


class MinuteFillSettings(BaseModel):
    """Settings for ``MinuteFillModel``. See the module docstring."""

    model_config = ConfigDict(frozen=True)

    #: Largest fraction of the minute's volume one order takes per bar.
    max_participation: float | None = Field(default=0.10, gt=0.0, le=1.0)
    carry_unfilled: bool = True
    allow_zero_volume: bool = False
    honour_limits: bool = True
    #: Most bars between the decision and the fill bar (``None`` disables).
    max_gap_bars: int | None = Field(default=5, ge=0)
    #: Day orders expire when the fill bar is in a later session.
    expire_at_session_end: bool = True
    #: Add the half spread of a recorded quote to the reference price.
    use_quote_spread: bool = True
    adv_window: int = Field(default=20, ge=1)

    def build(self) -> MinuteFillModel:
        from stonks.backtest.fills import MinuteFillModel

        return MinuteFillModel(self)


class ExecutionSettings(BaseModel):
    """Execution realism for a simulated broker: the fill model (``None`` =
    the legacy immediate fill) and cash-account settlement (``0`` = sale
    proceeds are available at once; ``1`` = T+1 business days)."""

    model_config = ConfigDict(frozen=True)

    fill: FillModelSettings | None = None
    settlement_days: int = Field(default=0, ge=0, le=5)

    def fill_model(self) -> FillModel:
        from stonks.backtest.fills import ImmediateFillModel

        return self.fill.build() if self.fill is not None else ImmediateFillModel()
