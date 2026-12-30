"""Every measure of an exported script gives the number Stonks decides on
(REQ-FLOW-SHARE-5). The script itself runs here (:mod:`tests.unit.pine.runner`),
next to :func:`measure_series`, which is what a backtest reads on that candle.
"""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd
import pytest

from stonks.strategies.rules.interpreter import window_size
from stonks.strategies.rules.pine.measures import FORMS
from stonks.strategies.rules.series import NameBars, measure_series
from stonks.strategies.rules.spec import (
    FUNDAMENTAL_KINDS,
    INDICATOR_KINDS,
    validate_spec,
)
from tests.unit.pine.kit import cmp, num, of, rules, script_of, walk
from tests.unit.pine.runner import PineRun

#: Measures the export refuses for good: a formula can read anything of the
#: factor library, and a score compares every name of the day.
NO_FORM = {"forecast", "formula", "score"}

MEASURES: list[dict[str, Any]] = [
    {"kind": "close"},
    {"kind": "volume"},
    {"kind": "sma", "period": 1},
    {"kind": "sma", "period": 20, "source": "high"},
    {"kind": "sma", "period": 7, "source": "volume"},
    {"kind": "ema", "period": 1},
    {"kind": "ema", "period": 12},
    {"kind": "ema", "period": 30, "source": "low"},
    {"kind": "rsi", "period": 2},
    {"kind": "rsi", "period": 14},
    {"kind": "roc", "period": 1},
    {"kind": "trailing_return", "period": 21},
    {"kind": "zscore", "period": 2},
    {"kind": "zscore", "period": 20},
    {"kind": "zscore", "period": 9, "source": "volume"},
    {"kind": "atr", "period": 1},
    {"kind": "atr", "period": 14},
    {"kind": "donchian_high", "period": 20},
    {"kind": "donchian_low", "period": 5},
    {"kind": "efficiency_ratio", "period": 10},
    {"kind": "kama", "period": 10, "fast": 2, "slow": 30},
    {"kind": "kama", "period": 5, "fast": 1, "slow": 6},
]


def _name(measure: dict[str, Any]) -> str:
    return "_".join(str(v) for v in measure.values())


@pytest.mark.parametrize("still", [False, True], ids=["walk", "still"])
@pytest.mark.parametrize("measure", MEASURES, ids=_name)
def test_a_measure_is_the_number_stonks_decides_on(measure: dict[str, Any], still: bool) -> None:
    bars = walk(420, seed=7, still=still)
    # crossing a line makes the script read the candle before as well, and
    # the second measure makes the window longer than this one needs
    spec = rules(
        {"id": "x", **measure},
        {"id": "long", "kind": "sma", "period": 160},
        entry=cmp(of("x"), "crosses_above", num(0.5)),
    )
    run = PineRun(script_of(spec), bars)
    parsed = validate_spec(spec)
    ours = measure_series(
        parsed.indicators[0], NameBars.of("X", bars), window_size(parsed), start=0
    )
    warm = ~np.isnan(ours.current)
    if measure["kind"] == "zscore":
        # Over a run without any move the score is unknown. Ours is now and
        # then 0 there, from rounding in the rolling deviation.
        source = bars[measure.get("source", "close")]
        flat = source.rolling(measure["period"]).max() == source.rolling(measure["period"]).min()
        assert set(ours.current[warm & flat.to_numpy()]) <= {0.0}
        warm &= ~flat.to_numpy()
    now = np.array(run.series("now_x"), dtype=float)
    np.testing.assert_allclose(now[warm], ours.current[warm], rtol=1e-8, atol=1e-10)
    known = warm & np.r_[False, warm[:-1]] & ~np.isnan(ours.previous)
    names = run.main.now
    before = (
        np.array(run.series("was_x"), dtype=float) if "was_x" in names else np.r_[np.nan, now[:-1]]
    )
    np.testing.assert_allclose(before[known], ours.previous[known], rtol=1e-8, atol=1e-10)


@pytest.mark.parametrize("measure", MEASURES, ids=_name)
def test_a_script_decides_from_the_same_candle(measure: dict[str, Any]) -> None:
    """Too little history, or a value that is unknown, is no signal."""
    bars = walk(260, seed=3, still=True)
    spec = rules({"id": "x", **measure})
    run = PineRun(script_of(spec), bars)
    parsed = validate_spec(spec)
    ours = measure_series(
        parsed.indicators[0], NameBars.of("X", bars), window_size(parsed), start=0
    )
    assert run.series("ready") == (~np.isnan(ours.current)).tolist()


def test_every_price_measure_has_a_pine_form() -> None:
    """A new measure block fails here until it has a form (or the export
    refuses it, which it does on its own)."""
    kinds = {k for model in FORMS for k in model.model_fields["kind"].annotation.__args__}
    assert kinds == set(INDICATOR_KINDS) - set(FUNDAMENTAL_KINDS) - NO_FORM


def test_pines_own_functions_would_give_other_numbers() -> None:
    """Why the script brings its own: the averages TradingView has built in
    start at the first candle of the chart (its RMA at a simple average), and
    its ATR is smoothed."""
    bars = walk(300, seed=5)
    close = bars["close"]
    ours = measure_series(
        validate_spec(rules({"id": "x", "kind": "ema", "period": 20})).indicators[0],
        NameBars.of("X", bars),
        81,
    ).current
    built_in = close.ewm(span=20, adjust=False).mean().to_numpy()
    assert np.nanmax(np.abs(ours[100:] / built_in[100:] - 1)) > 1e-6
    ranges = pd.concat(
        [
            bars["high"] - bars["low"],
            (bars["high"] - close.shift()).abs(),
            (bars["low"] - close.shift()).abs(),
        ],
        axis=1,
    ).max(axis=1)
    wilder = ranges.ewm(alpha=1 / 14, adjust=False).mean().to_numpy()
    plain = ranges.rolling(14).mean().to_numpy()
    assert np.nanmax(np.abs(plain[100:] / wilder[100:] - 1)) > 0.02
