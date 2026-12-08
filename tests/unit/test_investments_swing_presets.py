"""Rule presets and stored parameter migration of ``investments_swing``
(design 3.1 to 3.4; docs/strategies/investments-swing.md, "Presets")."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from stonks.strategies.examples._swing_presets import (
    CHANGED_DEFAULTS,
    LEGACY_KEYS,
    classic_values,
    migrate_preset,
    new_switch_classic,
    playbook_values,
    preset_values,
)
from stonks.strategies.examples.investments_swing import InvestmentsSwing

V1 = Path(__file__).parent.parent / "fixtures" / "strategies" / "investments_swing_params_v1.json"


def _v1() -> dict:
    return json.loads(V1.read_text())


def _spec() -> dict:
    return {p.name: p for p in InvestmentsSwing.parameter_spec()}


def test_legacy_keys_are_the_41_v1_names():
    assert set(_v1()) == LEGACY_KEYS
    assert len(LEGACY_KEYS) == 41


def test_every_legacy_name_is_still_a_parameter():
    assert set(_spec()) >= LEGACY_KEYS


def test_rule_preset_is_a_fixed_categorical_defaulting_to_playbook():
    spec = _spec()["rule_preset"]
    assert spec.kind == "categorical"
    assert set(spec.bounds) == {"playbook", "classic"}
    assert spec.default == "playbook"
    assert not spec.tunable


def test_every_new_parameter_has_a_classic_value():
    new = set(_spec()) - LEGACY_KEYS - {"rule_preset"}
    assert new, "the extension adds parameters"
    assert new <= set(classic_values()), sorted(new - set(classic_values()))


def test_classic_values_are_valid_for_the_spec():
    InvestmentsSwing(dict(classic_values()))  # validate_params raises on a bad value


def test_classic_over_the_spec_is_the_v1_defaults():
    s = InvestmentsSwing({"rule_preset": "classic"})
    assert {k: s.params[k] for k in LEGACY_KEYS} == _v1()


def test_playbook_changes_only_the_three_documented_legacy_defaults():
    s = InvestmentsSwing({})
    changed = {k for k in LEGACY_KEYS if s.params[k] != _v1()[k]}
    assert changed == set(CHANGED_DEFAULTS) == set(playbook_values())
    assert {k: s.params[k] for k in changed} == playbook_values()


def test_the_spec_defaults_are_the_playbook_values():
    """The spec default of every legacy name is its v1 value, except the
    three the playbook changed, whose spec default is the playbook value:
    a form or a tuner shows and fills what the strategy really runs."""
    spec = _spec()
    for k in LEGACY_KEYS - {"setups"}:
        want = playbook_values()[k] if k in CHANGED_DEFAULTS else _v1()[k]
        assert spec[k].default == want, k
    # empty setups means the preset's setups
    assert spec["setups"].default == ""
    assert InvestmentsSwing({"setups": ""}).params["setups"] == playbook_values()["setups"]
    classic = InvestmentsSwing({"setups": "", "rule_preset": "classic"})
    assert classic.params["setups"] == CHANGED_DEFAULTS["setups"]


def test_a_tuner_filled_playbook_set_gets_the_playbook_values():
    filled = {name: spec.default for name, spec in _spec().items()}
    s = InvestmentsSwing(filled)
    assert s.params["rule_preset"] == "playbook"
    for k, v in playbook_values().items():
        assert s.params[k] == v, k
    assert s._engine == "playbook"


def test_new_switch_classic_holds_no_legacy_name():
    assert not set(new_switch_classic()) & LEGACY_KEYS


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ({}, "playbook"),
        ({"min_rr": 2.5}, "playbook"),
        ({"rule_preset": "classic"}, "classic"),
        ({"rule_preset": "playbook", **dict.fromkeys(LEGACY_KEYS, 0)}, "playbook"),
    ],
)
def test_migrate_preset(raw, expected):
    assert migrate_preset(raw) == expected


def test_a_complete_v1_set_loads_as_classic():
    assert migrate_preset(_v1()) == "classic"
    s = InvestmentsSwing(_v1())
    assert s.params["rule_preset"] == "classic"
    assert s._engine == "classic"
    for k, v in classic_values().items():
        assert s.params[k] == v, k


def test_a_v1_set_with_a_generic_override_still_loads_as_classic():
    assert migrate_preset({**_v1(), "asset_classes": ["equity"]}) == "classic"


def test_a_v1_set_plus_one_new_key_loads_as_playbook():
    new = next(iter(new_switch_classic()))
    raw = {**_v1(), new: _spec()[new].default}
    assert migrate_preset(raw) == "playbook"
    assert InvestmentsSwing(raw).params["rule_preset"] == "playbook"


def test_a_partial_set_gets_the_playbook_defaults():
    s = InvestmentsSwing({"min_rr": 2.5})
    assert s.params["rule_preset"] == "playbook"
    assert s.params["min_rr"] == 2.5
    assert s.params["setups"] == playbook_values()["setups"]
    assert s.params["require_rs_high"] is False
    assert s._engine == "playbook"


def test_explicit_values_win_over_the_preset():
    s = InvestmentsSwing({"rule_preset": "classic", "band_tolerance": 0.02})
    assert s.params["band_tolerance"] == 0.02
    assert s._engine == "classic"


def test_explicit_playbook_choices_equal_to_the_old_defaults_are_kept():
    """Under playbook an explicit value is never overwritten, even when it
    equals an old v1 default: the RS line high gate and the old three
    setups can be chosen again."""
    raw = {
        "rule_preset": "playbook",
        "require_rs_high": True,
        "setups": "breakout,range_breakout,oversold_rebound",
        "band_tolerance": 0.01,
    }
    s = InvestmentsSwing(raw)
    for k, v in raw.items():
        assert s.params[k] == v, k


def test_every_new_rule_can_be_switched_off_alone_under_playbook():
    name, value = next((k, v) for k, v in new_switch_classic().items() if isinstance(v, bool))
    s = InvestmentsSwing({name: value})
    assert s.params[name] == value
    assert s.params["rule_preset"] == "playbook"


def test_classic_forces_every_new_rule_to_its_classic_value():
    """classic means the strategy as it was: a new rule cannot be switched
    on under it (use playbook and switch rules off instead)."""
    raw = {"rule_preset": "classic", "universe_gates": True, "max_entry_pct": 0.03}
    s = InvestmentsSwing(raw)
    for k, v in new_switch_classic().items():
        assert s.params[k] == v, k
    assert s._engine == "classic"


def test_saved_sets_round_trip(tmp_path):
    for raw in ({}, {"rule_preset": "classic"}, _v1()):
        s = InvestmentsSwing(raw)
        s.save(tmp_path / "s")
        loaded = InvestmentsSwing.load(tmp_path / "s")
        assert loaded.params == s.params
        assert loaded._engine == s._engine


def test_unknown_preset_is_refused():
    with pytest.raises(ValueError):
        InvestmentsSwing({"rule_preset": "aggressive"})
    with pytest.raises(ValueError):
        preset_values("aggressive")


def test_the_tuned_parameters_are_the_eight_v1_ones():
    """The search space did not grow: every new rule is fixed, so a classic
    and a playbook search count the same trials (P2, P4)."""
    tuned = {p.name for p in InvestmentsSwing.parameter_spec() if p.tunable}
    assert tuned == {
        "min_rs_rank", "base_bars", "vol_mult", "max_extension", "range_bars",
        "min_correction", "min_rr", "max_hold_bars",
    }  # fmt: skip


def test_a_tuner_filled_set_with_rule_preset_classic_runs_classic():
    """Tuners fill every name with its spec default (``fix_params``): the
    empty ``setups`` gives the old three and every new rule is forced off,
    so the classic engine runs. ``require_rs_high`` and ``band_tolerance``
    keep the filled (playbook) values: pin them, or a stored v1 set, for
    the exact v1 values."""
    filled = {name: spec.default for name, spec in _spec().items()}
    filled.update(rule_preset="classic", min_rs_rank=50.0)
    s = InvestmentsSwing(filled)
    assert s._engine == "classic"
    assert s.params["min_rs_rank"] == 50.0
    assert s.params["setups"] == CHANGED_DEFAULTS["setups"]
    for k, v in new_switch_classic().items():
        assert s.params[k] == v, k


def test_classic_keeps_an_explicit_legacy_value_at_the_playbook_value():
    """The classic golden pins require_rs_high False under classic."""
    s = InvestmentsSwing({"rule_preset": "classic", "require_rs_high": False})
    assert s.params["require_rs_high"] is False
    assert s._engine == "classic"
