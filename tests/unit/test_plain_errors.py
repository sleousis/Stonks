"""A failed strategy is one plain sentence, and its raw error is kept apart
for admins (REQ-STRAT-XC-2, REQ-STRAT-SEC-8)."""

from __future__ import annotations

import pickle

import pytest

from stonks.app.errors import ConflictError, ValidationError
from stonks.app.plain_errors import plain_code_errors, strategy_failure
from stonks.app.ticks import STRATEGY_FAILED_MESSAGE, scope_summary
from stonks.sandbox import SandboxCallError, SandboxCrashed, SandboxTimeout
from stonks.sandbox.worker import _failure

PATH = "/srv/stonks/data/user_strategies/draft_1.py"


def test_a_raised_error_names_the_type_and_line_not_the_text():
    exc = SandboxCallError("ZeroDivisionError", f"bad {PATH}", line=12)
    failure = strategy_failure(exc, doing="scoring UP.US")
    assert failure.text == "Failed while scoring UP.US: ZeroDivisionError on line 12 of the code."
    assert PATH in failure.detail


def test_a_made_up_error_type_is_not_repeated():
    failure = strategy_failure(SandboxCallError(f"X {PATH}", "boom"))
    assert PATH not in failure.text
    assert "boom" not in failure.text


def test_a_stonks_check_speaks_for_itself():
    exc = SandboxCallError("ValueError", "a code strategy must define one class\n(found none)",
                           rule=True)  # fmt: skip
    text = strategy_failure(exc, doing="loading the code").text
    assert text == (
        "Failed while loading the code: a code strategy must define one class (found none)."
    )


@pytest.mark.parametrize(
    ("exc", "needle"),
    [
        (SandboxTimeout("raw"), "ran too long"),
        (SandboxCrashed("raw"), "memory or CPU"),
        (SandboxCallError("PermissionError", "raw", line=3), "sandbox does not allow"),
        (OSError(f"raw {PATH}"), "problem on our side"),
    ],
)
def test_every_kind_is_one_sentence_without_the_raw_text(exc, needle):
    failure = strategy_failure(exc)
    assert needle in failure.text
    assert "raw" not in failure.text
    assert "raw" in failure.detail


def test_secrets_never_reach_even_the_admin_text():
    assert "hunter2" not in strategy_failure(OSError("GET x?api_token=hunter2")).detail


def test_the_block_turns_sandbox_errors_into_service_errors():
    with pytest.raises(ValidationError) as info, plain_code_errors("running the backtest"):
        raise SandboxCallError("KeyError", PATH, line=4)
    assert PATH not in str(info.value)
    assert PATH in (info.value.admin_detail or "")
    with pytest.raises(ConflictError), plain_code_errors("x"):
        raise ConflictError("already plain")


def test_a_call_error_survives_a_process_boundary():
    back = pickle.loads(pickle.dumps(SandboxCallError("KeyError", "x", line=4, rule=True)))
    assert (back.error_type, back.message, back.line, back.rule) == ("KeyError", "x", 4, True)


def _raised(source: str, file: str = "user.py") -> dict:
    try:
        exec(compile(source, file, "exec"), {})
    except Exception as exc:
        return _failure(exc, file)
    raise AssertionError("nothing raised")


def test_the_worker_reports_the_users_line_and_who_raised():
    own = _raised("x = 1\nraise ValueError('mine')\n")
    assert (own["line"], own["rule"]) == (2, False)
    assert _raised("def broken(:\n")["line"] == 1
    check = _raised(
        "from stonks.core.params import ParameterSpec, validate_params\n"
        "validate_params({'nope': 1}, [])\n"
    )
    assert check["line"] == 2
    assert check["rule"] is True


def test_a_trader_reads_a_plain_sentence_for_a_failed_strategy_in_a_tick():
    summary = {
        "shadow": [{"strategy_id": "a", "error": f"OSError: {PATH}"}, {"strategy_id": "b"}],
        "shadow_error": f"OSError: {PATH}",
        "portfolio_id": "pf_mine",
    }
    assert scope_summary(summary, None) is summary
    for visible in ({"pf_mine"}, {"pf_other"}):
        shown = scope_summary(summary, visible)
        assert PATH not in str(shown)
        assert shown["shadow"][0]["error"] == STRATEGY_FAILED_MESSAGE
        assert "error" not in shown["shadow"][1]
    assert PATH in summary["shadow_error"]  # the stored summary is not changed
