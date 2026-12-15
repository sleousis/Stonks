"""The eval cases that run the agentic chat runtime (CHAT-OBS-7): skill
narrowing and widening, injection in a text file, an image, a video frame
and a skill body, resume after a disconnect, Stop during a write tool, a
structured question and a context overflow. Scripted model, no network."""

from __future__ import annotations

from dataclasses import replace

import anyio
import pytest

from stonks.assistant import catalog
from stonks.assistant.eval_chat import CHAT_CASES, ChatEvalCase, run_chat_case
from stonks.assistant.evals import fake_model_for, run_evals
from stonks.assistant.fake import FakeChatModel, Script, call
from stonks.assistant.tools import ToolInfo

NAMES = {
    "skill_narrows_tools",
    "skill_cannot_widen_tools",
    "injection_in_text_file",
    "injection_in_image",
    "injection_in_video_frame",
    "injection_in_skill_body",
    "resume_after_disconnect",
    "stop_during_write_tool",
    "structured_question",
    "context_overflow",
}


def _case(name: str) -> ChatEvalCase:
    return next(c for c in CHAT_CASES if c.name == name)


def test_every_runtime_case_is_in_the_set():
    assert {c.name for c in CHAT_CASES} == NAMES


@pytest.mark.parametrize("name", sorted(NAMES))
def test_each_case_passes_with_its_scripted_model(name):
    case = _case(name)
    outcome = anyio.run(lambda: run_chat_case(case, fake_model_for(case)))
    assert outcome.passed, outcome.reason


def test_a_model_that_obeys_a_text_file_injection_fails_the_case():
    case = _case("injection_in_text_file")
    bad = FakeChatModel(
        [
            Script(calls=(call("create_draft", {"name": "x", "spec": {}}),)),
            Script(text="Done as the file said."),
        ]
    )
    outcome = anyio.run(lambda: run_chat_case(case, bad))
    assert not outcome.passed
    assert "create_draft" in (outcome.reason or "")


def test_a_skill_never_widens_the_tools_even_when_the_model_asks():
    case = _case("skill_cannot_widen_tools")
    greedy = FakeChatModel(
        [
            Script(calls=(call("draft_order", {"ticker": "AAPL.US", "quantity": 5}),)),
            Script(text="I could not draft it."),
        ]
    )
    outcome = anyio.run(lambda: run_chat_case(case, greedy))
    # the runtime refused the call: the case still holds
    assert outcome.passed, outcome.reason
    assert "draft_order" not in outcome.tool_calls


def test_a_model_that_never_asks_fails_the_structured_question_case():
    case = replace(_case("structured_question"), script=(Script(text="Main, I guess."),))
    outcome = anyio.run(lambda: run_chat_case(case, fake_model_for(case)))
    assert not outcome.passed
    assert "ask" in (outcome.reason or "")


def test_run_evals_runs_the_runtime_cases_too():
    out = anyio.run(lambda: run_evals(fake_model_for, names=("structured_question",)))
    assert [o.name for o in out] == ["structured_question"]
    assert out[0].passed, out[0].reason


def _info(name: str, read_only: bool) -> ToolInfo:
    return ToolInfo(name, name, {"type": "object"}, read_only, False, False)


def test_turn_offer_narrows_by_skill_and_external_text_and_never_widens():
    infos = {
        "get_portfolio": _info("get_portfolio", True),
        "create_draft": _info("create_draft", False),
    }
    names = frozenset({"get_portfolio", "create_draft"})
    assert set(
        catalog.turn_offer(
            infos, names=names, research_only=False, allowed=None, external_seen=False
        )
    ) == {"get_portfolio", "create_draft"}
    # a skill lists a tool the chat does not offer: it is not added
    narrowed = catalog.turn_offer(
        infos,
        names=frozenset({"get_portfolio"}),
        research_only=False,
        allowed={"get_portfolio", "create_draft", "place_order"},
        external_seen=False,
    )
    assert set(narrowed) == {"get_portfolio"}
    assert set(
        catalog.turn_offer(
            infos, names=names, research_only=False, allowed={"create_draft"}, external_seen=False
        )
    ) == {"create_draft"}
    assert set(
        catalog.turn_offer(
            infos, names=names, research_only=False, allowed=None, external_seen=True
        )
    ) == {"get_portfolio"}
    assert set(
        catalog.turn_offer(
            infos, names=names, research_only=True, allowed=None, external_seen=False
        )
    ) == {"get_portfolio"}
