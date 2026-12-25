"""REQ-LAB-TUNE-9: a lab run warns when its strategy tunes more free
parameters than ``[lab] free_params_limit`` (default 5), because each extra
one raises the risk of overfitting (P4)."""

from __future__ import annotations

from stonks.config import Settings
from stonks.core.params import ParameterSpec
from stonks.strategies.examples.buy_and_hold import BuyAndHold
from tests.unit.test_lab_run_guards import _ds, _Passes, _runner


class _Many(BuyAndHold):
    """Buy and hold with six knobs to tune."""

    @classmethod
    def parameter_spec(cls):
        knobs = [
            ParameterSpec(name=f"k{i}", kind="float", default=0.5, bounds=(0.0, 1.0))
            for i in range(6)
        ]
        return [*super().parameter_spec(), *knobs]


def _limited(n: int) -> Settings:
    return Settings.model_validate({"lab": {"free_params_limit": n}})


def _free(result):
    issues = result.preflight.issues if result.preflight is not None else []
    return [i for i in issues if i.code == "many_free_params"]


def test_the_free_params_limit_defaults_to_five():
    assert Settings().lab.free_params_limit == 5


def test_a_strategy_tuning_more_than_the_limit_warns_on_the_result():
    result = _runner([_Passes()], settings=_limited(5)).run(_Many, _ds())
    (issue,) = _free(result)
    assert issue.severity == "warning"
    assert issue.details == {"free_params": 6, "limit": 5}
    assert "6 settings" in issue.message and "overfit" in issue.message
    assert result.manifest["preflight"]["issues"][-1]["code"] == "many_free_params"


def test_pinned_params_do_not_count():
    result = _runner([_Passes()], settings=_limited(5)).run(
        _Many, _ds(), fixed_params={"k0": 0.1, "k1": 0.2}
    )
    assert not _free(result)


def test_it_stays_a_warning_with_the_strict_preflight():
    """It is about the strategy, not the data: the run goes on."""
    result = _runner([_Passes()], settings=_limited(5), strict_preflight=True).run(_Many, _ds())
    (issue,) = _free(result)
    assert issue.severity == "warning"
    assert result.verdict == "pass"


def test_zero_turns_the_warning_off():
    assert not _free(_runner([_Passes()], settings=_limited(0)).run(_Many, _ds()))


def test_a_strategy_within_the_limit_does_not_warn():
    assert not _free(_runner([_Passes()], settings=_limited(5)).run(BuyAndHold, _ds()))
