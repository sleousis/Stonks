"""investments_swing names the area and unit of each setting, so the lab's
trials view can group them and show fractions as percents."""

from __future__ import annotations

from stonks.strategies.examples.investments_swing import InvestmentsSwing

AREAS = [
    "Setups",
    "Market",
    "Entry",
    "Breakout",
    "Range breakout",
    "Oversold rebound",
    "Exits",
    "Ranking",
    "Sizing",
]


def _specs():
    return {s.name: s for s in InvestmentsSwing.parameter_spec()}


def test_every_setting_has_a_known_area():
    assert {s.group for s in _specs().values()} <= set(AREAS)
    assert all(s.group for s in _specs().values())


def test_units_of_the_tuned_settings():
    specs = _specs()
    assert specs["max_extension"].unit == "fraction"
    assert specs["min_correction"].unit == "fraction"
    assert specs["vol_mult"].unit == "times"
    assert specs["base_bars"].unit == "sessions"
    assert specs["max_hold_bars"].unit == "sessions"
    assert specs["min_rr"].unit is None
    assert specs["min_rs_rank"].unit is None


def test_regime_settings_read_as_market():
    specs = _specs()
    assert specs["breadth_low"].group == "Market"
    assert specs["index_ticker"].group == "Market"
