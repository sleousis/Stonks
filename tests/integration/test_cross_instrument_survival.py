"""Cross-instrument consistency test (BL-19)."""

from __future__ import annotations

import pytest

from stonks.lab.survival.cross_instrument import CrossInstrumentOptions, CrossInstrumentTest
from stonks.lab.survival.registry import build_survival_test, survival_test_names
from stonks.strategies.examples.buy_and_hold import BuyAndHold
from tests.fixtures.robustness_lab import LongAll, PeakTrader, dataset_for, trend_lake

_UP = (0.002, 0.003)
_DOWN = (-0.002, 0.003)


def _run(trends, universe, strategy=None, lake_path=":memory:", prepare=None, **kw):
    lake = trend_lake(
        lake_path,
        trends,
        asset_classes=kw.pop("asset_classes", None),
        volumes=kw.pop("volumes", None),
    )
    try:
        if prepare is not None:
            prepare(lake)
        test = CrossInstrumentTest(**{"max_workers": 1, **kw})
        return test.run(strategy or LongAll({}), dataset_for(lake, universe))
    finally:
        lake.close()


def test_registered_under_its_id_with_spec_defaults():
    assert "cross_instrument" in survival_test_names()
    assert isinstance(build_survival_test("cross_instrument", {}), CrossInstrumentTest)
    o = CrossInstrumentOptions()
    assert (o.min_positive_share, o.max_pnl_share, o.min_tickers) == (0.6, 0.5, 3)
    with pytest.raises(ValueError):
        CrossInstrumentOptions(min_positive_share=0.9)


def test_consistent_edge_passes():
    trends = dict.fromkeys(("A.US", "B.US", "C.US", "D.US"), _UP)
    report = _run(trends, list(trends))
    assert report.passed, report.notes
    assert report.metrics["n_tickers"] == 4
    assert report.metrics["positive_share"] == 1.0
    assert report.metrics["max_pnl_share"] < 0.5


def test_single_ticker_dominated_fails():
    trends = {"DOM.US": (0.006, 0.004), **dict.fromkeys(("B.US", "C.US", "D.US"), (0.0002, 0.001))}
    report = _run(trends, list(trends))
    assert not report.passed
    assert report.metrics["max_pnl_share"] > 0.5
    assert "DOM.US" in report.notes


def test_mostly_losing_tickers_fail():
    trends = {"A.US": _UP, "B.US": _DOWN, "C.US": _DOWN, "D.US": _DOWN}
    report = _run(trends, list(trends))
    assert not report.passed
    assert report.metrics["positive_share"] == 0.25
    assert "positive expectancy" in report.notes


def test_small_universe_fails_for_insufficient_data():
    # RS-24: a one- or two-ticker run has nothing to be consistent across;
    # that is no evidence, so it must not pass the P4 check
    report = _run({"A.US": _UP, "B.US": _DOWN}, ["A.US", "B.US"])
    assert not report.passed
    assert "insufficient data" in report.notes
    assert report.metrics["n_tickers"] == 2


def test_one_ticker_run_does_not_pass():
    report = _run({"A.US": _UP}, ["A.US"])
    assert not report.passed


def test_promotion_preset_picks_held_out_tickers():
    from stonks.lab.survival.registry import PRESET_OPTIONS

    opts = PRESET_OPTIONS["promotion"]["cross_instrument"]
    assert opts["held_out_auto"] >= CrossInstrumentOptions().min_tickers


def test_no_trades_anywhere_is_insufficient_data():
    trends = dict.fromkeys(("A.US", "B.US", "C.US"), _UP)
    report = _run(trends, list(trends), strategy=PeakTrader({"a": 3}))
    assert not report.passed
    assert "insufficient data" in report.notes


def test_single_ticker_strategies_get_each_ticker():
    trends = dict.fromkeys(("A.US", "B.US", "C.US"), _UP)
    report = _run(trends, list(trends), strategy=BuyAndHold({"ticker": "A.US"}))
    assert report.passed, report.notes
    assert report.metrics["positive_share"] == 1.0


def test_held_out_tickers_of_the_same_asset_class_join_the_check():
    trends = {"A.US": _UP, "B.US": _UP, "H1.US": _DOWN, "H2.US": _DOWN, "BTC.CC": _UP}
    report = _run(
        trends,
        ["A.US", "B.US"],
        held_out=["H1.US", "H2.US", "BTC.CC"],
        asset_classes={"BTC.CC": "crypto"},
    )
    assert report.metrics["n_tickers"] == 4
    assert report.metrics["n_held_out"] == 2
    assert "BTC.CC" in report.notes  # dropped: another asset class
    assert not report.passed  # the held-out tickers lose


# ---- held-out names picked from the lake ------------------------------------------------


def _held_out(report) -> list[str]:
    note = next(n for n in report.notes.split("; ") if n.startswith("held out"))
    return note.split(": ", 1)[1].split(", ")


def _drop(ticker: str, where: str):
    return lambda lake: lake.con.execute(f"DELETE FROM bars WHERE ticker = '{ticker}' AND {where}")


def test_auto_held_out_picks_the_names_that_trade_like_the_universe():
    trends = dict.fromkeys(("M.US", "N.US", "AA.US", "AB.US", "ZY.US", "ZZ.US", "BTC.CC"), _UP)
    report = _run(
        trends,
        ["M.US", "N.US"],
        held_out_auto=2,
        asset_classes={"BTC.CC": "crypto"},
        volumes={"AA.US": 300, "AB.US": 900_000_000},  # far thinner, far larger
    )
    assert report.metrics["n_held_out"] == 2
    assert sorted(_held_out(report)) == ["ZY.US", "ZZ.US"]


def test_auto_held_out_stays_on_the_exchanges_of_the_universe():
    trends = dict.fromkeys(("M.US", "N.US", "AA.LSE", "Z.US"), _UP)
    report = _run(trends, ["M.US", "N.US"], held_out_auto=2)
    assert _held_out(report) == ["Z.US"]
    assert "1 of 2" in report.notes  # the shortfall is said, not hidden


def test_auto_held_out_needs_the_warm_up_before_the_validation_window():
    trends = dict.fromkeys(("M.US", "N.US", "A.US", "Z.US"), _UP)
    strategy = LongAll({})
    strategy.required_history_bars = 60
    # A.US listed a month before the validation window opens (13 September 2024)
    recent = _drop("A.US", "timestamp < TIMESTAMP '2024-08-15'")
    report = _run(trends, ["M.US", "N.US"], strategy, prepare=recent, held_out_auto=1)
    assert _held_out(report) == ["Z.US"]


def test_auto_held_out_does_not_look_past_the_start_of_the_window():
    """A name that is delisted inside the validation window stays a candidate
    (leaving it out would keep survivors only), and what trades inside the
    window does not steer the pick."""
    trends = dict.fromkeys(("M.US", "N.US", "A.US", "Z.US"), _UP)
    universe, volumes = ["M.US", "N.US"], {"A.US": 5_000_000}
    before = _run(trends, universe, held_out_auto=1, volumes=volumes)
    assert _held_out(before) == ["Z.US"]

    def later(lake):
        _drop("Z.US", "timestamp > TIMESTAMP '2024-11-15'")(lake)
        lake.con.execute(
            "UPDATE bars SET volume = 1000000 WHERE ticker = 'A.US' "
            "AND timestamp > TIMESTAMP '2024-11-15'"
        )

    after = _run(trends, universe, held_out_auto=1, volumes=volumes, prepare=later)
    assert _held_out(after) == ["Z.US"]


def test_result_does_not_depend_on_worker_count(tmp_path):
    trends = {"A.US": _UP, "B.US": _UP, "C.US": _DOWN}
    serial = _run(trends, list(trends), lake_path=tmp_path / "a.duckdb", max_workers=1)
    pooled = _run(trends, list(trends), lake_path=tmp_path / "b.duckdb", max_workers=2)
    assert serial == pooled
