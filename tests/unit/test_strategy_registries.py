"""A new strategy, wrapper or Studio template is one new module, with no
central list edited (REQ-STRAT-XC-7, P43, P44)."""

from __future__ import annotations

import sys
import textwrap
from pathlib import Path

import pytest

from stonks.lab import catalog
from stonks.strategies._wrapping import InnerStrategyWrapper
from stonks.strategies.rules import TEMPLATES
from stonks.strategies.rules.templates import discover_templates


def test_the_catalog_keeps_no_hand_list_of_wrappers():
    assert not hasattr(catalog, "_WRAPPERS")


def test_every_wrapper_module_is_in_the_catalog():
    found = catalog.wrapper_classes()
    assert set(found) == {
        "feature_regime_filter",
        "last_trade_filter",
        "latent_regime_filter",
        "macro_regime_filter",
        "regime_filter",
        "trailing_stop",
    }
    for ident, cls in found.items():
        assert issubclass(cls, InnerStrategyWrapper)
        assert catalog.strategy_catalog()[ident] is cls
        assert catalog.is_wrapper(cls)
    assert not catalog.is_wrapper(catalog.strategy_catalog()["momentum"])


def _package(tmp_path: Path, name: str, modules: dict[str, str]) -> str:
    pkg = tmp_path / name
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    for module, body in modules.items():
        (pkg / f"{module}.py").write_text(textwrap.dedent(body))
    return name


@pytest.fixture
def on_path(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(tmp_path))
    yield tmp_path
    for name in [m for m in sys.modules if m.startswith("xc7_")]:
        sys.modules.pop(name)


def test_a_new_wrapper_module_is_found(on_path):
    name = _package(
        on_path,
        "xc7_wrappers",
        {
            "gate": """
                from stonks.strategies._wrapping import InnerStrategyWrapper

                class Gate(InnerStrategyWrapper):
                    id = "xc7_gate"
            """
        },
    )
    found = catalog.wrapper_classes(name)
    assert list(found) == ["xc7_gate"]


def test_a_new_template_module_is_found(on_path):
    name = _package(
        on_path,
        "xc7_templates",
        {
            "late": """
                from stonks.strategies.rules.templates import RuleTemplate, Said

                S = Said("Late", "Late")

                TEMPLATE = RuleTemplate(
                    id="late", name=S, idea=S, fails=S, other_side=S, spec={}, order=2
                )
            """,
            "early": """
                from stonks.strategies.rules.templates import RuleTemplate, Said

                S = Said("Early", "Early")

                TEMPLATE = RuleTemplate(
                    id="early", name=S, idea=S, fails=S, other_side=S, spec={}, order=1
                )
            """,
            "helpers": "X = 1\n",
        },
    )
    assert list(discover_templates(name)) == ["early", "late"]


def test_the_studio_templates_keep_their_order():
    assert list(TEMPLATES) == [
        "rsi_mean_reversion",
        "sma_trend_following",
        "donchian_breakout",
        "good_companies",
        "monthly_rotation",
        "market_gate",
    ]


def test_indicator_kinds_come_from_the_spec_models():
    """One place lists a kind: its model in the ``Indicator`` union."""
    from stonks.strategies.rules import spec

    expected = (
        "close",
        "volume",
        "sma",
        "ema",
        "rsi",
        "roc",
        "trailing_return",
        "zscore",
        "atr",
        "donchian_high",
        "donchian_low",
        "efficiency_ratio",
        "kama",
        *spec.FUNDAMENTAL_KINDS,
        "formula",
        "forecast",
        "score",
    )
    assert expected == spec.INDICATOR_KINDS
    assert spec.FUNDAMENTAL_KINDS == (
        "earnings_yield",
        "fcf_yield",
        "roe",
        "gross_margin",
        "leverage",
    )
