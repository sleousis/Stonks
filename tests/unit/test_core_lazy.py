"""``stonks.core.lazy``: package exports that load on first use."""

from __future__ import annotations

import sys
import types

import pytest

from stonks.core.lazy import lazy_exports


def test_a_lazy_name_loads_its_module_on_first_use() -> None:
    getter = lazy_exports("pkg", {"rgb_to_hsv": "colorsys"})
    sys.modules.pop("colorsys", None)
    assert getter("rgb_to_hsv") is __import__("colorsys").rgb_to_hsv


def test_an_unknown_name_raises_attribute_error() -> None:
    getter = lazy_exports("pkg", {"rgb_to_hsv": "colorsys"})
    with pytest.raises(AttributeError, match="pkg"):
        getter("nope")


def test_the_value_is_cached_on_the_package() -> None:
    pkg = types.ModuleType("fake_pkg")
    sys.modules["fake_pkg"] = pkg
    try:
        getter = lazy_exports("fake_pkg", {"rgb_to_hsv": "colorsys"})
        value = getter("rgb_to_hsv")
        assert pkg.__dict__["rgb_to_hsv"] is value
    finally:
        del sys.modules["fake_pkg"]
