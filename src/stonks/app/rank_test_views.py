"""The typed view of a rank test (REQ-LEAD-RANK-7), for the API."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from stonks.lab.rank_test import RankTestResult

__all__ = ["BucketView", "CapacityView", "PeriodStatsView", "RankTestView"]


class PeriodStatsView(BaseModel):
    #: ``whole``, ``first_half`` or ``second_half`` of the window.
    period: Literal["whole", "first_half", "second_half"]
    start: str
    end: str
    #: Compound yearly return after costs.
    yearly_return: float | None = None
    #: Less the equal-weight universe's yearly return.
    excess_universe: float | None = None
    #: Less the benchmark's yearly return.
    excess_benchmark: float | None = None
    #: Mean number of names held.
    names: float | None = None
    #: Money traded one way per year, as a share of the book.
    turnover: float | None = None
    #: Costs per year, as a share of the book.
    costs: float | None = None


class BucketView(BaseModel):
    #: 1 holds the lowest values, the last bucket the highest.
    bucket: int
    periods: list[PeriodStatsView]


class CapacityView(BaseModel):
    """The money at which the top bucket's yearly costs double."""

    tested_cash: float
    tested_cost: float | None = None
    #: ``None``: they never double up to the largest amount tried.
    doubling_cash: float | None = None
    #: What the amounts are counted in: the one currency the names trade in,
    #: null when they trade in several or it is not known.
    currency: str | None = None
    note: str = ""


class RankTestView(BaseModel):
    """:class:`stonks.lab.rank_test.RankTestResult`; NaN is null."""

    #: ``ok`` or ``n/a`` (see ``note``).
    status: Literal["ok", "n/a"]
    n_buckets: int
    n_decisions: int
    note: str = ""
    window: tuple[str, str] = ("", "")
    #: The bucket the factor's direction calls best.
    top_bucket: int = 0
    benchmark: str | None = None
    buckets: list[BucketView] = Field(default_factory=list)
    #: The equal-weight universe with the same costs.
    universe: list[PeriodStatsView] = Field(default_factory=list)
    #: The benchmark's yearly return per period.
    benchmark_return: dict[str, float | None] = Field(default_factory=dict)
    #: Top bucket less bottom bucket per period.
    spread: dict[str, float | None] = Field(default_factory=dict)
    capacity: CapacityView | None = None
    #: Rank tests of this factor so far, or of this ranking system and its
    #: copies, this one included.
    trials: int | None = None
    #: The lockbox's first day when the window was cut to end before it.
    lockbox_start: str | None = None
    universe_id: str | None = None

    @classmethod
    def of(cls, result: RankTestResult) -> RankTestView:
        return cls.model_validate(result.to_dict())
