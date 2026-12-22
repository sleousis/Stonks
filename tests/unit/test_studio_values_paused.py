"""A paused preview answers at once and reads nothing, so asking for values
again and again during a trading run adds no lake reads to it
(REQ-FLOW-LIVE-7, -10)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from stonks.app.studio_values import FlowValuesRequest, StudioValues
from stonks.config import Settings


class _NoLake:
    def __init__(self) -> None:
        self.settings = Settings()

    def lake(self) -> Any:
        raise AssertionError("a paused preview must not read the lake")

    def state(self) -> Any:
        raise AssertionError("a paused preview must not read the state")


class _Flow:
    def get(self, draft_id: str, principal: Any = None) -> Any:
        return SimpleNamespace(revision="r7", document=None)


@pytest.mark.parametrize(
    ("reason", "words"),
    [("trading_run", "A trading run is working"), ("low_memory", "short of memory")],
)
def test_a_paused_preview_waits_at_once_and_reads_nothing(reason: str, words: str) -> None:
    values = StudioValues(_NoLake(), _Flow(), paused=lambda: reason)  # type: ignore[arg-type]
    answer = values.values("d1", FlowValuesRequest(ticker="UP.US"))
    assert answer.status == "waiting"
    assert answer.revision == "r7"
    assert answer.ticker == "UP.US"
    assert answer.message is not None
    assert answer.message.en.startswith("Values are waiting for a free moment")
    assert words in answer.message.en
    assert answer.names == [] and answer.blocks == []
    values.close()
