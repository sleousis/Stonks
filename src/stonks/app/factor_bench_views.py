"""The typed view of a factor bench (REQ-UNIV-FAC-21), for the API."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from stonks.app.evidence_views import EvidenceView
from stonks.factors.bench import BenchResult

__all__ = [
    "BenchCostsView",
    "BenchCountsView",
    "BenchGroupView",
    "BenchHorizonView",
    "BenchNearView",
    "BenchRowView",
    "BenchYearView",
    "FactorBenchView",
]


class BenchHorizonView(BaseModel):
    horizon: int
    n_dates: int
    #: The mean IC turned by the factor's direction: above 0 it worked.
    score: float | None = None
    t_stat: float | None = None


class BenchYearView(BaseModel):
    year: int
    n_dates: int
    score: float | None = None


class BenchCostsView(BaseModel):
    """The best less the worst fifth of the names, as yearly returns."""

    gross_annual: float | None = None
    costs_annual: float | None = None
    net_annual: float | None = None
    net_t: float | None = None
    #: Half spread plus fees of one small trade, in bps of its notional.
    one_way_bps: float | None = None


class BenchNearView(BaseModel):
    factor_id: str
    #: From -1 (ranks the names the other way round) to 1 (the same way).
    likeness: float


class BenchGroupView(BaseModel):
    """Factors that make the same bet, under the best of them."""

    lead: str
    members: list[BenchNearView]


class BenchRowView(BaseModel):
    factor_id: str
    description: str = ""
    kind: str = ""
    family: str
    #: ``1``: higher should earn more; ``-1``: lower should.
    direction: int
    #: ``alive``, ``reversed`` (works the other way round), ``dead`` or
    #: ``n/a`` (no score), after the false discovery rate over all factors.
    label: Literal["alive", "reversed", "dead", "n/a"]
    n_dates: int
    #: The mean IC at the main horizon as measured.
    mean_ic: float | None = None
    #: The same turned by the factor's direction: above 0 it worked.
    score: float | None = None
    t_stat_hac: float | None = None
    p_value: float | None = None
    post_publication_ic: float | None = None
    delisted_gap_years: list[int] = Field(default_factory=list)
    horizons: list[BenchHorizonView] = Field(default_factory=list)
    years: list[BenchYearView] = Field(default_factory=list)
    #: ``null`` with too few periods to measure it.
    costs: BenchCostsView | None = None
    #: The factors most like it, the most alike (or opposite) first.
    nearest: list[BenchNearView] = Field(default_factory=list)
    note: str = ""


class BenchCountsView(BaseModel):
    alive: int = 0
    reversed: int = 0
    dead: int = 0
    no_score: int = 0


class FactorBenchView(BaseModel):
    """:class:`stonks.factors.bench.BenchResult`; NaN is null."""

    #: ``ok`` or ``n/a`` (see ``note``).
    status: Literal["ok", "n/a"]
    note: str = ""
    window: tuple[str, str]
    interval: str
    universe_id: str | None = None
    n_tickers: int
    #: The horizon tested and labelled, in bars.
    horizon: int
    #: Every horizon scored, the main one included.
    horizons: list[int] = Field(default_factory=list)
    every_bars: int
    #: The false discovery rate.
    q: float
    counts: BenchCountsView
    rows: list[BenchRowView] = Field(default_factory=list)
    groups: list[BenchGroupView] = Field(default_factory=list)
    #: On how many dates the factors were compared with each other.
    likeness_dates: int = 0
    #: The trial-ledger run, null when the tries were not counted.
    run_id: str | None = None
    #: Factor looks counted so far by everyone, this bench included.
    n_trials_family: int = 0
    #: The lockbox's first day when the window was cut to end before it.
    lockbox_start: str | None = None
    evidence: EvidenceView = Field(default_factory=EvidenceView)

    @classmethod
    def of(cls, result: BenchResult) -> FactorBenchView:
        raw = result.to_dict()
        counts = dict(raw["counts"])
        counts["no_score"] = counts.pop("n/a")
        return cls.model_validate(raw | {"counts": counts})
