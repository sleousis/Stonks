"""Characterization tests for every registry that discovers plugins.

Each registry is checked against a plain reference scan written here from
its documented rules (which modules it reads, which classes count, how it
is keyed and ordered). The registries share ``stonks.core.discovery``, so
these pin that moving them onto it kept the same keys, order and classes.
"""

from __future__ import annotations

import importlib
import inspect
import pkgutil
from collections.abc import Callable, Collection
from typing import Any

import pytest


def _modules(package: str, skip: Collection[str] = ("base",), prefix: str = "") -> list[Any]:
    pkg = importlib.import_module(package)
    return [
        importlib.import_module(f"{package}.{info.name}")
        for info in pkgutil.iter_modules(pkg.__path__)
        if not info.name.startswith("_") and info.name not in skip and info.name.startswith(prefix)
    ]


def _scan(
    package: str,
    keep: Callable[[type], bool],
    key: Callable[[type], Any],
    skip: Collection[str] = ("base",),
) -> dict[Any, type]:
    found: dict[Any, type] = {}
    for module in _modules(package, skip):
        for _, cls in inspect.getmembers(module, inspect.isclass):
            if cls.__module__ == module.__name__ and keep(cls):
                assert key(cls) not in found, f"duplicate {key(cls)!r} in {package}"
                found[key(cls)] = cls
    return found


def _concrete(base: type) -> Callable[[type], bool]:
    return lambda c: issubclass(c, base) and not inspect.isabstract(c)


def _names(values: Any) -> list[str]:
    def one(v: Any) -> str:
        o = v if hasattr(v, "__qualname__") else type(v)
        return f"{o.__module__}.{o.__qualname__}"

    return [one(v) for v in values]


def test_universe_providers_and_index_sources() -> None:
    from stonks.universes import registry
    from stonks.universes.base import UniverseProvider
    from stonks.universes.index_sources.base import IndexSource

    want = _scan("stonks.universes.providers", _concrete(UniverseProvider), lambda c: c.kind)
    assert registry.provider_kinds() == sorted(want)
    for kind, cls in want.items():
        assert type(registry.provider_for(kind)) is cls
    want_idx = _scan(
        "stonks.universes.index_sources", _concrete(IndexSource), lambda c: c.source_id
    )
    assert registry.index_source_classes() == want_idx
    assert list(registry.index_source_classes()) == list(want_idx)
    with pytest.raises(KeyError, match="unknown universe kind"):
        registry.provider_for("nope")


def test_screen_metrics() -> None:
    from stonks.screener import registry
    from stonks.screener.metrics.base import ScreenMetric

    want = _scan(
        "stonks.screener.metrics",
        lambda c: _concrete(ScreenMetric)(c) and getattr(c, "id", None) is not None,
        lambda c: c.id,
    )
    assert registry.metric_ids() == sorted(want)
    assert [type(m) for m in registry.all_metrics()] == [want[k] for k in sorted(want)]


def test_event_alert_kinds() -> None:
    from stonks.calendars import alerts
    from stonks.calendars.alert_kinds.base import EventAlertKind

    want = _scan("stonks.calendars.alert_kinds", _concrete(EventAlertKind), lambda c: c.kind)
    assert [type(k) for k in alerts.alert_kinds()] == [want[k] for k in sorted(want)]


def test_calendar_push_providers() -> None:
    from stonks.calendars.push import registry
    from stonks.calendars.push.base import CalendarPushProvider

    want = _scan(
        "stonks.calendars.push",
        lambda c: _concrete(CalendarPushProvider)(c) and bool(c.name),
        lambda c: c.name,
        skip=("base", "registry", "settings"),
    )
    assert registry.provider_classes() == want
    assert registry.provider_names() == sorted(want)


def test_backfill_phases() -> None:
    from stonks.ingest.backfill import registry
    from stonks.ingest.backfill.base import BackfillPhase

    want = _scan(
        "stonks.ingest.backfill.phases",
        _concrete(BackfillPhase),
        lambda c: c.phase_id,
        skip=(),
    )
    got = registry.all_phases()
    assert [type(p) for p in got] == sorted(want.values(), key=lambda c: (c.order, c.phase_id))
    with pytest.raises(ValueError, match="unknown backfill phases"):
        registry.select_phases(["nope"])


def test_survival_tests() -> None:
    from stonks.lab.survival import registry

    want = _scan(
        "stonks.lab.survival",
        lambda c: (
            not c.__name__.startswith("_")
            and isinstance(c.__dict__.get("id"), str)
            and callable(getattr(c, "run", None))
        ),
        lambda c: c.__dict__["id"],
        skip=("base", "registry"),
    )
    import stonks.lab.survival as package

    got = registry.discover_survival_tests(package)
    assert got == want
    assert list(got) == sorted(want)


def test_tuners() -> None:
    from stonks.lab.tuning import registry

    names = registry.tuner_names()
    assert {"grid", "random", "optuna", "prescreen"} <= set(names)
    assert names == sorted(names)
    with pytest.raises(ValueError, match="unknown tuner"):
        registry.build_tuner("nope")


def test_strategy_catalog() -> None:
    from stonks.lab import catalog
    from stonks.strategies.base import BaseStrategy

    want: dict[str, type] = dict(catalog.wrapper_classes())
    for module in _modules("stonks.strategies.examples", skip=()):
        for _, cls in inspect.getmembers(module, inspect.isclass):
            if (
                issubclass(cls, BaseStrategy)
                and cls.__module__ == module.__name__
                and not cls.__name__.startswith("_")
            ):
                want[cls.id] = cls
    got = catalog.strategy_catalog()
    assert {k: v for k, v in got.items() if k in want} == want
    assert list(got) == sorted(got)


def test_portfolio_constructors() -> None:
    from stonks.portfolio import base

    names = base.constructor_names()
    assert names == sorted(base._REGISTRY)
    assert {"equal_weight_top_n", "inverse_vol", "hrp", "erc"} <= set(names)
    with pytest.raises(ValueError, match="unknown portfolio constructor"):
        base.get_constructor("nope")


def test_risk_rules() -> None:
    from stonks.production import rules

    got = rules.registered_rules()
    assert [(r.order, r.name) for r in got] == sorted((r.order, r.name) for r in got)
    assert set(_names(got)) == {f"{c.__module__}.{c.__qualname__}" for c in rules._RULES.values()}
    assert len(got) >= 30


def test_tick_hooks_and_gates() -> None:
    from stonks.production import hooks

    for stage in ("portfolio", "tick"):
        got = hooks.registered_hooks(stage)  # type: ignore[arg-type]
        assert [(h.order, h.name) for h in got] == sorted((h.order, h.name) for h in got)
    gates = hooks.registered_gates()
    assert [(g.order, g.name) for g in gates] == sorted((g.order, g.name) for g in gates)
    assert len(hooks._HOOKS) + len(hooks._GATES) >= 3


def test_account_rules() -> None:
    from stonks.accounts import rules

    got = rules.registered_account_rules()
    assert [(r.order, r.name) for r in got] == sorted((r.order, r.name) for r in got)
    assert len(got) >= 10


def test_connection_providers() -> None:
    from stonks.connections import registry
    from stonks.connections.base import ProviderDisabled
    from stonks.execution.brokers.crypto.profiles.registry import exchange_profiles

    got = registry.provider_classes()
    assert list(got) == sorted(got)
    want = {
        c.provider
        for m in _modules("stonks.connections.providers", skip=())
        for c in vars(m).values()
        if inspect.isclass(c) and c.__module__ == m.__name__ and "provider" in c.__dict__
    }
    # one provider per exchange profile (connections/providers/crypto.py)
    want |= set(exchange_profiles())
    assert set(got) == want
    with pytest.raises(ProviderDisabled, match="unknown provider"):
        registry.provider_class("nope")


def test_statement_presets() -> None:
    from stonks.connections.statement_csv import StatementError
    from stonks.connections.statement_presets import registry

    got = registry.presets()
    assert [(p.broker.lower(), p.id) for p in got] == sorted((p.broker.lower(), p.id) for p in got)
    assert "degiro" in {p.broker.lower() for p in got}
    with pytest.raises(StatementError, match="no preset named"):
        registry.preset("nope")


def test_stream_sources() -> None:
    from stonks.streaming import registry
    from stonks.streaming.base import StreamConfigError

    got = registry.stream_source_classes()
    assert list(got) == sorted(got) and len(got) >= 1
    with pytest.raises(StreamConfigError, match="unknown streaming source"):
        registry.stream_source_class("nope")


def test_stop_sources() -> None:
    from stonks.journal import stops

    got = stops.registered_sources()
    assert [(s.priority, s.name) for s in got] == sorted((s.priority, s.name) for s in got)
    assert {"order_plan", "protective_stop"} <= {s.name for s in got}


def test_execution_algos() -> None:
    from stonks.execution.algos import base

    assert base.algo_names() == sorted(base._REGISTRY) and len(base._REGISTRY) >= 1
    with pytest.raises(base.AlgoParamsError, match="unknown execution algo"):
        base.get_algo("nope")


def test_weight_estimators() -> None:
    from stonks.features.forecast_weights import base

    names = base.weight_estimator_names()
    assert names == sorted(names) and len(names) >= 1
    with pytest.raises(ValueError, match="unknown weight estimator"):
        base.get_weight_estimator("nope")


def test_forecasters() -> None:
    import stonks.features.forecasters as package
    from stonks.features.forecasters import registry
    from stonks.features.forecasters.base import Forecaster

    want = _scan(
        "stonks.features.forecasters",
        lambda c: (
            _concrete(Forecaster)(c)
            and not c.__name__.startswith("_")
            and isinstance(c.__dict__.get("name"), str)
            and bool(c.__dict__["name"])
        ),
        lambda c: c.__dict__["name"],
        skip=("base", "registry", "cutoff"),
    )
    got = registry.discover_forecasters(package)
    assert got == want
    assert list(got) == sorted(want)


def test_regime_conditions() -> None:
    from stonks.features import regime_conditions

    got = regime_conditions.condition_kinds()
    assert list(got) == sorted(got)
    modules = {m.__name__ for m in _modules("stonks.features", skip=(), prefix="regime_")}
    assert "stonks.features.regime_conditions" in modules
    # Tests may define conditions of their own, so only the shipped ones count.
    assert {c.__module__ for c in got.values() if c.__module__.startswith("stonks.")} <= modules


def test_pricing_models() -> None:
    from stonks.options.pricing import base

    got = base.pricing_models()
    assert {"black_scholes", "american_baw"} <= set(got)
    assert list(got) == sorted(got)
    with pytest.raises(ValueError, match="unknown pricing model"):
        base.pricing_model("nope")


def test_option_strategies() -> None:
    from stonks.options import strategies
    from stonks.options.strategy import OptionStrategy

    want = _scan("stonks.options.strategies", _concrete(OptionStrategy), lambda c: c.id, skip=())
    got = strategies.option_strategy_catalog()
    assert got == want
    assert list(got) == sorted(want)


def test_option_structures() -> None:
    from stonks.options import structures

    got = structures.structures()
    assert list(got) == sorted(got) and len(got) >= 5
    assert all(s.name == name and callable(s.build) for name, s in got.items())


def test_retention_rules() -> None:
    from stonks.retention import base

    got = base.retention_rules()
    assert [(r.order, r.id) for r in got] == sorted((r.order, r.id) for r in got)
    assert set(_names(got)) == {f"{c.__module__}.{c.__qualname__}" for c in base._RULES.values()}
    assert {r.__module__ for r in got} <= {m.__name__ for m in _modules("stonks.retention.rules")}


def test_platform_monitor_sources() -> None:
    from stonks.platform_monitor import sources
    from stonks.platform_monitor.sources.base import ResourceSource

    want = _scan("stonks.platform_monitor.sources", _concrete(ResourceSource), lambda c: c.key)
    got = sources.discover_sources()
    assert got == want
    assert list(got) == sorted(want)


def test_status_probes() -> None:
    from stonks.app.status_board import registry

    got = registry.registered_probes()
    assert [(p.order, p.key) for p in got] == sorted((p.order, p.key) for p in got)
    assert len(got) >= 10


def test_tool_summaries() -> None:
    from stonks.assistant import tool_summaries

    names = {
        info.name
        for info in pkgutil.iter_modules(tool_summaries.__path__)
        if not info.name.startswith("_")
    }
    assert tool_summaries.known() == frozenset(names)


def test_widget_shapers() -> None:
    from stonks.assistant import widgets

    modules = _modules("stonks.assistant.widgets", skip=())
    want = sorted(modules, key=lambda m: (not getattr(m, "TOOLS", ()), getattr(m, "ORDER", 50)))
    assert list(widgets.shapers()) == want


def test_swing_setups() -> None:
    from stonks.strategies.examples import _swing_setups
    from stonks.strategies.examples._swing_setups import SwingSetup

    found: dict[str, type] = {}
    for module in _modules("stonks.strategies.examples._swing_setups", skip=()):
        for cls in vars(module).values():
            if (
                isinstance(cls, type)
                and issubclass(cls, SwingSetup)
                and cls is not SwingSetup
                and not cls.__name__.startswith("_")
                and getattr(cls, "id", None)
                and cls.__module__ == module.__name__
            ):
                found[cls.id] = cls
    want = sorted(found.values(), key=lambda c: (c.priority, c.id))
    assert list(_swing_setups.setup_classes()) == want


def test_factor_library() -> None:
    from stonks.factors import registry

    sets = registry.factor_sets()
    modules = [
        m
        for m in _modules("stonks.factors.library", skip=())
        if callable(getattr(m, "factors", None))
    ]
    assert list(sets) == [m.__name__.rsplit(".", 1)[1] for m in modules]
    for module in modules:
        assert sets[module.__name__.rsplit(".", 1)[1]] == [f.id for f in module.factors()]


def test_drain_participants() -> None:
    from stonks.app import drain_participants

    names = sorted(
        info.name
        for info in pkgutil.iter_modules(drain_participants.__path__)
        if not info.name.startswith("_")
    )
    assert drain_participants.participant_names() == names
