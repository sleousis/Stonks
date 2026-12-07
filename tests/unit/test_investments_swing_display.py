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
    "Sectors",
    "Universe",
    "Fundamentals",
    "Earnings",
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


def test_playbook_settings_take_the_area_of_their_module():
    """The playbook settings the setups and context modules declare get an
    area too, so the trials view never shows an ungrouped setting."""
    specs = _specs()
    assert specs["entry_window"].group == "Entry"
    assert specs["trail_mode"].group == "Exits"
    assert specs["vcp_mode"].group == "Setups"
    assert specs["first_pullback_band"].group == "Setups"
    assert specs["vix_mode"].group == "Market"
    assert specs["sector_mode"].group == "Sectors"
    assert specs["min_dollar_volume"].group == "Universe"
    assert specs["fundamentals_mode"].group == "Fundamentals"
    assert specs["earnings_wait"].group == "Earnings"
    assert specs["max_trade_risk"].group == "Sizing"
    assert specs["rank_mode"].group == "Ranking"
    assert specs["rule_preset"].group == "Setups"


def test_playbook_fractions_read_as_percents():
    specs = _specs()
    for name in ("max_entry_pct", "retest_band", "max_trade_risk", "monthly_risk_cap"):
        assert specs[name].unit == "fraction", name
