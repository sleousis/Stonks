"""Risk settings outside their range are refused at load (REQ-PORT-RULE-22).

Every numeric limit of ``RiskPolicy`` and of each rule's settings refuses a
negative value, every weight cap refuses more than 1, and every drawdown
level refuses zero. The error names the key and the range.
"""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import BaseModel, ValidationError

from stonks.config import RiskPolicy
from stonks.production.rules.settings import RuleSettings

#: Fields where a negative value is a real setting, with why.
SIGNED = {
    # net exposure of a long/short book may be short of flat
    ("net_exposure", "min_net"),
    ("net_exposure", "max_net"),
}


def _numeric_fields() -> list[tuple[str, str, type[BaseModel]]]:
    out: list[tuple[str, str, type[BaseModel]]] = []
    for rule, info in RuleSettings.model_fields.items():
        model = info.annotation
        assert isinstance(model, type) and issubclass(model, BaseModel)
        for name, field in model.model_fields.items():
            text = str(field.annotation)
            if ("float" in text or "int" in text) and "tuple" not in text and "dict" not in text:
                out.append((rule, name, model))
    for name, field in RiskPolicy.model_fields.items():
        text = str(field.annotation)
        if ("float" in text or "int" in text) and "dict" not in text:
            out.append(("", name, RiskPolicy))
    return out


FIELDS = _numeric_fields()


def _policy(rule: str, name: str, value: Any) -> RiskPolicy:
    if not rule:
        return RiskPolicy.model_validate({name: value})
    return RiskPolicy.model_validate({"rules": {rule: {name: value}}})


def test_the_scan_sees_the_limits():
    assert len(FIELDS) > 60


@pytest.mark.parametrize(
    ("rule", "name"),
    [(r, n) for r, n, _ in FIELDS if (r, n) not in SIGNED],
    ids=lambda v: v,
)
def test_a_negative_limit_is_refused_naming_the_key_and_range(rule, name):
    with pytest.raises(ValidationError) as err:
        _policy(rule, name, -1)
    text = str(err.value)
    assert name in text and (rule in text)
    assert "greater than" in text or "must be" in text


@pytest.mark.parametrize(
    ("rule", "name"),
    [(r, n) for r, n, _ in FIELDS if "weight" in n and "max" in n],
    ids=lambda v: v,
)
def test_a_weight_cap_above_one_is_refused(rule, name):
    with pytest.raises(ValidationError) as err:
        _policy(rule, name, 1.5)
    assert name in str(err.value) and "less than or equal to 1" in str(err.value)


@pytest.mark.parametrize(
    ("rule", "settings"),
    [
        ("circuit_breaker", {"max_drawdown_halt": 0.0}),
        ("circuit_breaker", {"max_day_loss": 0.0}),
        ("drawdown_scaling", {"schedule": [[0.0, 0.5]]}),
        ("intraday_drawdown", {"schedule": [[0.0, 0.5]]}),
        ("intraday_loss_limit", {"max_loss": 0.0}),
    ],
)
def test_a_drawdown_level_at_or_below_zero_is_refused(rule, settings):
    with pytest.raises(ValidationError) as err:
        RiskPolicy.model_validate({"rules": {rule: settings}})
    assert rule in str(err.value)
