"""Chips that point at something deleted or archived (CHAT-LIST-11)."""

from __future__ import annotations

from contextlib import contextmanager

from stonks.app.assistant_refs import gone_refs, mark_gone


class _State:
    def __init__(self, present: list[str], fail: bool = False) -> None:
        self.present = present
        self.fail = fail
        self.calls: list[tuple[str, list]] = []

    def sql(self, sql: str, args: list) -> list[tuple[str]]:
        self.calls.append((sql, args))
        if self.fail:
            raise RuntimeError("database is locked")
        return [(i,) for i in self.present]


def _opener(state: _State):
    @contextmanager
    def open_():
        yield state

    return open_


def test_missing_ids_are_gone_and_unchecked_kinds_are_left_alone():
    state = _State(["p-1"])
    gone = gone_refs(
        _opener(state),
        None,
        "u-1",
        [("portfolio", "p-1"), ("portfolio", "p-2"), ("ticker", "AAPL.US"), ("factor", "mom")],
    )
    assert gone == {("portfolio", "p-2")}
    # one query per kind, scoped to the owner
    assert len(state.calls) == 1 and state.calls[0][1][0] == "u-1"


def test_a_lookup_that_fails_marks_nothing_and_never_raises():
    gone = gone_refs(_opener(_State([], fail=True)), None, "u-1", [("strategy", "s-1")])
    assert gone == set()


def test_a_universe_with_no_lake_is_never_marked():
    assert gone_refs(_opener(_State([])), None, "u-1", [("universe", "sp500")]) == set()


def test_mark_gone_sets_the_flag_on_matching_chips_only():
    refs = [{"kind": "portfolio", "id": "p-1", "label": "A"}, {"kind": "ticker", "id": "X"}]
    out = mark_gone(refs, {("portfolio", "p-1")})
    assert out[0]["gone"] is True and "gone" not in out[1]
    assert "gone" not in refs[0]  # the stored chips are not changed
