"""Built-in ideas with their stored results (REQ-LEAD-IDEA-1, -2).

The catalogue ships at least 24 ideas from at least 6 families, each with a
hypothesis, a named source and the market in which it fails. Each idea's
stored result is the full robustness preset at real costs. An idea that did
not hold up stays listed with its failed tests in words, and the build check
refuses a stored result that hides a failed test."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime

import pytest

from stonks.ideas import (
    IDEA_PRESET,
    Idea,
    IdeaResult,
    IdeaTest,
    builtin_ideas,
    check_ideas,
    idea_request,
    load_results,
    result_from_view,
    save_result,
    standing,
)
from stonks.lab.catalog import strategy_catalog
from stonks.lab.survival.registry import SUITE_PRESETS
from stonks.strategies.base import strategy_metadata

# -- the catalogue -----------------------------------------------------------


def test_the_catalogue_has_24_ideas_from_6_families():
    ideas = builtin_ideas()
    assert len(ideas) >= 24
    assert len({i.family for i in ideas}) >= 6
    assert len({i.id for i in ideas}) == len(ideas)


@pytest.mark.parametrize("idea", builtin_ideas(), ids=lambda i: i.id)
def test_each_idea_says_why_where_from_and_where_it_fails(idea: Idea):
    assert idea.title.strip()
    assert len(idea.hypothesis) >= 40
    assert idea.source.strip()
    assert idea.fails_in.strip()
    assert bool(idea.tickers) != bool(idea.universe_id)  # exactly one


@pytest.mark.parametrize("idea", builtin_ideas(), ids=lambda i: i.id)
def test_each_idea_builds_its_strategy_for_its_market(idea: Idea):
    cls = strategy_catalog()[idea.strategy]
    instance = cls(dict(idea.params))  # the params are valid for the strategy
    assert "equity" in strategy_metadata(instance).applicable_asset_classes
    assert idea.family == strategy_metadata(cls).alpha_family


def test_a_lab_request_runs_the_full_preset_at_real_costs():
    idea = builtin_ideas()[0]
    request = idea_request(idea, start=date(2015, 1, 1), end=date(2024, 12, 31))
    assert request.preset == IDEA_PRESET == "promotion"
    assert request.cost_model not in (None, "zero")
    assert request.register_strategy is False and request.register_if_passes is False
    assert request.hypothesis == idea.hypothesis


# -- standing ------------------------------------------------------------------


def _full(*changed: IdeaTest) -> list[IdeaTest]:
    """Every test of the preset, passed, with ``changed`` in place."""
    by_id = {t.test_id: t for t in changed}
    return [by_id.get(t, IdeaTest(test_id=t, passed=True)) for t in SUITE_PRESETS[IDEA_PRESET]]


def _result(idea: Idea, tests: list[IdeaTest] | None = None, **over) -> IdeaResult:
    tests = _full() if tests is None else tests
    base = {
        "idea_id": idea.id,
        "strategy": idea.strategy,
        "params": dict(idea.params),
        "preset": IDEA_PRESET,
        "cost_model": "realistic",
        "start": date(2015, 1, 1),
        "end": date(2024, 12, 31),
        "tests": tests,
        "run_id": "run_1",
        "run_at": datetime(2026, 12, 15, tzinfo=UTC),
    }
    base.update(over)
    return IdeaResult(**base)


FAIL_WF = IdeaTest(test_id="walk_forward", passed=False)
FAIL_PBO = IdeaTest(test_id="pbo", passed=False)
NOT_NEEDED = IdeaTest(test_id="pbo", passed=True, not_needed=True)


def test_an_idea_with_no_result_says_so():
    s = standing(builtin_ideas()[0], None)
    assert s.state == "no_result" and s.words == "No result yet" and not s.failed


def test_an_idea_that_passed_every_test_held_up():
    idea = builtin_ideas()[0]
    s = standing(idea, _result(idea, _full(NOT_NEEDED)))
    assert s.state == "held_up" and s.words == "Held up" and not s.failed


def test_a_failed_idea_names_its_failed_tests_in_words():
    idea = builtin_ideas()[0]
    s = standing(idea, _result(idea, _full(FAIL_WF, FAIL_PBO)))
    assert s.state == "did_not_hold_up"
    assert s.words == "Did not hold up"
    assert s.failed == ["Walk-forward test", "Overfitting probability test"]


def test_a_result_with_no_judging_test_did_not_hold_up():
    idea = builtin_ideas()[0]
    assert standing(idea, _result(idea, [NOT_NEEDED])).state == "did_not_hold_up"


# -- the build check -----------------------------------------------------------


def test_the_shipped_results_pass_the_build_check():
    """The build check in the normal run: no hidden failure, no stale or
    stray result. A missing result is a warning until the first full run."""
    report = check_ideas(builtin_ideas(), load_results())
    assert not report.errors, report.errors


def test_a_missing_result_fails_the_strict_check():
    ideas = builtin_ideas()[:2]
    report = check_ideas(ideas, {}, strict=True)
    assert {e.idea_id for e in report.errors} == {i.id for i in ideas}
    assert all(e.code == "no_result" for e in report.errors)
    assert not check_ideas(ideas, {}).errors  # a warning by default
    assert len(check_ideas(ideas, {}).warnings) == 2


def test_a_result_that_hides_a_failed_test_fails_the_check():
    idea = builtin_ideas()[0]
    hidden = _result(idea, _full(FAIL_WF), verdict="pass")
    report = check_ideas([idea], {idea.id: hidden})
    assert [e.code for e in report.errors] == ["hides_a_failure"]


def test_a_result_of_another_preset_fails_the_check():
    idea = builtin_ideas()[0]
    report = check_ideas([idea], {idea.id: _result(idea, preset="quick")})
    assert "not_the_full_preset" in [e.code for e in report.errors]


def test_a_result_that_drops_a_test_of_the_preset_fails_the_check():
    idea = builtin_ideas()[0]
    report = check_ideas([idea], {idea.id: _result(idea, _full()[1:])})
    assert [e.code for e in report.errors] == ["not_the_full_preset"]


def test_a_full_passing_result_is_clean():
    idea = builtin_ideas()[0]
    report = check_ideas([idea], {idea.id: _result(idea)}, strict=True)
    assert not report.errors and not report.warnings


def test_a_result_at_zero_costs_fails_the_check():
    idea = builtin_ideas()[0]
    report = check_ideas([idea], {idea.id: _result(idea, cost_model="zero")})
    assert "zero_costs" in [e.code for e in report.errors]


def test_a_result_of_other_params_is_stale():
    idea = builtin_ideas()[0]
    stale = _result(idea, params={**idea.params, "x": 1})
    assert "stale" in [e.code for e in check_ideas([idea], {idea.id: stale}).errors]


def test_a_result_for_an_unknown_idea_fails_the_check():
    idea = builtin_ideas()[0]
    stray = _result(idea, idea_id="gone")
    assert "unknown_idea" in [e.code for e in check_ideas([idea], {"gone": stray}).errors]


def test_a_result_with_no_tests_fails_the_check():
    idea = builtin_ideas()[0]
    assert "no_tests" in [e.code for e in check_ideas([idea], {idea.id: _result(idea, [])}).errors]


# -- storing a run -------------------------------------------------------------


def test_a_lab_run_becomes_a_stored_result(tmp_path):
    from stonks.app.lab import LabRunView
    from stonks.app.strategies import SurvivalReportView

    idea = builtin_ideas()[0]
    view = LabRunView(
        class_path="x:Y",
        best_params={},
        best_score=0.5,
        verdict="fail",
        survival_reports=[
            SurvivalReportView(test_id="oos", passed=True, metrics={}, notes=""),
            SurvivalReportView(test_id="walk_forward", passed=False, metrics={}, notes=""),
        ],
        registered_strategy_id=None,
        start=date(2015, 1, 1),
        end=date(2024, 12, 31),
        run_id="run_9",
        n_trials_class=40,
    )
    result = result_from_view(idea, view, cost_model="realistic", git_sha="abc")
    assert result.verdict == "fail" and result.n_trials == 40
    assert [t.test_id for t in result.tests] == ["oos", "walk_forward"]
    path = save_result(result, tmp_path)
    assert path.name == f"{idea.id}.json"
    assert load_results(tmp_path) == {idea.id: result}
    assert standing(idea, result).failed == ["Walk-forward test"]


# -- the shell -----------------------------------------------------------------


def test_the_list_shows_each_idea_with_its_standing(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from stonks import cli_ideas

    idea = builtin_ideas()[0]
    save_result(_result(idea, _full(FAIL_WF), verdict="fail"), tmp_path)
    monkeypatch.setattr(cli_ideas, "load_results", lambda: load_results(tmp_path))
    out = CliRunner().invoke(cli_ideas.app, ["list"]).output
    assert f"{idea.id} [{idea.family}] {idea.title}: Did not hold up (checked 2026-12-15)" in out
    assert "failed: Walk-forward test" in out
    assert "No result yet" in out  # the others stay listed
    assert f"fails in: {idea.fails_in}" in out
    rows = json.loads(CliRunner().invoke(cli_ideas.app, ["list", "--json"]).stdout)
    assert [r["id"] for r in rows] == [i.id for i in builtin_ideas()]
    assert (rows[0]["state"], rows[0]["failed"]) == ("did_not_hold_up", ["Walk-forward test"])
    assert (rows[0]["checked_on"], rows[1]["state"]) == ("2026-12-15", "no_result")


def test_the_check_tool_fails_on_a_hidden_failure(tmp_path, monkeypatch):
    from tools import ideas_check

    idea = builtin_ideas()[0]
    save_result(_result(idea, _full(FAIL_WF), verdict="pass"), tmp_path)
    monkeypatch.setattr(ideas_check, "load_results", lambda: load_results(tmp_path))
    assert ideas_check.main([]) == 1
    monkeypatch.setattr(ideas_check, "load_results", dict)
    assert ideas_check.main([]) == 0
    assert ideas_check.main(["--strict"]) == 1


class _Execution:
    def __init__(self, view):
        self._view = view

    def view(self):
        return self._view


def test_a_run_stores_one_result_per_idea_and_keeps_going(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from stonks import cli, cli_ideas
    from stonks.app import lab as app_lab
    from stonks.app.lab import LabRunView
    from stonks.app.strategies import SurvivalReportView
    from stonks.store import lake as store_lake

    ideas = list(builtin_ideas()[:2])
    seen: list[object] = []

    def fake_run(settings, cls, request, **kw):
        seen.append(request)
        if len(seen) == 2:
            raise RuntimeError("no bars")
        return _Execution(
            LabRunView(
                class_path="x:Y",
                best_params={},
                best_score=0.1,
                verdict="pass",
                survival_reports=[
                    SurvivalReportView(test_id=t, passed=True, metrics={}, notes="")
                    for t in SUITE_PRESETS[IDEA_PRESET]
                ],
                registered_strategy_id=None,
                start=request.start,
                end=request.end,
                run_id="run_1",
            )
        )

    class FakeLake:
        def __init__(self, path):
            self.closed = False

        def close(self):
            self.closed = True

    monkeypatch.setattr(app_lab, "execute_lab_run", fake_run)
    monkeypatch.setattr(store_lake, "DuckDBLake", FakeLake)
    monkeypatch.setattr(cli, "_cli_lockbox", lambda *a: None)
    monkeypatch.setattr(cli, "_parallel_settings", lambda *a: None)
    settings = SimpleNamespace(state=SimpleNamespace(path=tmp_path / "state.sqlite"))
    out = tmp_path / "results"
    with pytest.raises(Exception) as stopped:
        cli_ideas._run_ideas(settings, ideas, date(2015, 1, 1), date(2024, 12, 31), tmp_path, out)
    assert getattr(stopped.value, "exit_code", None) == 1  # one idea did not run
    assert [r.preset for r in seen] == [IDEA_PRESET, IDEA_PRESET]
    stored = load_results(out)
    assert list(stored) == [ideas[0].id]
    assert not check_ideas(ideas[:1], stored, strict=True).errors


def test_a_run_refuses_a_lake_the_app_holds(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from stonks import cli, cli_ideas
    from stonks.store import lake as store_lake

    def locked(path):
        raise store_lake.LakeLocked(path)

    monkeypatch.setattr(store_lake, "DuckDBLake", locked)
    monkeypatch.setattr(cli, "_cli_lockbox", lambda *a: None)
    settings = SimpleNamespace(state=SimpleNamespace(path=tmp_path / "state.sqlite"))
    with pytest.raises(Exception) as stopped:
        cli_ideas._run_ideas(
            settings,
            list(builtin_ideas()[:1]),
            date(2015, 1, 1),
            date(2024, 1, 1),
            tmp_path,
            tmp_path,
        )
    assert getattr(stopped.value, "exit_code", None) == 2
