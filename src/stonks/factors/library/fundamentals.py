"""Fundamentals scores as factors (roadmap 22.8).

The value, quality and forensic scores of
:mod:`stonks.features.fundamentals`, read point in time exactly as the
fundamentals strategies read them: :class:`QuantValue` and
:class:`QualityValue` metrics through a
:class:`~stonks.store.pit.PointInTimeLake` view at each date, so a filing
counts from the day after it and a share count only after its publication
lag (P12). Equities only.

Each date is scored on its own (statements change a few times a year and
the scores need whole annual reports), so a tear sheet passes its sampled
dates rather than every bar. One pass gives every metric of a strategy, so
the factors that read the same strategy share it
(:class:`~stonks.factors.base.ScorecardFactor`).
"""

from __future__ import annotations

import math
from collections.abc import Callable, Hashable, Mapping, Sequence
from datetime import datetime
from typing import Any

import numpy as np
import pandas as pd

from stonks.core.cancel import checkpoint
from stonks.core.interval import Interval
from stonks.core.progress import step
from stonks.core.timeutil import day_end, day_start
from stonks.factors.base import Factor, FactorKind, Provenance, ScorecardFactor, ScorecardTable
from stonks.factors.engine import PanelRequest, member_grid, read_bars
from stonks.store.pit import WHOLE_LAKE, PitSession, PointInTimeLake

__all__ = ["FundamentalFactor", "factors"]

_TABLES = ("income_statement", "balance_sheet", "cash_flow_statement", "shares_outstanding")

Scorer = Callable[[], Any]


def _quant_value() -> Any:
    from stonks.strategies.examples.quant_value import QuantValue

    return QuantValue({})


def _quality_value() -> Any:
    from stonks.strategies.examples.quality_value import QualityValue

    return QualityValue({})


class FundamentalFactor(ScorecardFactor):
    """One metric of a fundamentals strategy's ``extract_features``."""

    kind: FactorKind = "fundamental"
    tables = _TABLES
    asset_classes = ("equity",)
    whole_window = False

    def __init__(
        self,
        id: str,
        metric: str,
        *,
        description: str,
        family: str,
        direction: int,
        hypothesis: str,
        scorer: Scorer = _quant_value,
        provenance: Provenance | None = None,
    ) -> None:
        self.id = id
        self.metric = metric
        self.description = description
        self.family = family
        self.direction = direction
        self.hypothesis = hypothesis
        self._scorer = scorer
        self.provenance = provenance

    @property
    def scorecard(self) -> Hashable:
        return self._scorer

    def _score(
        self, scorer: Any, view: Any, ticker: str, as_of: datetime
    ) -> Mapping[str, float | None]:
        """Every metric of one name at one decision."""
        return scorer.extract_features(ticker, as_of, view).values

    def _metrics(self, scorer: Any, view: Any, ticker: str, as_of: datetime) -> dict[str, float]:
        """The finite metrics of one name. A cancel or a time limit of the
        running job stops here: one name takes milliseconds, a panel hours."""
        checkpoint()
        values = self._score(scorer, view, ticker, as_of)
        return {
            metric: float(value)
            for metric, value in values.items()
            if value is not None and math.isfinite(float(value))
        }

    def values_at(
        self,
        lake: Any,
        tickers: Sequence[str],
        as_of: datetime,
        interval: Interval = Interval.DAY_1,
    ) -> dict[str, float]:
        session = PitSession(lake, listed=WHOLE_LAKE)  # scores each name on its own
        view = lake if isinstance(lake, PointInTimeLake) else session.at(as_of)
        scorer = self._scorer()
        out: dict[str, float] = {}
        for ticker in tickers:
            value = self._metrics(scorer, view, ticker, as_of).get(self.metric)
            if value is not None:
                out[ticker] = value
        return out

    def scorecard_table(
        self, lake: Any, request: PanelRequest, dates: pd.DatetimeIndex | None = None
    ) -> ScorecardTable:
        if dates is None:
            bars = read_bars(
                lake,
                request.universe,
                request.interval,
                day_start(request.start),
                day_end(request.end),
            )
            dates = pd.DatetimeIndex(sorted(pd.to_datetime(bars["timestamp"]).unique()))
        columns = request.universe
        metrics: dict[str, np.ndarray] = {}
        session = PitSession(lake, listed=WHOLE_LAKE)
        scorer = self._scorer()
        members = member_grid(request.membership, columns, dates)
        with step("scorecard", "Scoring the statements", total=len(dates), unit="date") as scoring:
            for i, stamp in enumerate(dates):
                at = stamp.to_pydatetime()
                view = session.at(at)
                for j in np.flatnonzero(members[i]):
                    for metric, value in self._metrics(scorer, view, columns[j], at).items():
                        if metric not in metrics:
                            metrics[metric] = np.full((len(dates), len(columns)), np.nan)
                        metrics[metric][i, j] = value
                scoring.advance()
        return ScorecardTable(pd.DatetimeIndex(dates, name="timestamp"), columns, metrics)


def factors() -> list[Factor]:
    def f(
        id: str, metric: str, family: str, direction: int, what: str, why: str, **kw: Any
    ) -> FundamentalFactor:
        return FundamentalFactor(
            id, metric, description=what, family=family, direction=direction, hypothesis=why, **kw
        )

    return [
        f(
            "ebit_tev",
            "ebit_tev",
            "value",
            1,
            "operating earnings over total enterprise value",
            "Cheap firms relative to their operating earnings are priced for too little "
            "growth and rerate (Gray and Carlisle). Fails when cheapness reflects real decline.",
        ),
        f(
            "book_to_market",
            "bm",
            "value",
            1,
            "book equity over market cap",
            "The classic value premium (Fama and French): high book-to-market firms earn "
            "more, as pay for distress risk or as a behavioural overreaction. Fails in "
            "long growth-led markets.",
            provenance=Provenance(
                "Fama and French (1992), The cross-section of expected stock returns, "
                "Journal of Finance 47(2)",
                published=1992,
                sample_start=1963,
                sample_end=1990,
                reported="highest minus lowest book-to-market decile about 1.5% a month",
            ),
        ),
        f(
            "return_on_capital",
            "roc",
            "quality",
            1,
            "operating earnings over tangible capital",
            "Firms that earn a high return on capital keep doing so and are underpriced "
            "(Greenblatt). Fails when high returns attract competition.",
        ),
        f(
            "piotroski_f",
            "f_score",
            "quality",
            1,
            "Piotroski F-score, 0 to 9",
            "Among cheap stocks, those with improving profitability, liquidity and "
            "efficiency outperform (Piotroski 2000). Fails in junk rallies.",
            provenance=Provenance(
                "Piotroski (2000), Value investing: the use of historical financial "
                "statement information to separate winners from losers, Journal of "
                "Accounting Research 38",
                published=2000,
                sample_start=1976,
                sample_end=1996,
                reported="high minus low F-score among value firms about 23% a year",
            ),
        ),
        f(
            "financial_strength",
            "fs",
            "quality",
            1,
            "Gray and Carlisle financial strength score, 0 to 10",
            "Financially strong firms are less likely to fail and are underpriced relative "
            "to weak ones. Fails in junk rallies.",
        ),
        f(
            "altman_z",
            "altman_z",
            "quality",
            1,
            "Altman Z-score (distance from bankruptcy)",
            "Firms far from distress outperform distressed ones (the distress anomaly). "
            "Fails in rebounds from recessions, when distressed names rally.",
        ),
        f(
            "accruals",
            "sta",
            "forensic",
            -1,
            "scaled total accruals",
            "Earnings built on accruals rather than cash reverse, and investors fixate on "
            "earnings, so high-accrual firms underperform (Sloan 1996).",
            provenance=Provenance(
                "Sloan (1996), Do stock prices fully reflect information in accruals and "
                "cash flows about future earnings?, The Accounting Review 71(3)",
                published=1996,
                sample_start=1962,
                sample_end=1991,
                reported="low minus high accrual hedge about 10% a year",
            ),
        ),
        f(
            "net_operating_assets",
            "snoa",
            "forensic",
            -1,
            "scaled net operating assets",
            "Bloated balance sheets signal past earnings that outran cash flow, so high "
            "net operating assets predict lower returns (Hirshleifer and others 2004).",
            provenance=Provenance(
                "Hirshleifer, Hou, Teoh and Zhang (2004), Do investors overvalue firms "
                "with bloated balance sheets?, Journal of Accounting and Economics 38",
                published=2004,
                sample_start=1964,
                sample_end=2002,
                reported="net operating assets scaled by lagged assets predict lower returns",
            ),
        ),
        f(
            "beneish_m",
            "beneish_m",
            "forensic",
            -1,
            "Beneish M-score (earnings manipulation)",
            "Firms whose statements look manipulated underperform when the truth comes "
            "out (Beneish 1999).",
        ),
        f(
            "manipulation_probability",
            "pman",
            "forensic",
            -1,
            "probability of manipulation from the M-score",
            "The M-score as a probability: higher means more likely manipulation and lower "
            "future returns.",
        ),
        f(
            "quality_value",
            "score",
            "quality",
            1,
            "QualityValue composite of earnings and cash yield, ROE, margin and leverage",
            "Cheap, profitable, lightly levered firms outperform: value and quality premia "
            "together. Fails in speculative growth markets.",
            scorer=_quality_value,
        ),
    ]
