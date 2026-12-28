"""The rows that decided an answer, the only ones "Why did it buy this?" may
name as a reason (REQ-FLOW-TRACE-2, -3)."""

from __future__ import annotations

from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from stonks.strategies.flow.conditions import deciding_rows, needed_rows, walk
from tests.unit.flow.kit import _conditions

A, B, C = ["a", "<", 1], ["b", ">", 2], ["c", ">", 3]


def _rows(settings: dict[str, Any]) -> dict[str, Any]:
    return {path: value for path, form, value, _ in walk(settings) if form == "is"}


def _said(settings: dict[str, Any], truths: list[bool | None]) -> tuple[bool | None, list[Any]]:
    """The answer with the rows, in the order written, true or not as given."""
    rows = _rows(settings)
    truth = dict(zip(rows, truths, strict=True))
    answer, paths = deciding_rows(settings, truth.__getitem__)
    return answer, [rows[p] for p in paths]


@pytest.mark.parametrize(
    ("settings", "truths", "answer", "rows"),
    [
        ({"is": A}, [True], True, [A]),
        ({"all": [A, B]}, [True, True], True, [A, B]),
        ({"all": [A, B]}, [True, False], False, [B]),
        ({"all": [A, B]}, [None, False], False, [B]),
        ({"all": [A, B]}, [None, True], None, [A]),
        ({"any": [A, B]}, [True, False], True, [A]),
        ({"any": [A, B]}, [False, False], False, [A, B]),
        ({"not": A}, [True], False, [A]),
        ({"all": [{"not": A}, B]}, [False, False], False, [B]),
        ({"all": [{"any": [A, B]}, C]}, [False, True, False], False, [C]),
        ({"not": {"all": [A, B]}}, [False, True], True, [A]),
    ],
)
def test_only_the_rows_that_gave_the_answer_are_named(settings, truths, answer, rows):
    assert _said(settings, truths) == (answer, rows)


def _as_rows(cond: dict[str, Any]) -> dict[str, Any]:
    """A version 1 condition as rows, every compare a row of its own."""
    from stonks.strategies.flow.conditions import from_rule

    found = from_rule(cond)
    assert found is not None
    return found


@given(st.data())
def test_the_named_rows_alone_give_the_answer(data: st.DataObject) -> None:
    """Whatever the rows left out say, the answer stays: they decided nothing."""
    settings = _as_rows(data.draw(_conditions(["a", "b", "c"])))
    rows = list(_rows(settings))
    maybe = st.sampled_from([True, False, None])
    truth = {p: data.draw(maybe) for p in rows}
    answer, named = deciding_rows(settings, truth.__getitem__)
    assert named and set(named) <= set(rows)
    if answer is None:
        return
    other = {p: truth[p] if p in named else data.draw(maybe) for p in rows}
    assert deciding_rows(settings, other.__getitem__)[0] is answer


@pytest.mark.parametrize(
    ("settings", "needed"),
    [
        ({"is": A}, [A]),
        ({"all": [A, {"all": [B, C]}]}, [A, B, C]),
        ({"all": [{"any": [A, B]}, C]}, [C]),
        ({"all": [{"any": [A]}, {"not": B}]}, [A]),
        ({"not": A}, []),
    ],
)
def test_the_rows_an_answer_needs(settings, needed):
    assert needed_rows(settings) == needed
