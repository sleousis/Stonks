"""The eval gate (CHAT-OBS-8, CHAT-PERF-1): the prompt version and the
default model change only with a recorded eval that is not worse."""

from __future__ import annotations

import json
from itertools import pairwise

from stonks.assistant.eval_gate import (
    RETIRED_CASES,
    baseline_allows,
    eval_candidates,
    eval_status,
    latest,
    load_baseline,
    missing_cases,
    newly_failing,
    worse,
)
from stonks.assistant.evals import (
    BASELINE_PATH,
    EvalOutcome,
    baseline_rates,
    record_baseline,
    suite_names,
)
from stonks.assistant.prompt import PROMPT_VERSION
from stonks.assistant.settings import AssistantConfig


def _latest(entries, **match):
    found = [e for e in entries if all(e.get(k) == v for k, v in match.items())]
    return max(found, key=lambda e: e["run_at"]) if found else None


def test_the_current_prompt_version_has_an_eval_no_worse_than_the_last():
    entries = load_baseline(BASELINE_PATH)
    mine = _latest(entries, prompt_version=PROMPT_VERSION, source="fake")
    assert mine is not None, "PROMPT_VERSION changed: run `stonks assistant eval --record`"
    older = [
        e
        for e in entries
        if e.get("source") == "fake"
        and e["prompt_version"] != PROMPT_VERSION
        and e["run_at"] < mine["run_at"]
    ]
    if older:
        prev = max(older, key=lambda e: e["run_at"])
        assert mine["pass_rate"] >= prev["pass_rate"]
        assert mine["tool_call_validity"] >= prev["tool_call_validity"]


def test_the_scripted_result_covers_every_case():
    """The stored result named no cases and held 15 while the set had 48."""
    mine = _latest(load_baseline(BASELINE_PATH), prompt_version=PROMPT_VERSION, source="fake")
    assert mine is not None
    new = sorted(set(suite_names()) - set(mine.get("case_names") or ()))
    assert not new, f"cases with no stored result: {new}. Run `stonks assistant eval --record`"


def test_no_case_disappears_from_the_set():
    """A case leaves only through RETIRED_CASES, so a reviewer sees it go."""
    stored = {n for e in load_baseline(BASELINE_PATH) for n in e.get("case_names") or ()}
    gone = sorted(stored - set(suite_names()) - RETIRED_CASES)
    assert not gone, f"cases missing from the eval set: {gone}"
    assert not set(suite_names()) & RETIRED_CASES


def test_every_real_result_holds_the_whole_set_it_was_run_on():
    for e in load_baseline(BASELINE_PATH):
        if e.get("source") == "live":
            assert e["cases"] == len(e["case_names"]) and set(e["failed"]) <= set(e["case_names"])


def test_the_default_model_scores_no_lower_than_its_last_result():
    runs = _runs(load_baseline(BASELINE_PATH), AssistantConfig().model_name)
    assert runs, "the default model has no stored result"
    for before, after in pairwise(runs[-2:]):
        assert worse(after, before) is None, newly_failing(after, before)


def _runs(entries: list[dict], model: str) -> list[dict]:
    """One result per run, oldest first. A matrix run stores two at the same
    time, thinking off and on: they are one run, not a later and an earlier."""
    mine = [e for e in entries if e["model"] == model]
    found = [latest([e for e in mine if e["run_at"] == at]) for at in {e["run_at"] for e in mine}]
    return sorted((e for e in found if e is not None), key=lambda e: e["run_at"])


def test_the_two_results_of_a_matrix_run_are_one_run():
    off, on = _entry("m", "abcd"), _entry("m", "abcd", "d")
    later = _entry("m", "abcd", "d", at="2026-12-02")
    assert [r["pass_rate"] for r in _runs([off, on, later], "m")] == [0.75, 0.75]


def test_the_default_model_has_a_live_eval_once_any_is_recorded():
    entries = load_baseline(BASELINE_PATH)
    live = [e for e in entries if e.get("source") == "live"]
    if not live:
        return  # no live eval recorded yet: the owner records the first one
    model = AssistantConfig().model_name
    assert _latest(live, model=model) is not None, (
        f"the default model {model} has no live eval: "
        "run `stonks assistant eval --base-url ... --model ... --record`"
    )


def test_rates_and_recording(tmp_path):
    outcomes = [
        EvalOutcome("a", True, tool_calls=["get_portfolio"]),
        EvalOutcome("b", False, reason="x", tool_calls=["no_such_tool"]),
    ]
    assert baseline_rates(outcomes) == (0.5, 0.5)
    path = tmp_path / "b.json"
    entry = record_baseline(outcomes, model="m", source="fake", path=path)
    assert json.loads(path.read_text())[-1] == entry
    assert entry["case_names"] == ["a", "b"] and entry["failed"] == {"b": "x"}
    assert entry["prompt_version"] == PROMPT_VERSION


def _entry(model: str, names: str, failed: str = "", *, at: str = "2026-12-01") -> dict:
    return {
        "model": model,
        "source": "live",
        "digest": "d",
        "pass_rate": round(1 - len(failed) / len(names), 4),
        "tool_call_validity": 1.0,
        "cases": len(names),
        "case_names": list(names),
        "failed": dict.fromkeys(failed, "wrong"),
        "run_at": at,
    }


def test_a_run_that_lost_its_hard_cases_is_worse_with_a_higher_rate(monkeypatch):
    full = _entry("m", "abcd", "d")
    easy = _entry("m", "abc", at="2026-12-02")
    assert easy["pass_rate"] > full["pass_rate"]
    assert missing_cases(easy, full) == ["d"]
    assert worse(easy, full) == "left out these cases: d"
    assert eval_status([full, easy], "m", "d")[0] is False
    assert "left out" in (baseline_allows([full, {**easy, "model": "n"}], "n", "m") or "")
    # a case taken out on purpose does not count
    monkeypatch.setattr("stonks.assistant.eval_gate.RETIRED_CASES", frozenset({"d"}))
    assert worse(easy, full) is None


def test_more_cases_or_a_higher_rate_are_not_worse():
    old = _entry("m", "abcd", "d")
    assert worse(_entry("m", "abcde", "d"), old) is None
    dropped = _entry("m", "abcd", "cd")
    assert worse(dropped, old) == "scores lower on pass rate"
    assert newly_failing(dropped, old) == ["c"]


def test_a_result_without_case_names_compares_by_its_count():
    old = {"pass_rate": 1.0, "tool_call_validity": 1.0, "cases": 48}
    assert worse({**old, "cases": 1}, old) == "left out these cases: 47 unnamed"
    assert worse(dict(old), old) is None


def test_shared_answers_of_one_install_are_not_stored(tmp_path):
    outcomes = [EvalOutcome("a", True), EvalOutcome("shared_case_1", False, "private words")]
    entry = record_baseline(outcomes, model="m", source="live", path=tmp_path / "b.json")
    assert entry["case_names"] == ["a"] and entry["pass_rate"] == 1.0
    assert "private" not in json.dumps(entry)


def test_a_first_result_counts_only_when_it_ran_the_whole_set():
    """Without a result of the current model there is nothing to compare
    with, so one easy case at 100% would have opened the gate."""
    suite = tuple("abcd")
    easy, whole, old = _entry("new", "a"), _entry("full", "abcd", "d"), _entry("old", "abcd")
    del old["case_names"]
    assert "b, c, d" in (baseline_allows([easy], "new", "current", suite) or "")
    assert "does not name its cases" in (baseline_allows([old], "old", "current", suite) or "")
    # an incomplete rival neither passes nor stands in the way
    assert baseline_allows([easy, whole], "full", "current", suite) is None
    found = {c["model"]: c["passes"] for c in eval_candidates([easy, whole], "current", suite)}
    assert found == {"new": False, "full": True}


def test_a_scripted_result_never_opens_the_gate():
    scripted = {**_entry("m", "abcd"), "source": "fake"}
    assert "No eval" in (baseline_allows([scripted], "m", "current") or "")
