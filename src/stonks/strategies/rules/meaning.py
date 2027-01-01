"""What a rule spec means, apart from how it is written (REQ-FLOW-HONEST-15).

Two specs mean the same when they trade the same: :func:`meaning_hash` leaves
out the name, the notes and the hypothesis, the ids of the indicators, the
order of indicators and conditions, and indicators nothing reads. So a copy,
a renamed strategy and one typed again from memory are the same strategy, and
the checks done on one count for all of them. A changed number is another
meaning: an idea retyped with one other number is not recognised.

The form is written out field by field. ``FIELDS`` names every field of the
spec's models, and a test compares it with the models, so a new field cannot
be forgotten. A field added later joins the form only when it differs from
its default, which keeps the hashes stored before it.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from stonks.strategies.rules.spec import (
    AllCondition,
    AnyCondition,
    CompareCondition,
    Condition,
    ConstantOperand,
    NotCondition,
    Operand,
    RuleSpec,
    validate_spec,
)

__all__ = [
    "FIELDS",
    "RuleInside",
    "meaning_form",
    "meaning_hash",
    "rule_inside",
    "shipped_meanings",
]

#: Every field of the spec's models, and whether the meaning reads it.
FIELDS: dict[str, dict[str, bool]] = {
    "RuleSpec": {
        "version": False,
        "name": False,
        "description": False,
        "hypothesis": False,
        "interval": True,
        "universe": True,
        "indicators": True,
        "entry": True,
        "exit": True,
        "exit_when_entry_false": True,
        "rank": True,
        "sizing": True,
        "risk": True,
        "tunables": True,
        "regime": True,
        "breadth": True,
        "schedule": True,
        "pair": True,
        # a record of what drew the rules, never read by a decision
        "blocks": False,
        "off": False,
    },
    "UniverseFilter": {"asset_classes": True, "tickers": True, "universe_id": True},
    "RankSpec": {"by": True, "order": True},
    "Sizing": {"max_positions": True, "top_k": True, "allocation": True, "own": True},
    "VolatilitySizing": {"cap": True, "kind": True, "swing": True, "period": True},
    "StopSizing": {"cap": True, "kind": True, "risk": True},
    "ScoreSizing": {"cap": True, "kind": True, "by": True},
    "PairRule": {"short": True},
    "RiskExits": {
        "stop_loss_pct": True,
        "take_profit_pct": True,
        "trailing_stop_vol_multiple": True,
        "trailing_stop_atr_multiple": True,
        "trailing_stop_period": True,
    },
    "Tunable": {"path": True, "low": True, "high": True},
    "RegimeGate": {"conditions": True, "k": True},
    "BreadthGate": {"condition": True, "at_least": True},
}

#: Two names of one indicator.
_SAME_KIND = {"trailing_return": "roc"}
#: ``a > b`` is ``b < a``, and a cross one way is a cross the other way.
_MIRROR = {">": "<", ">=": "<=", "crosses_below": "crosses_above"}
#: Nested wrappers looked through before giving up.
_MAX_WRAPS = 8


def meaning_form(spec: Any) -> dict[str, Any]:
    """The plain JSON form of what ``spec`` does (raises ``RuleSpecError``
    for a spec that is not valid)."""
    rule: RuleSpec = validate_spec(spec)
    defined = _defined(rule)
    sizing, risk = rule.sizing, rule.risk
    # at most that many slots are free, so a larger pick changes nothing
    top_k = sizing.top_k if (sizing.top_k or sizing.max_positions) < sizing.max_positions else None
    form: dict[str, Any] = {
        "interval": rule.interval,
        "classes": sorted(set(rule.universe.asset_classes)),
        "tickers": None if rule.universe.tickers is None else sorted(set(rule.universe.tickers)),
        "entry": _condition(rule.entry, defined),
        "exit": None if rule.exit is None else _condition(rule.exit, defined),
        "exit_when_entry_false": rule.exit_when_entry_false,
        "rank": [defined[rule.rank.by], rule.rank.order],
        "sizing": [sizing.max_positions, top_k, float(sizing.allocation)],
        "stops": [
            _number(risk.stop_loss_pct),
            _number(risk.take_profit_pct),
            _number(risk.trailing_stop_vol_multiple),
            _number(risk.trailing_stop_atr_multiple),
            risk.trailing_stop_period if risk.has_trailing_stop else None,
        ],
    }
    # Later fields join only when set, so the hashes stored before them hold.
    if rule.regime is not None:
        form["regime"] = [
            rule.regime.k,
            sorted(json.dumps(c, sort_keys=True) for c in rule.regime.conditions),
        ]
    if rule.universe.universe_id is not None:
        form["universe_id"] = rule.universe.universe_id
    if rule.breadth is not None:
        form["breadth"] = [
            _condition(rule.breadth.condition, defined),
            float(rule.breadth.at_least),
        ]
    # every bar of daily rules is a day already
    if rule.schedule is not None and (rule.schedule, rule.interval) != ("day", "1d"):
        form["schedule"] = rule.schedule
    if sizing.own is not None:
        own = sizing.own.model_dump(mode="json")
        if "by" in own:
            own["by"] = defined[own["by"]]
        form["own_sizing"] = {k: float(v) if isinstance(v, int) else v for k, v in own.items()}
    if rule.pair is not None:
        form["pair"] = rule.pair.model_dump(mode="json")
    if rule.tunables:
        form["tunables"] = sorted(
            [_tunable_place(rule, t.path), float(t.low), float(t.high)] for t in rule.tunables
        )
    return form


def meaning_hash(spec: Any) -> str:
    """A short stable hash of :func:`meaning_form`."""
    return _digest(meaning_form(spec))


def _digest(form: Any) -> str:
    text = json.dumps(form, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()[:32]


def _number(value: float | None) -> float | None:
    return None if value is None else float(value)


def _tunable_place(rule: RuleSpec, path: str) -> str:
    """What a tunable tunes, apart from the order of the indicators: an
    indicator's period is named by the indicator, not by its place."""
    head, dot, rest = path.partition("].")
    if head.startswith("indicators[") and dot:
        index = int(head.removeprefix("indicators["))
        indicator = _defined(rule)[rule.indicators[index].id]
        return json.dumps([indicator, rest], sort_keys=True)
    return path


def _defined(rule: RuleSpec) -> dict[str, Any]:
    """Every indicator by id, a score naming what it scores by its meaning."""
    out = {i.id: _indicator(i) for i in rule.indicators}
    for score in rule.scores:
        out[score.id] = {**out[score.id], "of": out[score.of]}
    return out


def _indicator(indicator: Any) -> dict[str, Any]:
    body = indicator.model_dump(mode="json", exclude={"id"})
    body["kind"] = _SAME_KIND.get(body["kind"], body["kind"])
    return body


def _operand(operand: Operand, defined: Mapping[str, Any]) -> Any:
    if isinstance(operand, ConstantOperand):
        return float(operand.value) + 0.0  # -0.0 is 0.0
    return defined[operand.id]


def _condition(node: Condition, defined: Mapping[str, Any]) -> Any:
    if isinstance(node, CompareCondition):
        left, right = _operand(node.left, defined), _operand(node.right, defined)
        op: str = node.op
        if op in _MIRROR:
            left, op, right = right, _MIRROR[op], left
        return [op, left, right]
    if isinstance(node, NotCondition):
        inner = node.condition
        if isinstance(inner, NotCondition):
            return _condition(inner.condition, defined)
        return ["not", _condition(inner, defined)]
    assert isinstance(node, AllCondition | AnyCondition)
    parts: dict[str, Any] = {}
    for child in node.conditions:
        form = _condition(child, defined)
        # "all" inside "all" is one list
        for item in form[1] if form[0] == node.type else [form]:
            parts[json.dumps(item, sort_keys=True)] = item
    ordered = [parts[key] for key in sorted(parts)]
    return ordered[0] if len(ordered) == 1 else [node.type, ordered]


@lru_cache(maxsize=1)
def shipped_meanings() -> frozenset[str]:
    """The meanings of the templates Stonks ships: two people's work from
    the same template, or one person's two, is not a copy of each other."""
    from stonks.strategies.rule_based import RuleStrategy
    from stonks.strategies.rules.templates import TEMPLATES

    specs = [t.spec for t in TEMPLATES.values()]
    return frozenset(meaning_hash(s) for s in [*specs, RuleStrategy.default_spec])


@dataclass(frozen=True)
class RuleInside:
    """The rule spec a strategy trades, and what is wrapped around it."""

    spec: dict[str, Any]
    meaning: str
    #: ``""`` for the bare rule, else a hash of the wrappers and their
    #: settings: the same rule with a trailing stop is another test, not
    #: another strategy.
    wrapped: str = ""


def rule_inside(strategy: Any, params: Mapping[str, Any] | None = None) -> RuleInside | None:
    """The rule inside ``strategy`` (a class or an instance) built with
    ``params``, looking through wrappers, or ``None`` when it trades no valid
    rule spec."""
    from stonks.strategies._wrapping import resolve_inner_strategy_class
    from stonks.strategies.rule_based import RuleStrategy

    cls = strategy if isinstance(strategy, type) else type(strategy)
    given = dict(params or {})
    if not isinstance(strategy, type):
        given = {**dict(getattr(strategy, "params", None) or {}), **given}
    around: list[Any] = []
    for _ in range(_MAX_WRAPS):
        if issubclass(cls, RuleStrategy):
            try:
                rule = validate_spec(given.get("spec") or cls.default_spec)
            except ValueError:
                return None
            return RuleInside(
                spec=rule.model_dump(mode="json"),
                meaning=meaning_hash(rule),
                wrapped=_digest(around) if around else "",
            )
        declared = getattr(cls, "parameter_spec", None)
        if not callable(declared):
            return None
        settings = {s.name: s.default for s in cls.parameter_spec()} | given
        path = settings.pop("inner_class_path", None)
        if not path:
            return None
        inner = settings.pop("inner_params", None) or {}
        around.append([f"{cls.__module__}:{cls.__name__}", json.loads(_text(settings))])
        try:
            cls, given = resolve_inner_strategy_class(path), dict(inner)
        except ValueError:
            return None
    return None


def _text(settings: Mapping[str, Any]) -> str:
    return json.dumps(settings, sort_keys=True, default=str)
