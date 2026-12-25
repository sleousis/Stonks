"""How often the figure check is wrong, both ways (CHAT-GRND-1, CHAT-GRND-2):
true figures it marks as not checked, and planted errors it takes as true.
Counted over the answers of ``figure_answers.py`` and ``figure_answers_more.py``
and over every eval case of the assistant.

The answers of ``figure_answers_more.py`` were written in thirteen groups after
the reader. Run unseen, the groups had 5.6%, 15.5%, 8.7%, 9.0%, 2.9%, 1.0%, 0%,
4.6%, 1.3%, 0%, 0%, 2.1% (all Greek) and 1.9% (the long lists of a small model)
of their true figures marked, and what they showed was then fixed. The last five
groups had 115 planted errors, and 26 of them were missed at first. So a new kind
of answer does worse than the counts below. What is still missed is in
``KNOWN_GAPS``.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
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
    COMPANY_NAMES,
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


def _figures(case: FigureAnswer, names: Mapping[str, str] = COMPANY_NAMES) -> list[dict[str, Any]]:
    value = build_grounding(
        case.answer,
        list(case.tools),
        message_id=1,
        now=NOW,
        files=list(case.files),
        company_names=names,
    )
    return value["figures"]


def _count(
    cases: Sequence[FigureAnswer], names: Mapping[str, str] = COMPANY_NAMES
) -> tuple[int, list[str], int, list[str]]:
    """``(true, marked, planted, missed)``."""
    true, planted = 0, 0
    marked: list[str] = []
    missed: list[str] = []
    for case in cases:
        for f in _figures(case, names):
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


EVERYTHING: tuple[FigureAnswer, ...] = (
    *(filled(c) for c in TRUE_ANSWERS),
    *WRONG_ANSWERS,
    *MORE_TRUE_ANSWERS,
    *MORE_WRONG_ANSWERS,
    *KNOWN_GAPS,
)


def test_true_figures_are_rarely_marked_and_planted_errors_are_caught():
    true, marked, planted, missed = _count(EVERYTHING)
    assert true > 1000 and planted > 180, "the corpus shrank"
    assert len(marked) <= 0.01 * true, marked
    assert len(missed) <= 0.05 * planted, missed


def test_with_no_company_names_the_check_is_no_stricter():
    """The lake is busy: the answers are read with what the results hold."""
    true, marked, planted, missed = _count(EVERYTHING, {})
    assert len(marked) <= 0.01 * true, marked
    assert len(missed) <= 0.12 * planted, missed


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
