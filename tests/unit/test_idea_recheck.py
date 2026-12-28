"""The monthly check of the built-in ideas (REQ-LEAD-IDEA-3).

Each built-in idea with a stored result is run again every month on
current data: the same length of window, ending before the lockbox. The
entry shows the date, and a result that moved by more than the verify
tolerance says what changed in words."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, date, datetime
from types import SimpleNamespace

import pytest

from stonks.ideas import IdeaResult, IdeaTest, builtin_ideas
from stonks.ideas.recheck import (
    IdeaCheck,
    compare,
    is_due,
    latest_checks,
    recheck_window,
    record_check,
)


def _result(idea_id: str = "hold_the_market", **tests: tuple[bool, float]) -> IdeaResult:
    idea = next(i for i in builtin_ideas() if i.id == idea_id)
    return IdeaResult(
        idea_id=idea.id,
        strategy=idea.strategy,
        params=dict(idea.params),
        preset="promotion",
        cost_model="realistic",
        start=date(2015, 1, 1),
        end=date(2024, 12, 31),
        tests=[IdeaTest(test_id=t, passed=p, metrics={"sharpe": v}) for t, (p, v) in tests.items()],
        verdict=None,
        run_id="run_1",
        run_at=datetime(2025, 1, 2, tzinfo=UTC),
    )


# -- the window ----------------------------------------------------------------


def test_the_window_keeps_its_length_and_ends_yesterday_without_a_lockbox():
    stored = _result(walk_forward=(True, 1.0))
    start, end = recheck_window(stored, today=date(2026, 12, 22), lockbox_start=None)
    assert end == date(2026, 12, 21)
    assert end - start == stored.end - stored.start


def test_the_window_ends_before_the_lockbox():
    stored = _result(walk_forward=(True, 1.0))
    start, end = recheck_window(stored, today=date(2026, 12, 22), lockbox_start=date(2025, 12, 22))
    assert end == date(2025, 12, 21)
    assert end - start == stored.end - stored.start


# -- when an idea is due -------------------------------------------------------


def test_an_idea_never_checked_again_is_due():
    assert is_due(None, date(2026, 12, 22), every_days=30)


def test_an_idea_is_due_a_month_after_its_last_check():
    today = date(2026, 12, 22)
    assert not is_due(date(2026, 11, 23), today, every_days=30)
    assert is_due(date(2026, 11, 22), today, every_days=30)


# -- what changed --------------------------------------------------------------


def test_nothing_moved_within_the_tolerance():
    stored = _result(walk_forward=(True, 1.00), monte_carlo=(True, 0.5))
    current = _result(walk_forward=(True, 1.04), monte_carlo=(True, 0.47))
    assert compare(stored, current, tolerance=0.05) == []


def test_a_figure_that_moved_beyond_the_tolerance_is_named_with_both_values():
    stored = _result(walk_forward=(True, 1.00))
    current = _result(walk_forward=(True, 0.80))
    changes = compare(stored, current, tolerance=0.05)
    assert len(changes) == 1
    assert "sharpe" in changes[0] and "1.00" in changes[0] and "0.80" in changes[0]


def test_a_count_or_an_amount_of_money_is_not_a_result():
    """Each check adds a trial and a month of bars, so these move every time.
    An entry that always says it moved says nothing."""

    def result(**metrics: float) -> IdeaResult:
        test = IdeaTest(test_id="deflated_sharpe", passed=True, metrics=metrics)
        return _result(deflated_sharpe=(True, 1.0)).model_copy(update={"tests": [test]})

    stored = result(
        dsr=0.97, sharpe_oos=1.00, n_trials=4, n_bars=2516, total_pnl=812.5, kurtosis=8.1,
        sharpe_se=0.30, fold2_max_drawdown_oos=-0.10,
    )  # fmt: skip
    current = result(
        dsr=0.96, sharpe_oos=1.02, n_trials=5, n_bars=2537, total_pnl=954.0, kurtosis=8.6,
        sharpe_se=0.36, fold2_max_drawdown_oos=-0.22,
    )  # fmt: skip
    assert compare(stored, current, tolerance=0.05) == []
    [change] = compare(stored, result(dsr=0.61, n_trials=5), tolerance=0.05)
    assert "dsr" in change and "0.97" in change and "0.61" in change


def test_a_test_that_now_fails_and_the_standing_that_fell_are_said_in_words():
    stored = _result(walk_forward=(True, 1.0), monte_carlo=(True, 0.5))
    current = _result(walk_forward=(True, 1.0), monte_carlo=(False, 0.5))
    changes = compare(stored, current, tolerance=0.05)
    assert changes[0] == "It held up before and did not hold up now."
    assert any("now fails" in c for c in changes)


def test_a_test_that_now_passes_is_said_too():
    stored = _result(walk_forward=(False, 1.0))
    current = _result(walk_forward=(True, 1.0))
    changes = compare(stored, current, tolerance=0.05)
    assert changes[0] == "It did not hold up before and held up now."
    assert any("now passes" in c for c in changes)


# -- the store -----------------------------------------------------------------


def test_the_newest_check_of_each_idea_is_what_its_entry_shows(state):
    first = IdeaCheck(
        idea_id="hold_the_market",
        checked_at=datetime(2026, 11, 1, tzinfo=UTC),
        state="held_up",
        tolerance=0.05,
    )
    second = replace(
        first,
        checked_at=datetime(2026, 12, 1, tzinfo=UTC),
        state="did_not_hold_up",
        moved=True,
        changes=["It held up before and did not hold up now."],
        window_start=date(2016, 1, 1),
        window_end=date(2025, 11, 30),
        run_id="run_2",
    )
    record_check(state, first)
    record_check(state, second)
    latest = latest_checks(state)
    assert latest["hold_the_market"] == second
    assert latest["hold_the_market"].checked_on == date(2026, 12, 1)


# -- the service ---------------------------------------------------------------


@pytest.fixture
def service(state):
    from stonks.app.ideas_recheck import IdeasRecheckService
    from stonks.config import Settings

    settings = Settings()
    settings.lab.lockbox.months = 0

    @contextmanager
    def _state():
        yield state

    @contextmanager
    def _lake():
        yield object()

    context = SimpleNamespace(settings=settings, state=_state, lake=_lake)
    runs: list[tuple[str, date, date]] = []
    stored = {"hold_the_market": _result(walk_forward=(True, 1.0))}

    def run_idea(idea, start, end, lake, state):
        runs.append((idea.id, start, end))
        if idea.id == "broken":
            raise RuntimeError("no bars")
        return _result(idea.id, walk_forward=(True, 0.5))

    svc = IdeasRecheckService(
        context,
        run_idea=run_idea,
        results=lambda: stored,
        today=lambda: date(2026, 12, 22),
    )
    return svc, runs, stored


def test_a_due_idea_is_run_again_on_current_data_and_its_change_stored(service, state):
    from stonks.app.ideas_recheck import RecheckRequest

    svc, runs, _ = service
    view = svc.recheck(RecheckRequest())
    assert runs == [("hold_the_market", date(2016, 12, 21), date(2026, 12, 21))]
    assert view.checked == ["hold_the_market"]
    assert view.moved == ["hold_the_market"]
    check = latest_checks(state)["hold_the_market"]
    assert check.checked_on == date(2026, 12, 22)
    assert check.moved and "sharpe" in check.changes[0]


def test_an_idea_checked_this_month_is_not_run_again(service):
    from stonks.app.ideas_recheck import RecheckRequest

    svc, runs, _ = service
    svc.recheck(RecheckRequest())
    again = svc.recheck(RecheckRequest())
    assert len(runs) == 1
    assert again.checked == [] and again.not_due == 1


def test_an_idea_with_no_stored_result_is_not_run(service):
    from stonks.app.ideas_recheck import RecheckRequest

    svc, runs, stored = service
    stored.clear()
    view = svc.recheck(RecheckRequest())
    assert runs == [] and view.checked == [] and view.no_result >= 1


def test_one_idea_that_cannot_run_is_recorded_and_the_rest_go_on(service, state):
    from stonks.app.ideas_recheck import RecheckRequest

    svc, runs, stored = service
    stored["dual_momentum"] = _result("dual_momentum", walk_forward=(True, 0.5))
    svc._run_idea_fn = _failing_for("dual_momentum", svc._run_idea_fn)
    view = svc.recheck(RecheckRequest())
    assert view.failed == ["dual_momentum"]
    assert "hold_the_market" in view.checked
    failed = latest_checks(state)["dual_momentum"]
    assert failed.error and failed.state == "held_up"  # the stored standing stays


def _failing_for(idea_id, inner):
    def run(idea, start, end, lake, state):
        if idea.id == idea_id:
            raise RuntimeError("no bars")
        return inner(idea, start, end, lake, state)

    return run


def test_one_run_checks_at_most_its_limit_the_longest_unchecked_first(service, state):
    from stonks.app.ideas_recheck import RecheckRequest

    svc, runs, stored = service
    for idea_id in ("dual_momentum", "six_month_winners"):
        stored[idea_id] = _result(idea_id, walk_forward=(True, 0.5))
    record_check(
        state,
        IdeaCheck(
            idea_id="hold_the_market",
            checked_at=datetime(2026, 10, 1, tzinfo=UTC),
            state="held_up",
            tolerance=0.05,
        ),
    )
    view = svc.recheck(RecheckRequest(limit=2))
    assert [r[0] for r in runs] == ["six_month_winners", "dual_momentum"]
    assert view.left_for_next_run == 1


def test_the_job_outcome_is_skipped_when_nothing_is_due_and_failed_only_when_nothing_ran():
    from stonks.scheduling.jobs import recheck_outcome

    assert recheck_outcome({"checked": [], "not_due": 3}).detail["reason"] == "nothing_due"
    assert recheck_outcome({"checked": [], "no_result": 3}).detail["reason"] == (
        "no_stored_results"
    )
    assert recheck_outcome({"checked": [], "failed": ["a"]}).status == "failed"
    assert recheck_outcome({"checked": ["b"], "failed": ["a"]}).status == "succeeded"
    assert recheck_outcome({"checked": ["b"], "moved": ["b"]}, "job_1").detail["job_id"] == "job_1"


def test_the_list_shows_the_date_of_the_last_check_and_what_moved(monkeypatch):
    from typer.testing import CliRunner

    from stonks import cli_ideas

    check = IdeaCheck(
        idea_id="hold_the_market",
        checked_at=datetime(2026, 12, 20, tzinfo=UTC),
        state="held_up",
        tolerance=0.05,
        moved=True,
        changes=["Walk-forward test: sharpe moved from 1.00 to 0.80."],
    )
    monkeypatch.setattr(cli_ideas, "_latest_checks", lambda: {"hold_the_market": check})
    out = CliRunner().invoke(cli_ideas.app, ["list"]).output
    assert "checked again 2026-12-20, it moved:" in out
    assert "Walk-forward test: sharpe moved from 1.00 to 0.80." in out
