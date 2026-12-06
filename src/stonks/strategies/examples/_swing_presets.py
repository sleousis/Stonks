"""Rule presets of ``investments_swing`` and the migration of stored
parameter sets (docs/strategies/investments-swing.md, "Presets").

``playbook`` (the default) runs every rule of the owner's playbook that the
lab can test. The spec defaults are the playbook values, so the preset
only fills names a set leaves out, and an explicit value always wins.

``classic`` switches every rule added by the full playbook extension off
and restores the three old defaults that changed, so the strategy behaves
exactly as it did before the extension. It forces every new parameter to
its classic value whatever the set holds (classic means classic: to run
some new rules, use ``playbook`` and switch the others off).

A stored parameter set written before the extension holds every one of the
41 old names and nothing else (``BaseStrategy.save``, registry artifacts,
lab manifests and model versions all store the merged, complete dict). Such
a set keeps its old meaning: it loads as ``classic``. Any other set without
``rule_preset`` (a console override, a hand-written dict) gets the playbook
defaults for what it leaves out.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from functools import cache
from typing import Any, Literal

from stonks.core.params import ParameterSpec
from stonks.strategies.base import ASSET_CLASSES_PARAM, SHORT_MODE_PARAM

__all__ = [
    "CHANGED_DEFAULTS",
    "LEGACY_KEYS",
    "RULE_PRESETS",
    "RulePreset",
    "apply_preset",
    "classic_values",
    "migrate_preset",
    "new_switch_classic",
    "playbook_values",
    "preset_values",
]

RulePreset = Literal["playbook", "classic"]
RULE_PRESETS: tuple[RulePreset, ...] = ("playbook", "classic")
_GENERIC_KEYS = frozenset({ASSET_CLASSES_PARAM, SHORT_MODE_PARAM})

#: The parameter names of ``investments_swing`` before the full playbook
#: extension (origin/main at 7db3bd74). Frozen: never edit.
LEGACY_KEYS: frozenset[str] = frozenset(
    {
        "setups", "universe", "index_ticker", "vix_ticker", "require_trend_template",
        "sma200_rising_bars", "min_above_low", "max_below_high", "min_rs_rank", "base_bars",
        "max_base_depth", "max_last_contraction", "vol_mult", "vol_window", "max_extension",
        "require_rs_high", "range_bars", "max_range_height", "min_touches", "touch_tolerance",
        "stop_atr_mult", "min_correction", "band_tolerance", "trigger_window", "stop_lookback",
        "min_rr", "earnings_blackout_days", "partial_fraction", "breakeven_at_1r", "trail_ema",
        "time_stop_bars", "max_hold_bars", "breadth_low", "breadth_high", "vix_stress",
        "sector_priority", "insider_priority", "insider_days", "risk_per_trade",
        "max_position_weight", "max_positions",
    }
)  # fmt: skip

#: The old defaults of the legacy parameters whose default the playbook
#: changed: the RS line high is a ranking bonus (C1, R-41-1), the rebound
#: needs a close at or under the middle band (C13, R-4128-4), and the
#: retest and flag setups are on (C5, R-1132-1; R-160-1).
CHANGED_DEFAULTS: Mapping[str, Any] = {
    "require_rs_high": True,
    "band_tolerance": 0.01,
    "setups": "breakout,range_breakout,oversold_rebound",
}


@cache
def playbook_values() -> dict[str, Any]:
    """The playbook values of the three legacy parameters whose default the
    playbook changed. They are also their spec defaults."""
    from stonks.strategies.examples._swing_setups import default_setups

    return {"require_rs_high": False, "band_tolerance": 0.0, "setups": default_setups()}


def _lane_classic_values() -> dict[str, Any]:
    """The classic values the SETUPS and CONTEXT lanes declare."""
    from stonks.strategies.examples._swing_context import context_classic_values
    from stonks.strategies.examples._swing_setups import setups_classic_values

    return {**setups_classic_values(), **context_classic_values()}


@cache
def classic_values() -> dict[str, Any]:
    """The ``classic`` preset: every new parameter at the value that
    switches its rule off, plus the old defaults that changed."""
    values = {k: v for k, v in _lane_classic_values().items() if k not in LEGACY_KEYS}
    values.update(CHANGED_DEFAULTS)
    return values


@cache
def new_switch_classic() -> dict[str, Any]:
    """The classic preset restricted to the parameters the extension added:
    when all hold these values the classic engine runs."""
    return {k: v for k, v in classic_values().items() if k not in LEGACY_KEYS}


def preset_values(preset: str) -> dict[str, Any]:
    """The parameter values a preset sets (explicit values win over them)."""
    if preset == "playbook":
        return dict(playbook_values())
    if preset == "classic":
        return dict(classic_values())
    raise ValueError(f"rule_preset must be one of {RULE_PRESETS}, got {preset!r}")


def apply_preset(
    raw: Mapping[str, Any], preset: str, spec: Sequence[ParameterSpec]
) -> dict[str, Any]:
    """``raw`` with ``preset`` applied. An explicit value always wins,
    except that ``classic`` forces every parameter the extension added to
    its classic value (classic means classic).

    ``setups`` empty (its spec default) means "the preset's setups": the
    five playbook setups, or the old three under ``classic``. Tuners and
    forms fill every name with its spec default (``fix_params``), so a lab
    run that pins only ``rule_preset=classic`` still runs the old setups.
    ``require_rs_high`` and ``band_tolerance`` take the preset's value only
    when ``raw`` leaves them out."""
    del spec  # the spec defaults are the playbook values (module doc)
    if preset not in RULE_PRESETS:
        raise ValueError(f"rule_preset must be one of {RULE_PRESETS}, got {preset!r}")
    out = dict(raw)
    values = playbook_values() if preset == "playbook" else CHANGED_DEFAULTS
    if preset == "classic":
        out.update(new_switch_classic())
    for name, value in values.items():
        if name == "setups":
            if not str(out.get(name) or "").strip():
                out[name] = value
        else:
            out.setdefault(name, value)
    out["rule_preset"] = preset
    return out


def migrate_preset(raw: Mapping[str, Any]) -> str:
    """The preset a stored or given parameter set means.

    An explicit ``rule_preset`` wins. A complete pre-extension set (exactly
    the 41 legacy names) means ``classic``, so stored runs and model
    versions keep their behaviour. Anything else means ``playbook``."""
    if "rule_preset" in raw:
        return str(raw["rule_preset"])
    # the generic overrides any strategy accepts do not date a set
    keys = set(raw.keys()) - _GENERIC_KEYS
    if keys == LEGACY_KEYS:
        return "classic"
    return "playbook"
