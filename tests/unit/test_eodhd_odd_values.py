"""One odd value in a company answer costs its own row or field, never the
company. No network."""

from __future__ import annotations

from typing import Any

from stonks.ingest.sources.eodhd import EodhdDataSource, parse_fund_holdings_from_fundamentals


class _Session:
    def __init__(self, routes: dict[str, Any]) -> None:
        self.routes = routes

    def get(self, url: str, params: Any = None, timeout: Any = None) -> Any:
        body = next((v for k, v in self.routes.items() if k in url), [])

        class _Answer:
            status_code = 200
            text = ""

            def json(self) -> Any:
                return body

            def raise_for_status(self) -> None:
                return None

        return _Answer()


def _bundle(fundamentals: dict[str, Any], **routes: Any):
    source = EodhdDataSource(
        api_key="k",
        session=_Session({"/fundamentals/": fundamentals, **routes}),  # type: ignore[arg-type]
    )
    return source.fetch_metadata("AAPL.US")


def _holder(name: str, share: float) -> dict[str, Any]:
    return {"name": name, "date": "2025-09-30", "totalShares": share, "currentShares": 5}


def test_a_holder_above_100_percent_costs_its_own_row_only():
    bundle = _bundle(
        {
            "General": {"Name": "Apple Inc", "Exchange": "NASDAQ"},
            "Holders": {"Institutions": {"0": _holder("Fine", 7.5), "1": _holder("Odd", 105.2)}},
        }
    )
    assert bundle.profile is not None and bundle.profile.name == "Apple Inc"
    assert [h.name for h in bundle.institutional_holders] == ["Fine"]


def test_a_forecast_with_an_unknown_period_costs_its_own_row_only():
    """The period is part of the stored key, so the row cannot be kept."""
    trend = {
        "2026-09-30": {"date": "2026-09-30", "period": "0y", "growth": "0.1"},
        "2030-09-30": {"date": "2030-09-30", "period": "+5y", "growth": "0.1"},
    }
    bundle = _bundle({"General": {"Name": "Apple Inc"}, "Earnings": {"Trend": trend}})
    assert [f.period_relative for f in bundle.analyst_forecasts] == ["current_year"]


def test_an_odd_profile_field_is_left_empty_and_the_rest_is_kept():
    bundle = _bundle({"General": {"Name": "Apple Inc", "Exchange": "NASDAQ", "Sector": ["Tech"]}})
    assert bundle.profile is not None
    assert (bundle.profile.exchange, bundle.profile.sector) == ("NASDAQ", None)


def test_flags_the_vendor_does_not_send_are_unknown_not_no():
    silent = _bundle({"General": {"Name": "Apple Inc"}}).profile
    said = _bundle({"General": {"Name": "Apple Inc", "IsDelisted": True, "IsBank": False}}).profile
    assert silent is not None and said is not None
    assert (silent.is_delisted, silent.is_bank) == (None, None)
    assert (said.is_delisted, said.is_bank) == (True, False)


def test_an_odd_fund_holding_costs_its_own_row_only():
    held = {
        "AAPL.US": {"Name": "Apple Inc", "Assets_%": 7.0},
        "ODD.US": {"Name": ["Odd"], "Assets_%": 1.0},
    }
    rows = parse_fund_holdings_from_fundamentals("SPY.US", {"ETF_Data": {"Holdings": held}})
    assert [r.holding for r in rows] == ["AAPL.US"]
