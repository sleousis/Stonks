"""Valuation and quality metrics from statements known on the screen date
(trailing twelve months for flows, the latest balance sheet for stocks).

P/E, P/B and P/S divide the market cap, in the quote currency, by figures
in the statements' own reporting currency. The statement side is converted
to the quote currency at the rate known on the date first (P12). Ratios of
two statement figures need no conversion."""

from __future__ import annotations

import pandas as pd

from stonks.screener.data import ScreenData
from stonks.screener.metrics.base import ScreenMetric


def _ratio(
    top: dict[str, float], bottom: dict[str, float], *, positive_bottom: bool = True
) -> dict[str, float]:
    return {
        t: top[t] / b
        for t, b in bottom.items()
        if t in top and (b > 0 if positive_bottom else b != 0)
    }


def _reported(data: ScreenData, frame: pd.DataFrame, name: str) -> dict[str, float]:
    """A statement figure in each ticker's quote currency, the currency
    the market cap is in, so a valuation ratio divides like by like."""
    currencies = data.income_currency if frame is data.income else data.balance_currency
    return data.in_quote_currency(data.column(frame, name), currencies)


class MarketCap(ScreenMetric):
    id = "market_cap"
    label = "Market cap"
    group = "fundamental"
    unit = "money"
    description = "Stored market cap near the date, else price times shares outstanding."
    direction = -1
    hypothesis = (
        "Small companies are researched less and trade less, so they have paid more over long "
        "spans. Fails for years at a time, and small names cost more to trade."
    )

    def compute(self, data: ScreenData) -> dict[str, float]:
        return data.market_cap


class PeRatio(ScreenMetric):
    id = "pe_ratio"
    label = "P/E"
    group = "fundamental"
    unit = "ratio"
    description = "Market cap over trailing net income. No value for a loss."
    direction = -1
    hypothesis = (
        "A low price for each unit of profit tends to rise back when the market expected too "
        "little. Fails when profits are about to fall."
    )

    def compute(self, data: ScreenData) -> dict[str, float]:
        return _ratio(data.market_cap, _reported(data, data.income, "net_income"))


class PbRatio(ScreenMetric):
    id = "pb_ratio"
    label = "P/B"
    group = "fundamental"
    unit = "ratio"
    description = "Market cap over shareholders' equity. No value for negative equity."
    direction = -1
    hypothesis = (
        "Companies priced low against their book value have earned more on average, for "
        "bearing distress risk. Fails when value lies outside the balance sheet."
    )

    def compute(self, data: ScreenData) -> dict[str, float]:
        return _ratio(data.market_cap, _reported(data, data.balance, "total_stockholder_equity"))


class PsRatio(ScreenMetric):
    id = "ps_ratio"
    label = "P/S"
    group = "fundamental"
    unit = "ratio"
    description = "Market cap over trailing revenue."
    direction = -1
    hypothesis = (
        "A low price for each unit of sales leaves room for margins to recover. Fails for "
        "businesses that never turn sales into profit."
    )

    def compute(self, data: ScreenData) -> dict[str, float]:
        return _ratio(data.market_cap, _reported(data, data.income, "revenue"))


class DividendYield(ScreenMetric):
    id = "dividend_yield"
    label = "Dividend yield"
    group = "fundamental"
    unit = "percent"
    description = "Dividends with an ex date in the last year over the last close."
    hypothesis = (
        "A high payout from a low price is a sign of value and of discipline with cash. Fails "
        "when the price fell because a cut is coming."
    )

    def compute(self, data: ScreenData) -> dict[str, float]:
        return _ratio(data.dividends_ttm, data.last_close)


class NetMargin(ScreenMetric):
    id = "net_margin"
    label = "Net margin"
    group = "fundamental"
    unit = "percent"
    description = "Trailing net income over trailing revenue."
    hypothesis = (
        "Companies that keep more of each sale have pricing power, and profits like that last "
        "longer than prices assume. Fails when margins are at a peak."
    )

    def compute(self, data: ScreenData) -> dict[str, float]:
        return _ratio(data.column(data.income, "net_income"), data.column(data.income, "revenue"))


class ReturnOnEquity(ScreenMetric):
    id = "roe"
    label = "Return on equity"
    group = "fundamental"
    unit = "percent"
    description = "Trailing net income over shareholders' equity."
    hypothesis = (
        "High profit on owners' money lasts longer than the market expects. Fails when debt, "
        "not the business, makes it high."
    )

    def compute(self, data: ScreenData) -> dict[str, float]:
        return _ratio(
            data.column(data.income, "net_income"),
            data.column(data.balance, "total_stockholder_equity"),
        )


class DebtToEquity(ScreenMetric):
    id = "debt_to_equity"
    label = "Debt to equity"
    group = "fundamental"
    unit = "ratio"
    description = "Total debt over shareholders' equity."
    direction = -1
    hypothesis = (
        "Companies with little debt survive bad years better than their price suggests. Fails "
        "in strong markets that reward borrowing."
    )

    def compute(self, data: ScreenData) -> dict[str, float]:
        return _ratio(
            data.column(data.balance, "total_debt"),
            data.column(data.balance, "total_stockholder_equity"),
        )


class RevenueGrowth(ScreenMetric):
    id = "revenue_growth"
    label = "Revenue growth"
    group = "fundamental"
    unit = "percent"
    description = "Trailing revenue against the twelve months before."
    hypothesis = (
        "Fast sales growth often comes before profit growth that prices do not hold yet. "
        "Fails when everybody already pays for the growth."
    )

    def compute(self, data: ScreenData) -> dict[str, float]:
        now = data.column(data.income, "revenue")
        return {
            t: v - 1.0 for t, v in _ratio(now, data.column(data.income, "revenue_prior")).items()
        }
