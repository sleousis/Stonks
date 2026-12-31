"""RS-02 and RS-01: every wrapper reports its inner strategy's label horizon,
required history and data tickers, so the embargo, the preflight and the lab
snapshots see what the wrapped strategy needs."""

from __future__ import annotations

import pytest

from stonks.lab.catalog import is_wrapper, strategy_catalog
from stonks.lab.dataset import LabDataset
from stonks.strategies._wrapping import resolve_inner_strategy_class as resolve
from stonks.strategies.base import strategy_data_tickers, strategy_metadata
from stonks.strategies.examples.quant_momentum import QuantMomentum
from stonks.strategies.feature_regime import FeatureRegimeFilter
from stonks.strategies.last_trade_filter import LastTradeFilter
from stonks.strategies.latent_regime import LatentRegimeFilter
from stonks.strategies.macro_regime import MacroRegimeFilter
from stonks.strategies.regime import RegimeFilter
from stonks.strategies.trailing_stop import TrailingStopWrapper

QM = "stonks.strategies.examples.quant_momentum:QuantMomentum"
IMD = "stonks.strategies.examples.intramarket_difference:IntramarketDifferenceStrategy"
DONCHIAN = "stonks.strategies.examples.donchian_breakout:DonchianBreakout"
WRAPPERS = [
    LatentRegimeFilter,
    RegimeFilter,
    TrailingStopWrapper,
    LastTradeFilter,
    FeatureRegimeFilter,
    MacroRegimeFilter,
]


@pytest.mark.parametrize("cls", WRAPPERS, ids=lambda c: c.__name__)
def test_wrapper_forwards_label_horizon_and_required_history(cls):
    inner = QuantMomentum({})
    wrapped = cls({"inner_class_path": QM, "inner_params": {}})
    assert wrapped.label_horizon_bars == inner.label_horizon_bars > 0
    assert wrapped.required_history_bars >= inner.required_history_bars > 0
    meta = strategy_metadata(wrapped)
    assert meta.label_horizon_bars == inner.label_horizon_bars


@pytest.mark.parametrize("cls", WRAPPERS, ids=lambda c: c.__name__)
def test_wrapper_embargo_follows_the_inner_label_horizon(cls, tmp_path):
    wrapped = cls({"inner_class_path": QM, "inner_params": {}})
    ds = LabDataset(lake=None, universe=["A.US"])  # type: ignore[arg-type]
    assert ds.for_strategy(wrapped).embargo_bars == QuantMomentum({}).label_horizon_bars


@pytest.mark.parametrize("cls", WRAPPERS, ids=lambda c: c.__name__)
def test_wrapper_forwards_inner_data_tickers(cls):
    wrapped = cls({"inner_class_path": IMD, "inner_params": {"reference_ticker": "REF.CC"}})
    assert "REF.CC" in strategy_data_tickers(wrapped)


@pytest.mark.parametrize("cls", WRAPPERS, ids=lambda c: c.__name__)
def test_wrapper_metadata_survives_save_and_load(cls, tmp_path):
    wrapped = cls({"inner_class_path": QM, "inner_params": {}})
    wrapped.save(tmp_path)
    loaded = cls.load(tmp_path)
    assert loaded.label_horizon_bars == wrapped.label_horizon_bars
    assert loaded.required_history_bars == wrapped.required_history_bars


def test_macro_regime_filter_reuses_the_shared_wrapper():
    from stonks.strategies._wrapping import InnerStrategyWrapper

    assert issubclass(MacroRegimeFilter, InnerStrategyWrapper)


#: Every wrapper of the catalog, with params and the bars its own logic reads
#: before it can judge a day.
OWN_HISTORY = [
    (RegimeFilter, {}, 200),
    (RegimeFilter, {"trend_sma": 120}, 120),
    (RegimeFilter, {"trend_hysteresis": 0.02}, 200 + 252),
    (RegimeFilter, {"conditions": [{"kind": "realized_vol", "window": 40}]}, 252 + 40),
    (RegimeFilter, {"conditions": [{"kind": "realized_vol", "lookback_years": 0.5}]}, 126 + 21),
    (RegimeFilter, {"conditions": [{"kind": "higher_timeframe", "ema": 30}]}, 150),
    (RegimeFilter, {"conditions": [{"kind": "rose_more", "days": 90}]}, 90),
    (RegimeFilter, {"conditions": [{"kind": "price_trend", "sma": 40, "interval": "1w"}]}, 200),
    (
        RegimeFilter,
        {"conditions": [{"kind": "yield_curve"}, {"kind": "price_trend", "sma": 70}]},
        70,
    ),
    (LatentRegimeFilter, {}, 1261),
    (LatentRegimeFilter, {"fit_bars": 100, "filter_bars": 300}, 301),
    (LatentRegimeFilter, {"interval": "1w", "fit_bars": 100, "filter_bars": 52}, 505),
    (FeatureRegimeFilter, {}, 100),
    (FeatureRegimeFilter, {"feature": "runs_z", "window": 80}, 81),
    (TrailingStopWrapper, {"atr_period": 60}, 61),
    (LastTradeFilter, {}, 0),
    (MacroRegimeFilter, {}, 0),
]


@pytest.mark.parametrize(("cls", "params", "bars"), OWN_HISTORY)
def test_a_wrapper_declares_the_history_its_own_logic_needs(cls, params, bars, tmp_path):
    """The lab fetches this many bars before a test starts and warns when they
    are missing. A filter with too few of them lets every trade through."""
    inner = resolve(DONCHIAN)({}).required_history_bars
    wrapped = cls({"inner_class_path": DONCHIAN, "inner_params": {}, **params})
    assert wrapped.required_history_bars >= max(inner, bars)
    if bars > inner:
        assert wrapped.required_history_bars <= bars * 1.1
    wrapped.save(tmp_path)
    assert cls.load(tmp_path).required_history_bars == wrapped.required_history_bars


def test_every_wrapper_of_the_catalog_is_checked():
    assert {c for c in strategy_catalog().values() if is_wrapper(c)} == {c for c, *_ in OWN_HISTORY}


def test_a_wrapped_wrapper_keeps_the_longest_history():
    wrapped = TrailingStopWrapper(
        {
            "inner_class_path": "stonks.strategies.regime:RegimeFilter",
            "inner_params": {"inner_class_path": DONCHIAN, "inner_params": {}},
        }
    )
    assert wrapped.required_history_bars == 200
