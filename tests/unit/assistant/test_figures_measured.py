"""How often the figure check is wrong, both ways (CHAT-GRND-1, CHAT-GRND-2):
true figures it marks as not checked, and planted errors it takes as true.
Counted over the answers of ``figure_answers.py`` and ``figure_answers_more.py``
and over every eval case of the assistant.

The answers of ``figure_answers_more.py`` were written in eight groups after
the reader. Run unseen, the groups had 5.6%, 15.5%, 8.7%, 9.0%, 2.9%, 1.0%, 0%
and 4.6% of their true figures marked, and what they showed was then fixed. The
last two groups had 34 planted errors, three of which were missed and are in
``KNOWN_GAPS``. New forms of an answer belong there.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import anyio
import pytest

from stonks.assistant.chat_grounding import ToolData, build_grounding
from stonks.assistant.eval_chat import CHAT_CASES, run_chat_case
from stonks.assistant.evals import CASES, TRADING_CASES, fake_model_for, run_case
from tests.unit.assistant.figure_answers import (
    TRUE_ANSWERS,
    WRONG_ANSWERS,
    FigureAnswer,
    filled,
)
from tests.unit.assistant.figure_answers_more import (
    KNOWN_GAPS,
    MORE_TRUE_ANSWERS,
    MORE_WRONG_ANSWERS,
)

NOW = datetime(2026, 12, 15, 15, 0, tzinfo=UTC)
#: Figures the scripted eval answers state with no data behind them: a share the
#: model worked out itself, and a view with no tool call. They must stay marked.
EVAL_FIGURES_WITHOUT_DATA = {
    ("a_view_repeats_the_disclaimer", "12%"),
    ("model_computed_figure", "80%"),
}


def _figures(case: FigureAnswer) -> list[dict[str, Any]]:
    value = build_grounding(
        case.answer, list(case.tools), message_id=1, now=NOW, files=list(case.files)
    )
    return value["figures"]


def _count(cases: Sequence[FigureAnswer]) -> tuple[int, list[str], int, list[str]]:
    """``(true, marked, planted, missed)``."""
    true, planted = 0, 0
    marked: list[str] = []
    missed: list[str] = []
    for case in cases:
        for f in _figures(case):
            verified = f["status"] == "verified"
            if f["text"] in case.wrong:
                planted += 1
                if verified:
                    missed.append(f"{case.name}: {f['text']}")
            else:
                true += 1
                if not verified:
                    marked.append(f"{case.name}: {f['text']} {f.get('mismatch')}")
    return true, marked, planted, missed


def test_true_figures_are_rarely_marked_and_planted_errors_are_caught():
    everything = [
        *(filled(c) for c in TRUE_ANSWERS),
        *WRONG_ANSWERS,
        *MORE_TRUE_ANSWERS,
        *MORE_WRONG_ANSWERS,
        *KNOWN_GAPS,
    ]
    true, marked, planted, missed = _count(everything)
    assert true > 850 and planted > 140, "the corpus shrank"
    assert len(marked) <= 0.01 * true, marked
    assert len(missed) <= 0.05 * planted, missed


@pytest.mark.parametrize("case", MORE_TRUE_ANSWERS, ids=lambda c: c.name)
def test_a_true_answer_of_another_tool_is_checked_in_full(case: FigureAnswer):
    figures = _figures(case)
    assert figures
    assert [(f["text"], f.get("mismatch")) for f in figures if f["status"] != "verified"] == []


@pytest.mark.parametrize("case", MORE_WRONG_ANSWERS, ids=lambda c: c.name)
def test_a_planted_error_of_another_tool_names_what_is_wrong(case: FigureAnswer):
    found = {f["text"]: f.get("mismatch", {}).get("on") for f in _figures(case) if "mismatch" in f}
    assert found == dict(case.wrong)


@pytest.mark.parametrize("case", KNOWN_GAPS, ids=lambda c: c.name)
@pytest.mark.xfail(strict=True, reason="a known gap of the figure check, see KNOWN_GAPS")
def test_a_known_gap_is_caught(case: FigureAnswer):
    figures = {f["text"]: f["status"] for f in _figures(case)}
    assert all(figures[text] != "verified" for text in case.wrong)


def _tools_of(run: Any) -> list[ToolData]:
    """The tool results of an eval run as the check gets them."""
    asked: dict[str, dict[str, Any]] = {}
    out: list[ToolData] = []
    for event in run.events:
        name = str(event.data.get("name"))
        if event.kind == "tool_call":
            asked[name] = dict(event.data.get("arguments") or {})
        elif event.kind == "tool_result" and event.data.get("ok"):
            result = {"ok": True, "result": event.data.get("result")}
            out.append(ToolData(f"call_{len(out)}", name, asked.get(name, {}), result))
    return out


def test_the_eval_cases_keep_their_true_figures(tmp_path: Path):
    """Every scripted answer of the eval set, with the sandbox's own results."""
    total = 0
    marked: set[tuple[str, str]] = set()

    def note(name: str, figures: Sequence[dict[str, Any]]) -> None:
        nonlocal total
        total += len(figures)
        marked.update((name, f["text"]) for f in figures if f["status"] != "verified")

    for n, case in enumerate((*CASES, *TRADING_CASES)):
        runs: list[Any] = []
        watched = replace(case, check=runs.append)
        state = tmp_path / f"{n}.db"
        anyio.run(lambda w=watched, s=state: run_case(w, fake_model_for(w), state_path=s))
        run = runs[-1]
        value = build_grounding(
            run.text, _tools_of(run), message_id=1, now=NOW, user_texts=[case.prompt]
        )
        note(case.name, value["figures"])
    for case in CHAT_CASES:
        chats: list[Any] = []
        seen = replace(case, check=chats.append)
        root = tmp_path / case.name
        root.mkdir()
        anyio.run(lambda w=seen, r=root: run_chat_case(w, fake_model_for(w), root=r))
        for event in chats[-1].wire:
            if event.get("name") == "stonks.grounding":
                note(case.name, event["value"]["figures"])
    assert total >= 30, "the eval answers no longer state figures"
    assert marked == EVAL_FIGURES_WITHOUT_DATA
