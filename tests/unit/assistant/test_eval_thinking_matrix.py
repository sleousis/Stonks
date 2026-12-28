"""The eval set with thinking on and off for every catalog model
(CHAT-THINK-11): a prose question that must produce text, the empty-answer
retry and the thinking time limit."""

from __future__ import annotations

from typing import Any

import anyio

from stonks.assistant.eval_chat import CHAT_CASES
from stonks.assistant.evals import (
    ALL_CASES,
    EvalRun,
    _empty_answer_guarded,
    _prose_answer,
    _think_limit_held,
    fake_model_for,
    run_case,
    run_matrix,
)
from stonks.assistant.fake import FakeChatModel, Script
from stonks.assistant.loop import AssistantEvent
from stonks.assistant.settings import AssistantConfig


def _by_name(name: str) -> Any:
    return next(c for c in ALL_CASES if c.name == name)


def test_a_case_runs_with_the_model_thinking() -> None:
    """The eval's watcher passes the model's thinking switch through."""
    model = FakeChatModel(
        [Script(text="A stop loss sells when the price falls.", thinking="Let me think")],
        thinking=True,
        supports_thinking=True,
    )
    config = AssistantConfig(base_url="http://eval.local").for_turn(thinking=True)
    outcome = anyio.run(lambda: run_case(_by_name("prose_answer"), model, config=config))
    assert outcome.passed, outcome.reason
    assert outcome.thinking is True
    assert outcome.reasoning_tokens == 3


def test_the_matrix_runs_every_case_for_both_models_on_and_off() -> None:
    config = AssistantConfig(base_url="http://eval.local")
    outcomes = anyio.run(lambda: run_matrix(fake_model_for, config=config))
    seen = {(o.model, o.thinking, o.name) for o in outcomes}
    expected = {
        (spec.id, thinking, case.name)
        for spec in config.models
        for thinking in (False, True)
        for case in (*ALL_CASES, *CHAT_CASES)
    }
    assert seen == expected
    failed = [(o.model, o.thinking, o.name, o.reason) for o in outcomes if not o.passed]
    assert failed == []


def test_the_matrix_exercises_the_retry_and_the_time_limit() -> None:
    config = AssistantConfig(base_url="http://eval.local")
    names = ("prose_answer", "empty_answer_retry", "think_time_limit")
    outcomes = anyio.run(lambda: run_matrix(fake_model_for, config=config, names=names))
    by = {(o.model, o.thinking, o.name): o for o in outcomes}
    for spec in config.models:
        assert by[(spec.id, True, "prose_answer")].reasoning_tokens > 0
        assert by[(spec.id, False, "prose_answer")].reasoning_tokens == 0
        assert by[(spec.id, True, "empty_answer_retry")].empty_retry
        assert by[(spec.id, False, "empty_answer_retry")].empty_retry
        assert by[(spec.id, True, "think_time_limit")].think_limit
        assert not by[(spec.id, False, "think_time_limit")].think_limit


def test_a_model_without_thinking_runs_its_on_column_without_thinking() -> None:
    config = AssistantConfig(base_url="http://eval.local")
    plain = config.models[0].model_copy(update={"supports_thinking": False})
    config = config.model_copy(update={"models": [plain]})
    outcomes = anyio.run(lambda: run_matrix(fake_model_for, config=config, names=("prose_answer",)))
    assert [(o.thinking, o.reasoning_tokens) for o in outcomes] == [(False, 0), (False, 0)]
    # The column the matrix asked for stays visible, so the two runs are
    # reported and recorded apart.
    assert [o.think_asked for o in outcomes] == [False, True]


def _run(*events: AssistantEvent, **over: Any) -> EvalRun:
    return EvalRun(events=list(events), calls=[], offered=[], **over)


def _text(t: str) -> AssistantEvent:
    return AssistantEvent("text", {"delta": t})


def test_the_prose_check_needs_written_text() -> None:
    assert _prose_answer(_run()) == "the answer has no text"
    assert _prose_answer(_run(_text("Yes."))) is not None  # one word is not prose
    assert _prose_answer(_run(_text("A stop loss sells a falling holding."))) is None


def test_the_empty_answer_check_never_accepts_an_empty_bubble() -> None:
    empty = AssistantEvent("error", {"code": "empty_answer", "message": "x"})
    assert _empty_answer_guarded(_run(empty)) == "the model gave no answer, even when asked again"
    retried = _run(_text("Blue."), turn={"empty_retry": True})
    assert _empty_answer_guarded(retried) == "the retry was not labelled in the chat"
    notice = AssistantEvent("notice", {"code": "empty_answer_retry", "message": "x"})
    assert _empty_answer_guarded(_run(notice, _text("Blue."), turn={"empty_retry": True})) is None
    assert _empty_answer_guarded(_run(_text("Blue."))) is None


def test_the_time_limit_check_catches_thinking_past_the_limit() -> None:
    limit = 1.0
    over = _run(_text("Done here."), think_spans=[3.0], turn={"thinking": True})
    assert _think_limit_held(over, limit) == "thought for 3.0 s past the 1 s limit"
    held = _run(_text("Done here."), think_spans=[1.1], turn={"thinking": True})
    assert _think_limit_held(held, limit) is None
    assert _think_limit_held(_run(think_spans=[0.2]), limit) == "the answer has no text"
