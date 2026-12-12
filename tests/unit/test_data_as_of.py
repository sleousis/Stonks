"""REQ-API-CORE-18: reads built from lake data say how fresh they are, with
``data_as_of`` the last bar, price or rate day they used."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime

from stonks.api.routers.tax import FxRateView
from stonks.app.charts import ChartView, ComparePoint, CompareSeriesView, CompareView
from stonks.app.forecast_fan import ForecastFanView
from stonks.app.insights import InsightsView, RiskView
from stonks.app.market import BarSeries, BarView
from stonks.app.market_breadth import BreadthView
from stonks.app.portfolio import PortfolioView, PositionView
from stonks.breadth.compute import Breadth
from stonks.fx.rates import FxRates


def _bar(day: int) -> BarView:
    return BarView(
        timestamp=datetime(2026, 3, day, tzinfo=UTC),
        open=1.0,
        high=1.0,
        low=1.0,
        close=1.0,
        adj_close=1.0,
        volume=1.0,
    )


def test_bars_and_charts_carry_their_last_bar_day():
    series = BarSeries(ticker="UP.US", interval="1d", bars=[_bar(2), _bar(3)], truncated=False)
    assert series.data_as_of == date(2026, 3, 3)
    assert json.loads(series.model_dump_json())["data_as_of"] == "2026-03-03"
    empty = BarSeries(ticker="UP.US", interval="1d", bars=[], truncated=False)
    assert empty.data_as_of is None
    chart = ChartView(
        ticker="UP.US",
        interval="1d",
        bars=[_bar(4)],
        truncated=False,
        portfolio_id=None,
        fills=[],
        signals=[],
    )
    assert chart.data_as_of == date(2026, 3, 4)


def _series(ticker: str, last: date | None) -> CompareSeriesView:
    points = [ComparePoint(time=last, value=100.0)] if last else []
    return CompareSeriesView(
        ticker=ticker,
        points=points,
        drawdown=[],
        rolling_sharpe=[],
        total_return=None,
        max_drawdown=None,
        sharpe=None,
        periods_per_year=252.0,
    )


def test_compare_takes_the_latest_series_day():
    view = CompareView(
        start=date(2026, 1, 2),
        end=date(2026, 3, 5),
        window=63,
        series=[_series("A.US", date(2026, 3, 4)), _series("B.US", date(2026, 3, 5))],
        missing=[],
    )
    assert view.data_as_of == date(2026, 3, 5)
    assert CompareView(start=None, end=None, window=63, series=[], missing=[]).data_as_of is None


def test_forecast_fan_starts_from_its_last_close():
    fan = ForecastFanView(
        ticker="UP.US",
        model="ets",
        description="",
        cutoff=None,
        last_time=date(2026, 3, 6),
        last_close=10.0,
        horizon=5,
        levels=[0.5],
        steps=[],
    )
    assert fan.data_as_of == date(2026, 3, 6)


def _position(ticker: str, day: date | None) -> PositionView:
    return PositionView(
        ticker=ticker, quantity=1, price=1.0, price_date=day, market_value=1.0, weight=0.5
    )


def test_portfolio_takes_its_latest_price_day():
    view = PortfolioView(
        mode="paper",
        live=False,
        taken_at=None,
        tick_id=None,
        cash=0.0,
        positions=[_position("A.US", date(2026, 3, 2)), _position("B.US", None)],
        positions_value=1.0,
        total_value=1.0,
        snapshot_total_value=None,
    )
    assert view.data_as_of == date(2026, 3, 2)
    assert view.model_copy(update={"positions": []}).data_as_of is None


def test_insights_and_breadth_echo_their_price_day():
    risk = RiskView.model_construct(returns_as_of=date(2026, 3, 9))
    assert InsightsView.model_construct(risk=risk).data_as_of == date(2026, 3, 9)
    breadth = Breadth.model_construct(as_of=date(2026, 3, 10))
    assert BreadthView.model_construct(breadth=breadth).data_as_of == date(2026, 3, 10)
    assert BreadthView.model_construct(breadth=None).data_as_of is None


def test_fx_rates_know_their_latest_day():
    rates = FxRates(
        [
            ("EUR", "USD", date(2026, 3, 2), 1.1),
            ("EUR", "USD", date(2026, 3, 6), 1.2),
            ("GBP", "USD", date(2026, 3, 4), 1.3),
        ]
    )
    assert rates.last_day(date(2026, 3, 5)) == date(2026, 3, 4)
    assert rates.last_day(date(2026, 3, 9)) == date(2026, 3, 6)
    assert rates.last_day(date(2026, 3, 1)) is None
    view = FxRateView(
        base_currency="EUR",
        quote_currency="USD",
        day=date(2026, 3, 5),
        rate=1.1,
        data_as_of=date(2026, 3, 2),
    )
    assert json.loads(view.model_dump_json())["data_as_of"] == "2026-03-02"
