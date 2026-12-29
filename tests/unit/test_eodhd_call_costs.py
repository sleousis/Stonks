"""REQ-DATA-PERF-4: the EODHD daily budget, the plan's history window and
the cost of each request kind are settings, and the measured costs in
CLAUDE.md (1, 5, 10, 100 and 0 calls) are pinned here."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from stonks.config import EodhdSourceConfig, load_settings
from stonks.core.interval import Interval
from stonks.ingest.backfill.settings import BackfillSettings
from stonks.ingest.ensure import vendor_limits
from stonks.ingest.ensure_settings import EnsureSettings, EodhdCallCosts
from stonks.ingest.sources.eodhd import EodhdDataSource, request_cost
from stonks.ingest.sources.registry import build_eodhd
from stonks.ingest.vendor_budget import estimate_calls

_ROOT = Path(__file__).resolve().parents[2]


def test_the_measured_costs_are_the_defaults():
    costs = EodhdCallCosts()
    # 1 for EOD, splits, dividends, symbol lists and calendars
    assert costs.other == 1
    assert request_cost("/eod/AAPL.US") == 1
    assert request_cost("/div/AAPL.US") == 1
    assert request_cost("/splits/AAPL.US") == 1
    assert request_cost("/exchange-symbol-list/US") == 1
    assert request_cost("/calendar/earnings") == 1
    # 5 for intraday, news and sentiment
    assert (costs.intraday, costs.news, costs.sentiment) == (5, 5, 5)
    assert request_cost("/intraday/AAPL.US") == 5
    assert request_cost("/news") == 5
    assert request_cost("/sentiments") == 5
    # 10 for fundamentals, market cap, insiders and macro
    assert (costs.fundamentals, costs.market_cap, costs.insiders, costs.macro) == (10, 10, 10, 10)
    assert request_cost("/fundamentals/AAPL.US") == 10
    assert request_cost("/historical-market-cap/AAPL.US") == 10
    assert request_cost("/insider-transactions") == 10
    assert request_cost("/macro-indicator/USA") == 10
    # 100 for a bulk day, 0 for the account's own usage
    assert costs.bulk_day == 100
    assert request_cost("/eod-bulk-last-day/US") == 100
    assert costs.user == 0
    assert request_cost("/user") == 0


def test_the_shipped_config_keeps_the_measured_costs():
    settings = load_settings(_ROOT / "config" / "default.toml")
    assert settings.sources.eodhd.call_costs == EodhdCallCosts()
    assert settings.ensure.history_days["eodhd"] == {"free": 365, "all_in_one": 0}


def test_costs_are_settings_the_source_and_the_ensure_estimate_use():
    costs = EodhdCallCosts(other=2, intraday=7, fundamentals=12, bulk_day=50)
    assert request_cost("/eod/AAPL.US", costs) == 2
    assert request_cost("/fundamentals/AAPL.US", costs) == 12
    assert request_cost("/eod-bulk-last-day/US", costs) == 50

    cfg = load_settings(_ROOT / "config" / "default.toml").sources
    cfg.eodhd = EodhdSourceConfig(api_key="k", call_costs=costs)  # type: ignore[arg-type]
    source = build_eodhd(cfg)
    assert isinstance(source, EodhdDataSource)
    assert source._costs == costs

    week = (date(2026, 12, 14), date(2026, 12, 18))
    gaps = {"AAPL.US": [week, week], "MSFT.US": [week]}
    assert estimate_calls(gaps, Interval.DAY_1) == 3
    assert estimate_calls(gaps, Interval.parse("1h")) == 15
    assert estimate_calls(gaps, Interval.DAY_1, costs) == 6
    assert estimate_calls(gaps, Interval.parse("1h"), costs) == 21


def test_the_daily_budget_is_a_setting():
    assert BackfillSettings().daily_budget == 95_000
    assert BackfillSettings(daily_budget=1_000).daily_budget == 1_000


def test_the_plan_history_window_is_a_setting():
    defaults = EnsureSettings().history_days
    assert vendor_limits("eodhd", "free", defaults).max_history_days == 365
    assert vendor_limits("eodhd", "all_in_one", defaults).max_history_days is None
    # an install on a plan with a longer window says so in its config
    assert vendor_limits("eodhd", "free", {"eodhd": {"free": 730}}).max_history_days == 730
    assert (
        vendor_limits("eodhd", "all_in_one", {"eodhd": {"all_in_one": 0}}).max_history_days is None
    )
    # no setting for the plan: the known limits
    assert vendor_limits("eodhd", "free").max_history_days == 365
