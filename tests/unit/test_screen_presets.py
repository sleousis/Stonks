"""Named preset screens a first-time user starts from (REQ-UNIV-SCR-21)."""

from __future__ import annotations

from stonks.screener.presets import preset_for, screen_presets
from stonks.screener.spec import ScreenSpec


def test_value_momentum_quality_and_new_highs_are_offered():
    ids = [p.id for p in screen_presets()]
    assert {"value", "momentum", "quality", "new_highs"} <= set(ids)
    assert len(ids) == len(set(ids))


def test_every_preset_is_a_valid_editable_spec_with_words():
    for p in screen_presets():
        assert p.name and p.description and p.description.endswith(".")
        assert isinstance(p.spec, ScreenSpec)
        # A spec the API takes back unchanged: it opens as an editable screen.
        assert ScreenSpec.model_validate(p.spec.model_dump(exclude_none=True)) == p.spec
        assert p.spec.filters, p.id
        assert p.spec.sort_by is not None and p.spec.limit is not None


def test_new_highs_keeps_closes_near_the_year_high():
    spec = preset_for("new_highs").spec
    bound = next(f for f in spec.filters if f.metric == "from_high_52w")
    assert bound.min is not None and -0.05 <= bound.min < 0 and bound.max is None


def test_an_unknown_preset_is_a_key_error():
    import pytest

    with pytest.raises(KeyError):
        preset_for("nope")
