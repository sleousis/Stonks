"""Result types of the insights package. They are pydantic models so the
API returns them as they are (one definition, no view copies)."""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field

AllocationKey = Literal["asset_class", "sector", "currency", "ticker"]
Period = Literal["1d", "1w", "1m", "3m", "ytd", "1y", "inception"]
Stance = Literal["agree", "disagree", "no_view", "not_applicable", "error"]


#: How a return is measured: time weighted (the investment decisions), or
#: money weighted (what the person's money earned, timing included).
ReturnMethod = Literal["TWR", "MWR"]


class ReturnFigure(BaseModel):
    """One return with everything needed to read it (GIPS, REQ-BOOKS-PNL-10)."""

    method: ReturnMethod = Field(
        description="TWR (time weighted, deposits and withdrawals taken out) or MWR (money "
        "weighted, their timing included)."
    )
    value: float = Field(description="The return, 0.05 = +5%.")
    start_day: date = Field(description="The first date it covers.")
    end_day: date = Field(description="The last date it covers.")
    annualized: bool = Field(
        description="True only for a rate per year (an MWR over 365 days or more)."
    )
    label: str = Field(description="The same in words: 'MWR 2025-01-02 to 2026-07-02, annualized'.")


class AllocationSlice(BaseModel):
    key: str = Field(description="The group: an asset class, sector, currency or ticker.")
    value: float = Field(
        description="Market value of the group (shorts count negative), in the `currency` of the answer."
    )
    weight: float | None = Field(
        description="value / the book's total value; null when the total is zero or less."
    )
    holdings: int = Field(description="Holdings in the group (0 for cash).")


class Exposure(BaseModel):
    long_value: float = Field(description="In the `currency` of the answer.")
    short_value: float = Field(
        description="Market value of short holdings (zero or negative), in the `currency` of the answer."
    )
    gross: float | None = Field(description="(long - short) / total value; null without value.")
    net: float | None = Field(description="(long + short) / total value; null without value.")
    beta: float | None = Field(
        description="Sum of each holding's weight times its beta to the benchmark, over the "
        "holdings with a beta. Null when none has one."
    )
    beta_coverage: float = Field(
        description="Share of the gross holdings (by value) that have a beta."
    )
    benchmark: str | None


class PeriodPnl(BaseModel):
    period: Period
    start_day: date | None = Field(description="Day of the start value; null without history.")
    end_day: date
    start_value: float | None = Field(description="In the `history_currency` of the answer.")
    end_value: float = Field(description="In the `history_currency` of the answer.")
    change: float | None = Field(description="Value change, deposits and withdrawals included.")
    change_pct: float | None = Field(description="change / start_value (0.05 = +5%).")
    gain: float | None = Field(
        default=None,
        description="What the portfolio made: change less net_flows and unconfirmed_flows, so "
        "a deposit is never a gain. The figure to show first. Null without a start value, or "
        "when a deposit or withdrawal has no exchange rate. In the `history_currency` of the "
        "answer.",
    )
    net_flows: float = Field(
        default=0.0, description="Deposits less withdrawals inside the period (roadmap 20.5)."
    )
    unconfirmed_flows: float = Field(
        default=0.0,
        description="Cash that went up at the broker inside the period and is not confirmed as a "
        "deposit (REQ-LEAD-CASH-5). In change, never in net_flows or twr.",
    )
    not_final: bool = Field(
        default=False,
        description="The return can still change: the period holds unconfirmed_flows.",
    )
    twr: float | None = Field(
        default=None,
        description="Time-weighted return over the period: deposits and withdrawals taken out, "
        "so a deposit is never profit. Null without a start value.",
    )
    twr_label: str | None = Field(
        default=None,
        description="What twr is and the dates it covers: 'TWR 2026-03-30 to 2026-03-31' "
        "(REQ-BOOKS-PNL-10).",
    )
    benchmark_return: float | None = Field(
        default=None,
        description="The benchmark's return over the same dates, dividends in (adjusted closes), "
        "in its own currency. Null without a close near both dates (REQ-BOOKS-PNL-11).",
    )
    benchmark_start_day: date | None = Field(
        default=None, description="The benchmark's close day behind the start."
    )
    benchmark_end_day: date | None = Field(
        default=None, description="The benchmark's close day behind the end."
    )


class UnconfirmedInflow(BaseModel):
    """Cash that went up at the broker with no listed reason. Only the
    broker's own sync or a statement file from the broker makes it a deposit
    (REQ-LEAD-CASH-5)."""

    day: date = Field(description="The day of the sync that saw it.")
    amount: float
    currency: str = Field(description="The portfolio's base currency.")


class MonthlyReturn(BaseModel):
    month: str = Field(description="YYYY-MM")
    #: The month's return; null when it cannot be measured.
    value: float | None
    method: Literal["TWR"] = Field(default="TWR", description="Every month is time weighted.")
    not_final: bool = Field(
        default=False, description="The month holds cash not confirmed as a deposit."
    )
    start_day: date | None = Field(
        default=None, description="The first date the return covers; null without a return."
    )
    end_day: date | None = Field(default=None, description="The last date it covers.")


class RiskStats(BaseModel):
    observations: int = Field(description="Daily returns the numbers use.")
    volatility: float | None = Field(description="Annualized (252 days) standard deviation.")
    max_drawdown: float = Field(description="Worst fall from a peak, <= 0.")
    current_drawdown: float = Field(description="Latest value against its peak, <= 0.")
    var_95: float = Field(description="One-day historical value at risk, a return (loss < 0).")
    expected_shortfall_95: float = Field(description="Mean return at or below var_95.")


class Concentration(BaseModel):
    holdings: int = Field(description="Priced holdings.")
    largest: str | None
    top_weight: float | None = Field(description="Largest holding's share of gross holdings.")
    top5_weight: float | None
    hhi: float | None = Field(description="Herfindahl index of the holding weights (0 to 1).")
    effective_holdings: float | None = Field(description="1 / hhi.")


class Opinion(BaseModel):
    strategy_id: str
    stance: Stance
    expected_return: float | None
    reason: str


class HoldingAgreement(BaseModel):
    symbol: str
    ticker: str | None
    side: Literal["long", "short"]
    agree: int
    disagree: int
    opinions: list[Opinion]


class LookThroughSlice(BaseModel):
    """One sector or country with funds split into what they hold (23.14)."""

    key: str = Field(description="A sector, an ISO country code, cash, not listed or unknown.")
    value: float = Field(
        description="Market value in the group, funds split by weight, in the `currency` of the answer."
    )
    weight: float | None = Field(description="value / the book's total value.")
    direct_value: float = Field(
        description="Part held directly, not through a fund, in the same currency."
    )
    fund_value: float = Field(description="Part held through funds, in the same currency.")


class LookThroughName(BaseModel):
    """One company with its direct and fund holdings added up (23.14)."""

    key: str = Field(description="The ticker, or the fund's own code for the holding.")
    name: str | None
    value: float = Field(
        description="Direct value plus each fund's value times its weight, in the `currency` of "
        "the answer."
    )
    weight: float | None = Field(description="value / the book's total value.")
    direct_value: float = Field(description="In the same currency.")
    fund_value: float = Field(description="In the same currency.")
    funds: list[str] = Field(description="Held funds that own this name.")


class FundCoverage(BaseModel):
    fund: str
    as_of: date = Field(description="The day the fund's holdings list describes.")
    source: str
    value: float = Field(description="The fund's market value, in the `currency` of the answer.")
    holdings: int = Field(description="Holdings listed for the fund.")
    covered: float = Field(description="Share of the fund the listed holdings explain (0 to 1).")
    age_days: int = Field(default=0, description="Days from the list's date to the day read.")
    stale: bool = Field(
        default=False,
        description="True for a list older than 120 days: the fund may hold other names now "
        "(REQ-BOOKS-LT-7).",
    )


class LookThrough(BaseModel):
    sector: list[LookThroughSlice]
    country: list[LookThroughSlice]
    names: list[LookThroughName] = Field(description="Largest single names, funds split.")
    funds: list[FundCoverage] = Field(description="Held funds with a holdings list.")
    fund_value: float = Field(
        description="Value of every held fund with a holdings list, in the `currency` of the "
        "answer."
    )
    listed_fund_value: float = Field(
        description="Part of fund_value the listed holdings explain. The rest shows as "
        "'not listed'. In the same currency."
    )
