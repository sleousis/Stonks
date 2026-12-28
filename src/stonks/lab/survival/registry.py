"""Survival-test registry and suite presets (BL-10).

Every public class in a ``stonks.lab.survival`` module that has a string
``id`` and a ``run`` method is a survival test, keyed by that ``id``. Adding
a test means adding one module; no list is edited. Modules starting with
``_`` (helpers), ``base`` and this module are skipped.

Outside packages add tests through the ``stonks.survival_tests`` entry
point group (``lab.plugins``). A plugin never replaces a built-in id.

A test class may declare an ``Options`` pydantic model and a
``build(options) -> SurvivalTest`` classmethod. Without them the registry
calls the constructor with the options as keyword arguments.

``SUITE_PRESETS`` names suites by id; ``PRESET_OPTIONS`` gives a preset's
tests their options. Ids that haven't landed yet are
skipped with a logged warning, so a preset can list tests ahead of them.
"""

from __future__ import annotations

import inspect
import types
import typing
from collections.abc import Mapping, Sequence
from functools import cache
from types import ModuleType
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, create_model
from pydantic import ValidationError as PydanticValidationError
from pydantic_core import to_jsonable_python

from stonks.core.discovery import discover_classes
from stonks.core.protocols import SurvivalTest
from stonks.logging import get_logger

__all__ = [
    "PRESET_OPTIONS",
    "SUITE_PRESETS",
    "build_survival_test",
    "config_model",
    "describe",
    "discover_survival_tests",
    "options_model",
    "preset_names",
    "preset_options",
    "resolve_preset",
    "resolve_suite",
    "survival_test_classes",
    "survival_test_names",
]

_log = get_logger("stonks.lab.survival.registry")

_SKIPPED_MODULES = frozenset({"base", "registry"})

#: Named suites. Every one runs ``lookahead`` (P12, REQ-LAB-SURV-18), because
#: a result without it looks the same as one that passed. ``quick`` is the
#: everyday check; ``standard`` adds
#: robustness, the deflated Sharpe, cost stress and the (informational)
#: signal IC; ``promotion`` (with the event study and the vs-random gate,
#: P5/P6, and the pool correlation test, P17) is what a
#: strategy should survive before it is registered (the default suite of
#: registering lab runs).
SUITE_PRESETS: dict[str, tuple[str, ...]] = {
    "quick": ("oos", "lookahead", "period_stability"),
    "standard": (
        "oos",
        "lookahead",
        "period_stability",
        "perturbation",
        "walk_forward",
        "deflated_sharpe",
        "cost_stress",
        "signal_ic",
    ),
    "promotion": (
        "oos",
        "lookahead",
        "walk_forward",
        "deflated_sharpe",
        "pbo",
        "mc_trades",
        "cost_stress",
        "plateau",
        "cross_instrument",
        "benchmark_relative",
        "mcpt",
        "event_study",
        "vs_random",
        # 9.5.2 and 9.5.5: combinatorial purged CV, named crisis windows
        "cpcv",
        "crisis",
        # 23.9: White's Reality Check, Hansen's SPA and Romano-Wolf over the
        # trial family. One bootstrap matrix product, well under a second.
        "data_snooping",
        # P17 (REQ-STRAT-GATE-15): a strategy too close to an active one
        # fails unless it is clearly better. An empty pool passes.
        "pool_correlation",
    ),
}

#: The look-ahead check on a sample of the decision days, so it stays a small
#: part of the shortest run. A strategy that learns is trained twice per day.
_SAMPLED_LOOKAHEAD: dict[str, Any] = {"n_cuts": 3, "fitted_cuts": 2}

#: Options a preset gives its tests (``test id -> options``); a request's
#: own options for a test are applied over them. The promotion MCPT runs
#: 200 permutations and re-tunes only strategies with a non-trivial fit.
#: Its cross-instrument test adds held-out tickers from the lake so a small
#: universe still has enough names to be judged (RS-24).
PRESET_OPTIONS: dict[str, dict[str, dict[str, Any]]] = {
    "quick": {"lookahead": _SAMPLED_LOOKAHEAD},
    "standard": {"lookahead": _SAMPLED_LOOKAHEAD},
    "promotion": {
        "lookahead": _SAMPLED_LOOKAHEAD,
        "mcpt": {"n_permutations": 200, "retune": "auto"},
        "cross_instrument": {"held_out_auto": 3},
        "cpcv": {"n_groups": 6, "n_test_groups": 2},
    },
}


def discover_survival_tests(package: ModuleType) -> dict[str, type]:
    """``id -> class`` for every survival test defined in ``package``'s
    public modules, sorted by id. Raises on two classes sharing an id."""
    found = discover_classes(
        package,
        object,
        "id",
        skip=_SKIPPED_MODULES,
        accept=lambda cls: not cls.__name__.startswith("_") and _is_survival_test(cls),
        what="survival test id",
    )
    return dict(sorted(found.items()))


def _is_survival_test(cls: type) -> bool:
    """A class that defines a string ``id`` and has a ``run`` method."""
    return isinstance(cls.__dict__.get("id"), str) and callable(getattr(cls, "run", None))


@cache
def _default_tests() -> dict[str, type]:
    import stonks.lab.survival as package

    return discover_survival_tests(package)


def _plugin_tests(builtin: Mapping[str, type]) -> dict[str, type]:
    """The ``stonks.survival_tests`` entry points that look like a test
    (a string ``id`` and a ``run`` method) and take no built-in id."""
    from stonks.lab import plugins

    found: dict[str, type] = {}
    for plugin in plugins.plugin_objects(plugins.SURVIVAL_TESTS):
        cls = plugin.obj
        if not isinstance(cls, type) or not _is_survival_test(cls):
            _log.warning("lab.plugin.not_a_survival_test", name=plugin.name)
            continue
        test_id = cls.__dict__["id"]
        if test_id in builtin or test_id in found:
            _log.warning("lab.plugin.name_taken", group=plugin.group, name=test_id)
            continue
        found[test_id] = cls
    return found


def survival_test_classes() -> dict[str, type]:
    """``id -> class`` for every test in ``stonks.lab.survival`` and every
    plugin test, sorted by id."""
    builtin = _default_tests()
    return dict(sorted({**builtin, **_plugin_tests(builtin)}.items()))


def survival_test_names() -> list[str]:
    """Sorted ids of every registered survival test."""
    return list(survival_test_classes())


def build_survival_test(
    name: str,
    options: Mapping[str, Any] | BaseModel | None = None,
    *,
    tests: Mapping[str, type] | None = None,
) -> SurvivalTest:
    """Instantiate test ``name`` with ``options``. Raises ``ValueError`` on
    an unknown name (listing the valid ones) or on options the test rejects."""
    catalog = survival_test_classes() if tests is None else tests
    cls = catalog.get(name)
    if cls is None:
        raise ValueError(f"unknown survival test {name!r}; choose from {sorted(catalog)}")
    raw: dict[str, Any] = (
        options.model_dump() if isinstance(options, BaseModel) else dict(options or {})
    )
    options_model = getattr(cls, "Options", None)
    try:
        if isinstance(options_model, type) and issubclass(options_model, BaseModel):
            unknown = sorted(set(raw) - set(options_model.model_fields))
            if unknown:
                raise TypeError(f"unexpected options {unknown}")
            parsed = options_model.model_validate(raw)
            build = getattr(cls, "build", None)
            test = build(parsed) if callable(build) else cls(**parsed.model_dump())
            return _note_used_options(test, parsed.model_dump())
        return _note_used_options(cls(**raw), {**_init_defaults(cls), **raw})
    except (TypeError, PydanticValidationError) as exc:
        raise ValueError(f"invalid options for survival test {name!r}: {exc}") from None


def _init_defaults(cls: type) -> dict[str, Any]:
    """The constructor's keyword defaults, without the objects the lab
    builds (:data:`LAB_BUILT_PARAMS`)."""
    out: dict[str, Any] = {}
    for param in list(inspect.signature(cls.__init__).parameters.values())[1:]:
        if param.kind in (param.VAR_POSITIONAL, param.VAR_KEYWORD):
            continue
        if param.default is not param.empty:
            out[param.name] = param.default
    return out


def _note_used_options(test: Any, options: Mapping[str, Any]) -> Any:
    """Record on ``test`` the options it was built with, JSON-safe
    (``used_options``), so its report can show the threshold it really used
    (REQ-LAB-SURV-16). ``tuning`` is left out (the lab binds it later), and
    a value with no JSON form is shown as its text."""
    used = {
        key: to_jsonable_python(value, fallback=repr)
        for key, value in options.items()
        if key != "tuning"
    }
    try:
        test.used_options = used
    except AttributeError:  # a test with slots keeps its report as it is
        _log.debug("lab.survival.options_not_recorded", test=type(test).__name__)
    return test


#: Constructor parameters that are objects the lab builds, never options.
LAB_BUILT_PARAMS = frozenset({"config", "tuning"})
#: Options a request may still set but the console never shows: a seed and a
#: worker count are plumbing, not research choices.
HIDDEN_OPTIONS = frozenset({"seed", "max_workers"})


def _test_class(name: str) -> type:
    cls = survival_test_classes().get(name)
    if cls is None:
        raise ValueError(f"unknown survival test {name!r}; choose from {survival_test_names()}")
    return cls


def _init_hints(cls: type) -> dict[str, Any]:
    try:
        return typing.get_type_hints(cls.__init__)
    except Exception:  # an annotation only importable under TYPE_CHECKING
        return {}


def _model_in(annotation: Any) -> type[BaseModel] | None:
    """The pydantic model in ``annotation`` (``Model`` or ``Model | None``)."""
    candidates = (
        typing.get_args(annotation)
        if isinstance(annotation, types.UnionType) or typing.get_origin(annotation) is typing.Union
        else (annotation,)
    )
    for candidate in candidates:
        if isinstance(candidate, type) and issubclass(candidate, BaseModel):
            return candidate
    return None


@cache
def options_model(name: str) -> type[BaseModel]:
    """The pydantic model of test ``name``'s options (what a request's
    ``test_options[name]`` may set), whichever way the test declares them:
    an ``Options`` class, an ``options=`` constructor parameter typed as a
    model, or plain keyword arguments (``config`` and ``tuning`` are objects
    the lab builds, so they are left out)."""
    cls = _test_class(name)
    declared = getattr(cls, "Options", None)
    if isinstance(declared, type) and issubclass(declared, BaseModel):
        return declared
    hints = _init_hints(cls)
    fields: dict[str, Any] = {}
    for param in list(inspect.signature(cls.__init__).parameters.values())[1:]:
        if param.kind in (param.VAR_POSITIONAL, param.VAR_KEYWORD):
            continue
        if param.name in LAB_BUILT_PARAMS:
            continue
        annotation = hints.get(param.name, Any)
        if param.name == "options":
            model = _model_in(annotation)
            if model is not None:
                return model
        default = ... if param.default is param.empty else param.default
        help_text = getattr(cls, "option_help", {}).get(param.name)
        fields[param.name] = (annotation, Field(default, description=help_text))
    return create_model(  # type: ignore[call-overload]
        f"{cls.__name__}Options", __config__=ConfigDict(extra="forbid"), **fields
    )


def options_schema(name: str) -> dict[str, Any]:
    """JSON Schema of test ``name``'s options for an editor: the model's
    schema without :data:`HIDDEN_OPTIONS`. Requests still accept those."""
    schema = options_model(name).model_json_schema()
    props = schema.get("properties", {})
    for key in HIDDEN_OPTIONS:
        props.pop(key, None)
    required = [k for k in schema.get("required", []) if k not in HIDDEN_OPTIONS]
    if required:
        schema["required"] = required
    else:
        schema.pop("required", None)
    return schema


def config_model(name: str) -> type[BaseModel] | None:
    """The model of test ``name``'s ``config`` parameter, set through its own
    request field (``walk_forward``), or ``None``."""
    annotation = _init_hints(_test_class(name)).get("config")
    return _model_in(annotation) if annotation is not None else None


def describe(name: str) -> str:
    """The first paragraph of test ``name``'s docstring (else its module's),
    on one line."""
    cls = _test_class(name)
    doc = cls.__dict__.get("__doc__") or inspect.getmodule(cls).__doc__ or ""
    doc = inspect.cleandoc(doc)
    return " ".join(doc.split("\n\n", 1)[0].split())


def preset_names() -> list[str]:
    return sorted(SUITE_PRESETS)


def preset_options(name: str) -> dict[str, dict[str, Any]]:
    """A copy of the options preset ``name`` gives its tests (``{}`` when
    none). Raises on an unknown preset like :func:`resolve_preset`."""
    if name not in SUITE_PRESETS:
        raise ValueError(f"unknown survival preset {name!r}; choose from {preset_names()}")
    return {test: dict(opts) for test, opts in PRESET_OPTIONS.get(name, {}).items()}


def resolve_preset(name: str, *, available: Sequence[str] | None = None) -> list[str]:
    """The ids of preset ``name`` that are registered, in preset order. Ids
    not registered yet are skipped with a warning."""
    if name not in SUITE_PRESETS:
        raise ValueError(f"unknown survival preset {name!r}; choose from {preset_names()}")
    known = set(survival_test_names() if available is None else available)
    ids = SUITE_PRESETS[name]
    missing = [t for t in ids if t not in known]
    if missing:
        _log.warning("survival.preset.missing_tests", preset=name, missing=missing)
    return [t for t in ids if t in known]


def resolve_suite(
    tests: Sequence[str] | None,
    *,
    preset: str | None = None,
    default: str = "quick",
) -> list[str]:
    """Explicit ``tests`` win, then ``preset``, then the ``default`` preset."""
    if tests:
        return list(tests)
    return resolve_preset(preset or default)
