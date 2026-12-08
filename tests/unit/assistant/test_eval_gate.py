"""The eval gate (CHAT-OBS-8, CHAT-PERF-1): the prompt version and the
default model change only with a recorded eval that is not worse."""

from __future__ import annotations

import json

from stonks.app.assistant_chat_admin import load_baseline
from stonks.assistant.evals import BASELINE_PATH, EvalOutcome, baseline_rates, record_baseline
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
    assert entry["prompt_version"] == PROMPT_VERSION
