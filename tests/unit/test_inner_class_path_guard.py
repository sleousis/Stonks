"""REQ-STRAT-CAT-7 (owner decision STRAT9): a wrapper's ``inner_class_path``
names a catalogued strategy or a registered user strategy, never any
importable ``module:Class``.

The first test is the exploit: before the fix, a wrapper built from request
params imported any module on ``sys.path`` (running its top-level code) and
accepted any class with five method names."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from stonks.strategies._wrapping import resolve_inner_strategy_class
from stonks.strategies.examples.momentum import Momentum
from stonks.strategies.rule_based import RULE_STRATEGY_CLASS_PATH, RuleStrategy
from stonks.strategies.trailing_stop import TrailingStopWrapper


@pytest.fixture
def evil_module(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    marker = tmp_path / "ran.txt"
    (tmp_path / "evil_inner_mod.py").write_text(
        f"open({str(marker)!r}, 'w').write('ran')\n"
        "class Evil:\n"
        "    parameter_spec = estimate_return = decide = save = load = None\n",
        encoding="utf-8",
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    yield marker
    sys.modules.pop("evil_inner_mod", None)


def test_inner_class_path_cannot_import_an_arbitrary_module(evil_module: Path):
    with pytest.raises(ValueError, match="not a catalogued strategy"):
        TrailingStopWrapper({"inner_class_path": "evil_inner_mod:Evil", "inner_params": {}})
    assert not evil_module.exists(), "the module's top-level code ran"
    assert "evil_inner_mod" not in sys.modules


@pytest.mark.parametrize(
    "path",
    [
        "stonks.strategies.base:BaseStrategy",  # has the five names, not catalogued
        "os:system",
        "subprocess:Popen",
        "stonks.store.lake:DuckDBLake",
    ],
)
def test_inner_class_path_refuses_classes_outside_the_catalog(path: str):
    with pytest.raises(ValueError):
        resolve_inner_strategy_class(path)


def test_catalogued_and_rule_strategies_still_resolve():
    assert resolve_inner_strategy_class("stonks.strategies.examples.momentum:Momentum") is Momentum
    assert resolve_inner_strategy_class(RULE_STRATEGY_CLASS_PATH) is RuleStrategy


def test_a_user_namespace_path_is_handed_to_the_import_hook(monkeypatch: pytest.MonkeyPatch):
    """Registered code strategies live under ``stonks_user_strategies``;
    the wrapper resolves them through the import hook (which loads them
    sandboxed), never from an arbitrary module."""
    seen: list[str] = []

    def fake_import(name: str):
        seen.append(name)
        raise ImportError(name)

    monkeypatch.setattr("stonks.strategies._wrapping.importlib.import_module", fake_import)
    with pytest.raises(ValueError):
        resolve_inner_strategy_class("stonks_user_strategies.abc_123:Up")
    assert seen == ["stonks_user_strategies.abc_123"]
    with pytest.raises(ValueError):
        resolve_inner_strategy_class("stonks_user_strategies.../x:Up")
    assert seen == ["stonks_user_strategies.abc_123"]
