"""Lab preflight (BL-37): coverage, flags and membership checked before a run."""

from __future__ import annotations

from datetime import date

import pandas as pd
import pytest

from stonks.backtest.costs import CostModelSettings
from stonks.core.interval import Interval
from stonks.lab.dataset import LabDataset
from stonks.lab.preflight import PreflightError, run_preflight


class _Needs60:
    required_history_bars = 60


def _bars(lake, ticker, start, periods):
    days = pd.bdate_range(start, periods=periods)
    lake.upsert_bars(
        pd.DataFrame(
            {
                "ticker": ticker,
                "timestamp": days,
                "open": 10.0,
                "high": 10.0,
                "low": 10.0,
                "close": 10.0,
                "adj_close": 10.0,
                "volume": 100,
            }
        ),
        Interval.DAY_1,
    )


def _costs():
    return CostModelSettings.model_validate({"default": {"fee_bps": 1.0}})


def _ds(lake, universe=("A.US",), start=date(2024, 1, 1), end=date(2024, 6, 28), **kw):
    kw.setdefault("costs", _costs())
    kw.setdefault("benchmark", "none")
    return LabDataset(lake=lake, universe=list(universe), start=start, end=end, **kw)


def _codes(report):
    return {i.code for i in report.issues}


def test_clean_run_only_warns_about_the_static_universe(lake):
    _bars(lake, "A.US", "2023-06-01", 280)
    report = run_preflight(_ds(lake))
    assert _codes(report) == {"static_universe"}
    assert report.ok
    assert report.errors == []


def test_static_universe_warning_is_in_plain_words(lake):
    _bars(lake, "A.US", "2023-06-01", 280)
    (issue,) = run_preflight(_ds(lake)).issues
    assert "delisted" in issue.message and "looks better" in issue.message
    for internal in ("P14", "universe_membership", "universe id", ";"):
        assert internal not in issue.message


def test_empty_universe_is_fatal(lake):
    report = run_preflight(_ds(lake, universe=()))
    assert "empty_universe" in _codes(report)
    assert not report.ok
    with pytest.raises(PreflightError, match="universe is empty"):
        report.raise_for_errors()


def test_no_data_at_all_is_fatal(lake):
    report = run_preflight(_ds(lake, universe=("A.US", "B.US")))
    assert "no_data" in _codes(report)
    assert not report.ok


def test_missing_ticker_and_late_start_warn(lake):
    _bars(lake, "A.US", "2024-01-01", 130)
    _bars(lake, "LATE.US", "2024-04-01", 60)
    report = run_preflight(_ds(lake, universe=("A.US", "LATE.US", "NONE.US")))
    assert {"missing_data", "late_start"} <= _codes(report)
    assert report.ok
    missing = next(i for i in report.issues if i.code == "missing_data")
    assert missing.details["tickers"] == ["NONE.US"]
    late = next(i for i in report.issues if i.code == "late_start")
    assert late.details["tickers"] == ["LATE.US"]


def test_required_history_beyond_coverage(lake):
    _bars(lake, "A.US", "2024-01-01", 40)  # 40 bars, strategy needs 60
    report = run_preflight(_ds(lake, end=date(2024, 2, 23)), _Needs60)
    assert "insufficient_history" in _codes(report)


def test_short_warmup_when_history_starts_with_the_window(lake):
    _bars(lake, "A.US", "2024-01-01", 130)
    report = run_preflight(_ds(lake), _Needs60())
    assert "short_warmup" in _codes(report)
    assert "insufficient_history" not in _codes(report)


def test_zero_costs_and_missing_benchmark_warn(lake):
    _bars(lake, "A.US", "2023-06-01", 280)
    report = run_preflight(_ds(lake, costs=None, benchmark="SPY.US"))
    assert {"zero_costs", "missing_benchmark"} <= _codes(report)
    _bars(lake, "SPY.US", "2023-06-01", 280)
    report = run_preflight(_ds(lake, costs=None, benchmark="SPY.US"))
    assert "missing_benchmark" not in _codes(report)


def test_statement_flags_and_quarantined_bars_warn(lake):
    _bars(lake, "A.US", "2023-06-01", 280)
    lake.replace_statement_flags(
        pd.DataFrame(
            [
                {
                    "ticker": "A.US",
                    "period_end": date(2024, 3, 31),
                    "frequency": "Q",
                    "check_id": "balance_identity",
                    "severity": "error",
                    "detail": "x",
                    "flagged_at": pd.Timestamp("2024-05-01"),
                }
            ]
        )
    )
    lake.con.execute(
        "INSERT INTO quarantined_bars (ticker, timestamp, interval, reasons, quarantined_at) "
        "VALUES ('A.US', TIMESTAMP '2024-02-01', '1d', 'ohlc', TIMESTAMP '2024-02-02')"
    )
    report = run_preflight(_ds(lake))
    assert {"statement_flags", "quarantined_bars"} <= _codes(report)


def test_long_window_without_delisted_names_warns(lake):
    _bars(lake, "A.US", "2018-01-01", 1700)
    lake.upsert_instrument_profile(pd.DataFrame([{"id": "A.US", "asset_class": "equity"}]))
    ds = _ds(lake, start=date(2018, 1, 1), end=date(2024, 6, 28))
    assert "no_delisted" in _codes(run_preflight(ds))
    lake.upsert_instrument_profile(
        pd.DataFrame([{"id": "D.US", "is_delisted": True, "delisted_date": date(2020, 1, 1)}])
    )
    ds = _ds(lake, universe=("A.US", "D.US"), start=date(2018, 1, 1), end=date(2024, 6, 28))
    assert "no_delisted" not in _codes(run_preflight(ds))


def test_membership_members_missing_from_the_dataset_warn(lake):
    _bars(lake, "A.US", "2023-06-01", 280)
    lake.upsert_universe_membership(
        pd.DataFrame(
            [
                {"universe_id": "idx", "ticker": "A.US", "start_date": date(2020, 1, 1)},
                {
                    "universe_id": "idx",
                    "ticker": "DEAD.US",
                    "start_date": date(2020, 1, 1),
                    "end_date": date(2024, 3, 1),
                },
            ]
        )
    )
    report = run_preflight(_ds(lake), universe_id="idx")
    assert "static_universe" not in _codes(report)
    gap = next(i for i in report.issues if i.code == "membership_gap")
    assert gap.details["tickers"] == ["DEAD.US"]
    with pytest.raises(PreflightError, match="unknown universe"):
        run_preflight(_ds(lake), universe_id="nope").raise_for_errors()


def test_strict_mode_turns_warnings_into_errors(lake):
    _bars(lake, "A.US", "2023-06-01", 280)
    report = run_preflight(_ds(lake), strict=True)
    assert not report.ok
    with pytest.raises(PreflightError, match="static_universe"):
        report.raise_for_errors()


def test_no_lake_skips_the_preflight():
    ds = LabDataset(lake=None, universe=["X.US"], start=date(2024, 1, 1), end=date(2024, 6, 1))
    report = run_preflight(ds)
    assert report.skipped
    assert report.ok


def test_report_round_trips_to_a_dict(lake):
    _bars(lake, "A.US", "2023-06-01", 280)
    d = run_preflight(_ds(lake)).to_dict()
    assert d["ok"] is True
    assert d["issues"][0]["code"] == "static_universe"


# ---- REQ-LAB-DATA-15 and REQ-LAB-DATA-16 -------------------------------------------


def _instrument(lake, ticker, asset_class="equity", currency="USD"):
    lake.con.execute(
        "INSERT INTO instruments (id, asset_class, currency) VALUES (?, ?, ?)",
        [ticker, asset_class, currency],
    )


class _EquityOnly:
    applicable_asset_classes = ("equity",)


class _EquityAndBond:
    applicable_asset_classes = ("equity", "bond")


def test_a_basket_in_two_currencies_without_rates_is_refused_with_the_pair_named(lake):
    for t in ("A.US", "B.LSE"):
        _bars(lake, t, "2023-06-01", 280)
    _instrument(lake, "A.US", currency="USD")
    _instrument(lake, "B.LSE", currency="GBX")
    report = run_preflight(_ds(lake, universe=("A.US", "B.LSE")), _EquityOnly())
    (issue,) = [i for i in report.issues if i.code == "missing_fx_rates"]
    assert issue.severity == "error"
    assert "USD to GBP" in issue.message
    assert "--pairs USDGBP" in issue.message
    assert ";" not in issue.message
    assert issue.details["currency"] == "GBP"
    assert issue.details["currencies"] == {"USD": ["A.US"]}


def test_one_currency_and_unknown_currencies_pass(lake):
    for t in ("A.US", "B.US", "C.US"):
        _bars(lake, t, "2023-06-01", 280)
    _instrument(lake, "A.US", currency="USD")
    _instrument(lake, "B.US", currency="usd")
    report = run_preflight(_ds(lake, universe=("A.US", "B.US", "C.US")), _EquityOnly())
    assert "missing_fx_rates" not in _codes(report)
    assert "asset_class_not_applicable" not in _codes(report)


def test_a_strategy_that_does_not_trade_the_basket_class_is_refused_naming_it(lake):
    _bars(lake, "BTC-USD.CC", "2023-06-01", 280)
    _instrument(lake, "BTC-USD.CC", asset_class="crypto")
    report = run_preflight(_ds(lake, universe=("BTC-USD.CC",)), _EquityOnly())
    (issue,) = [i for i in report.issues if i.code == "asset_class_not_applicable"]
    assert issue.severity == "error"
    assert "crypto" in issue.message and "BTC-USD.CC" in issue.message
    assert "equity" in issue.message
    assert issue.details["asset_classes"] == {"crypto": ["BTC-USD.CC"]}


def test_a_mix_of_classes_the_strategy_declares_runs(lake):
    for t, cls in (("SPY.US", "equity"), ("TLT.US", "bond")):
        _bars(lake, t, "2023-06-01", 280)
        _instrument(lake, t, asset_class=cls)
    report = run_preflight(_ds(lake, universe=("SPY.US", "TLT.US")), _EquityAndBond())
    assert "asset_class_not_applicable" not in _codes(report)
    assert "mixed_asset_classes" not in _codes(report)


def test_a_mix_with_a_class_the_strategy_does_not_declare_is_refused_as_a_mix(lake):
    for t, cls in (("SPY.US", "equity"), ("GLD.US", "commodity")):
        _bars(lake, t, "2023-06-01", 280)
        _instrument(lake, t, asset_class=cls)
    report = run_preflight(_ds(lake, universe=("SPY.US", "GLD.US")), _EquityOnly())
    (issue,) = [i for i in report.issues if i.code == "mixed_asset_classes"]
    assert issue.severity == "error"
    assert "commodity" in issue.message and "GLD.US" in issue.message


def test_a_strategy_class_is_checked_through_its_params(lake):
    from stonks.strategies.examples.buy_and_hold import BuyAndHold

    _bars(lake, "BTC-USD.CC", "2023-06-01", 280)
    _instrument(lake, "BTC-USD.CC", asset_class="crypto")
    ds = _ds(lake, universe=("BTC-USD.CC",))
    assert "asset_class_not_applicable" in _codes(run_preflight(ds, BuyAndHold))
    opted_in = {"asset_classes": ["crypto"]}
    assert "asset_class_not_applicable" not in _codes(
        run_preflight(ds, BuyAndHold, params=opted_in)
    )


# ---- the short side of a strategy ------------------------------------------


def test_a_short_strategy_in_a_long_only_test_warns(lake):
    from stonks.backtest.shorting import ShortingSettings
    from stonks.strategies.examples.tsmom import TimeSeriesMomentum
    from stonks.strategies.trailing_stop import TrailingStopWrapper

    _bars(lake, "A.US", "2022-06-01", 540)
    short = {"short_mode": "short"}
    by_class = run_preflight(_ds(lake), TimeSeriesMomentum, params=short)
    (issue,) = [i for i in by_class.issues if i.code == "short_side_dropped"]
    assert issue.severity == "warning"
    assert "short" in issue.message and "long side" in issue.message
    assert "short_side_dropped" in _codes(run_preflight(_ds(lake), TimeSeriesMomentum(dict(short))))
    wrapped = {
        "inner_class_path": f"{TimeSeriesMomentum.__module__}:{TimeSeriesMomentum.__name__}",
        "inner_params": short,
    }
    inside = run_preflight(_ds(lake), TrailingStopWrapper, params=wrapped)
    assert "short_side_dropped" in _codes(inside)

    assert "short_side_dropped" not in _codes(run_preflight(_ds(lake), TimeSeriesMomentum))
    book = _ds(lake, shorting=ShortingSettings())
    assert "short_side_dropped" not in _codes(run_preflight(book, TimeSeriesMomentum, params=short))
