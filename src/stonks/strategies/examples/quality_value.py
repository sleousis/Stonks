"""QualityValue — a point-in-time value + quality fundamentals strategy.

For each equity it scores:

- **value**: earnings yield (TTM net income / market cap) and free-cash-flow
  yield (TTM FCF / market cap), market cap = last close x shares outstanding;
- **quality**: return on equity (TTM net income / equity), gross margin
  (TTM gross profit / revenue) and low leverage (1 - liabilities / assets).

Each metric is clipped to a plausible range and scaled to ``[-1, 1]``; the
score is their weighted mean over the metrics that could be computed (the
weights are tunable). ``estimate_return`` maps the score to an expected
return (``return_scale * score``); ``decide`` holds the top-K picks equally
weighted and exits everything else.

Point in time (:mod:`stonks.strategies._fundamentals`): a statement row is
visible only from the day after its ``filing_date``, or ``period_end + missing_filing_lag_days`` when the filing date is unknown
(see :meth:`DuckDBLake.get_statement_history`). Flows are trailing twelve
months from the last four visible quarterlies, falling back to the latest
visible annual report when that is newer or the quarters are incomplete.
Fundamentals older than ``max_statement_age_days`` and prices older than a
few days (a delisted or halted name) produce no signal.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from stonks.core.params import ParameterSpec
from stonks.core.types import Features, Order, Portfolio
from stonks.strategies._common import iso
from stonks.strategies._fundamentals import FUNDAMENTAL_TABLES, FundamentalsReader
from stonks.strategies.base import BaseStrategy

# metric -> (weight param, lower clip, upper clip); scaled to [-1, 1].
_METRICS: dict[str, tuple[str, float, float]] = {
    "earnings_yield": ("w_earnings_yield", -0.25, 0.25),
    "fcf_yield": ("w_fcf_yield", -0.25, 0.25),
    "roe": ("w_roe", -0.5, 0.5),
    "gross_margin": ("w_gross_margin", -1.0, 1.0),
    "low_leverage": ("w_low_leverage", -1.0, 1.0),
}
_GROUPS = (("earnings_yield", "fcf_yield"), ("roe", "gross_margin", "low_leverage"))


class QualityValue(BaseStrategy):
    id = "quality_value"
    title = "Quality and value"
    summary = "Holds cheap, profitable companies with little debt."
    hypothesis = (
        "Cheap, profitable, low-debt firms beat the market because "
        "investors overpay for exciting stories and neglect dull good "
        "businesses. Fails in long growth-led rallies."
    )
    alpha_family = "value"
    premise = "mean_reversion"
    label_horizon_bars = 63
    data_tables = FUNDAMENTAL_TABLES
    applicable_asset_classes = ("equity",)

    def __init__(self, params: Any) -> None:
        super().__init__(params)
        self._reader = FundamentalsReader(
            missing_filing_lag_days=int(self.params["missing_filing_lag_days"]),
            max_statement_age_days=int(self.params["max_statement_age_days"]),
        )

    @classmethod
    def parameter_spec(cls):
        def weight(name: str, default: float, what: str) -> ParameterSpec:
            return ParameterSpec(
                name=name,
                kind="float",
                default=default,
                bounds=(0.0, 5.0),
                description=f"Weight of {what} in the composite score.",
            )

        return [
            weight("w_earnings_yield", 1.0, "earnings yield (TTM net income / market cap)"),
            weight("w_fcf_yield", 1.0, "free-cash-flow yield (TTM FCF / market cap)"),
            weight("w_roe", 1.0, "return on equity (TTM net income / equity)"),
            weight("w_gross_margin", 0.5, "gross margin (TTM gross profit / revenue)"),
            weight("w_low_leverage", 0.5, "low leverage (1 - liabilities / assets)"),
            ParameterSpec(
                name="top_k",
                kind="int",
                default=10,
                bounds=(1, 100),
                description="Number of top-scored names held, equally weighted.",
            ),
            ParameterSpec(
                name="min_score",
                kind="float",
                default=0.0,
                bounds=(-1.0, 1.0),
                description="Composite score (in [-1, 1]) a name must exceed to be a pick.",
            ),
            ParameterSpec(
                name="return_scale",
                kind="float",
                default=0.1,
                bounds=(0.0, 1.0),
                tunable=False,
                description="Expected return reported for a score of 1.",
            ),
            ParameterSpec(
                name="missing_filing_lag_days",
                kind="int",
                default=90,
                bounds=(0, 365),
                tunable=False,
                description="Days after period end a statement with no filing date "
                "is treated as public. Also the publication lag on share counts.",
            ),
            ParameterSpec(
                name="max_statement_age_days",
                kind="int",
                default=550,
                bounds=(90, 1500),
                tunable=False,
                description="Ignore fundamentals whose period ended longer ago than this.",
            ),
            ParameterSpec(
                name="allocation",
                kind="float",
                default=1.0,
                bounds=(0.0, 1.0),
                tunable=False,
                description="Fraction of portfolio equity spread across the top-K slots.",
            ),
        ]

    # ---- Strategy Protocol -------------------------------------------------

    def extract_features(self, ticker: str, as_of: Any, lake: Any) -> Features:
        if lake is None:
            return Features(values={})
        metrics = self._metrics(ticker, as_of, lake)
        score = self._score(metrics)
        values = {k: v for k, v in metrics.items() if v is not None}
        if score is not None:
            values["score"] = score
        return Features(values=values)

    def estimate_return(self, ticker: str, as_of: Any, lake: Any) -> float | None:
        if lake is None:
            return None
        metrics = self._metrics(ticker, as_of, lake)
        if metrics.get("market_cap") is None:
            return None
        score = self._score(metrics)
        if score is None or score <= float(self.params["min_score"]):
            return None
        expected = float(self.params["return_scale"]) * score
        return expected if expected > 0 else None

    def decide(
        self,
        my_picks: Sequence[tuple[float, str]],
        portfolio: Portfolio,
        prices: Mapping[str, float],
        as_of: Any,
    ) -> list[Order]:
        top_k = int(self.params["top_k"])
        ranked = sorted(my_picks, key=lambda p: p[0], reverse=True)
        targets = [t for _, t in ranked if (prices.get(t) or 0.0) > 0][:top_k]
        target_set = set(targets)

        orders: list[Order] = []
        budget = max(portfolio.cash, 0.0)
        equity = portfolio.cash + sum(
            qty * prices.get(t, 0.0) for t, qty in portfolio.positions.items()
        )

        # Sells first: the engine fills in list order, so their proceeds fund the buys.
        for ticker, qty in portfolio.positions.items():
            if qty > 0 and ticker not in target_set:
                orders.append(self._order("sell", ticker, qty, as_of))
                budget += qty * prices.get(ticker, 0.0)

        slot = float(self.params["allocation"]) * max(equity, 0.0) / top_k
        for ticker in targets:
            if portfolio.positions.get(ticker, 0.0) > 0:
                continue
            notional = min(slot, budget)
            if notional <= 0:
                break
            orders.append(self._order("buy", ticker, notional / prices[ticker], as_of))
            budget -= notional
        return orders

    # ---- internals ---------------------------------------------------------

    def _order(self, side: str, ticker: str, qty: float, as_of: Any) -> Order:
        return Order(
            client_id=f"{self.id}:{side}:{ticker}:{iso(as_of)}",
            ticker=ticker,
            side=side,  # type: ignore[arg-type]
            quantity=qty,
            order_type="market",
            strategy_id=self.id,
        )

    def _score(self, metrics: Mapping[str, float | None]) -> float | None:
        """Weighted mean of the scaled metrics, or ``None`` unless every
        group (value, quality) that carries weight has at least one metric:
        a clean balance sheet alone is not a value + quality signal."""
        total = weights = 0.0
        for group in _GROUPS:
            group_weight = seen = 0.0
            for name in group:
                param, lo, hi = _METRICS[name]
                w = float(self.params[param])
                group_weight += max(w, 0.0)
                value = metrics.get(name)
                if value is None or w <= 0:
                    continue
                scaled = 2.0 * (min(max(value, lo), hi) - lo) / (hi - lo) - 1.0
                total += w * scaled
                weights += w
                seen += w
            if group_weight > 0 and seen == 0:
                return None
        return total / weights if weights > 0 else None

    def _metrics(self, ticker: str, as_of: Any, lake: Any) -> dict[str, float | None]:
        return self._reader.metrics(ticker, as_of, lake)
