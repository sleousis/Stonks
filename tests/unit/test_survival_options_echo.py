"""REQ-LAB-SURV-16: each survival report carries the threshold and options
its test really ran with, so a reader sees a lowered bar."""

from __future__ import annotations

import json

import pytest
from pydantic import BaseModel

from stonks.core.protocols import SurvivalReport
from stonks.lab.survival.base import SurvivalSuite
from stonks.lab.survival.registry import (
    build_survival_test,
    options_model,
    survival_test_names,
)


class _ModelTest:
    id = "model_test"

    class Options(BaseModel):
        max_p_value: float = 0.05
        n_permutations: int = 100

    def __init__(self, max_p_value: float = 0.05, n_permutations: int = 100) -> None:
        self.max_p_value = max_p_value

    def run(self, strategy, context) -> SurvivalReport:
        return SurvivalReport(self.id, passed=True, metrics={"p_value": 0.09})


class _KwargTest:
    id = "kwarg_test"

    def __init__(self, min_sharpe: float = 0.5, mode: str = "sharpe", tuning=None) -> None:
        self.min_sharpe = min_sharpe

    def run(self, strategy, context) -> SurvivalReport:
        return SurvivalReport(self.id, passed=True, metrics={"sharpe": 0.3})


class _OwnOptionsTest(_KwargTest):
    id = "own_options"

    def run(self, strategy, context) -> SurvivalReport:
        return SurvivalReport(self.id, passed=True, metrics={}, options={"min_sharpe": -1.0})


_CATALOG = {"model_test": _ModelTest, "kwarg_test": _KwargTest, "own_options": _OwnOptionsTest}


def _run(name: str, options: dict) -> SurvivalReport:
    test = build_survival_test(name, options, tests=_CATALOG)
    (report,) = SurvivalSuite([test]).run(strategy=None, context=None)
    return report


def test_a_lowered_threshold_shows_in_the_report():
    report = _run("model_test", {"max_p_value": 0.1})
    assert report.options == {"max_p_value": 0.1, "n_permutations": 100}


def test_defaults_of_a_keyword_test_show_too_but_not_lab_built_objects():
    report = _run("kwarg_test", {"min_sharpe": 0.2})
    assert report.options == {"min_sharpe": 0.2, "mode": "sharpe"}


def test_a_test_that_reports_its_own_options_keeps_them():
    report = _run("own_options", {"min_sharpe": 0.2})
    assert report.options == {"min_sharpe": -1.0}


def test_a_report_without_options_still_builds():
    assert SurvivalReport("x", passed=True, metrics={}).options == {}


@pytest.mark.parametrize("name", survival_test_names())
def test_every_registered_test_records_its_options(name):
    """Every built-in test, built with its defaults, records options that
    cover its option fields and serialize to JSON."""
    model = options_model(name)
    required = [f for f, info in model.model_fields.items() if info.is_required()]
    if required:
        pytest.skip(f"{name} needs {required}")
    test = build_survival_test(name)
    used = test.used_options  # type: ignore[attr-defined]
    json.dumps(used)
    assert set(model.model_fields) - {"tuning", "config"} <= set(used)
