"""Bars over REST are split- and dividend-adjusted by default and say so
(REQ-API-LIST-7, P13)."""

from __future__ import annotations

import pytest

from stonks.app.market import adjust_prices
from tests.integration.app.test_api import AUTH


def _prices(**prices: float | None) -> dict[str, float | None]:
    base: dict[str, float | None] = {
        "open": 100.0,
        "high": 110.0,
        "low": 90.0,
        "close": 100.0,
        "adj_close": 50.0,
        "volume": 1000.0,
    }
    return {**base, **prices}


def test_adjusting_scales_open_high_low_close_by_the_adjusted_close():
    bar = _prices()
    adjust_prices(bar)
    assert (bar["open"], bar["high"], bar["low"], bar["close"]) == (50.0, 55.0, 45.0, 50.0)
    assert bar["adj_close"] == 50.0
    assert bar["volume"] == 1000.0  # restated elsewhere, for splits only


@pytest.mark.parametrize("missing", [{"adj_close": None}, {"close": None}, {"close": 0.0}])
def test_a_bar_without_both_closes_keeps_its_prices(missing):
    bar = _prices(**missing)
    adjust_prices(bar)
    assert bar == _prices(**missing)


def test_market_bars_are_adjusted_by_default_and_raw_on_request(client):
    window = {"ticker": "UP.US", "interval": "1d", "start": "2026-03-30", "end": "2026-04-01"}
    adjusted = client.get("/api/market/bars", params=window, headers=AUTH).json()
    assert adjusted["adjusted"] is True
    assert adjusted["exchange_time_zone"] == "America/New_York"
    for bar in adjusted["bars"]:
        assert bar["close"] == pytest.approx(bar["adj_close"])
    raw = client.get(
        "/api/market/bars", params={**window, "adjusted": "false"}, headers=AUTH
    ).json()
    assert raw["adjusted"] is False
    assert len(raw["bars"]) == len(adjusted["bars"]) == 3


def test_chart_bars_say_they_are_prices_as_traded(client):
    chart = client.get("/api/charts/UP.US", params={"interval": "1d"}, headers=AUTH)
    assert chart.status_code == 200, chart.text
    assert chart.json()["adjusted"] is False
