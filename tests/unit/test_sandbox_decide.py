"""What a code strategy in the sandbox is told about the book it decides for."""

from __future__ import annotations

from datetime import date
from typing import Any

from stonks.core.entries import PositionEntry
from stonks.core.types import Portfolio
from stonks.sandbox.strategy import SandboxedStrategy


def test_the_book_reaches_the_sandbox_with_its_costs_and_price_units():
    """A strategy that reads a stop in pence compares it with a book in
    pounds, so the unit goes along with the entries (REQ-LAB-DATA-15)."""
    sent: dict[str, Any] = {}

    class Spy(SandboxedStrategy):
        def _call(self, op: str, payload: dict[str, Any], **_: Any) -> Any:
            sent.update(payload)
            return []

    entries = {"L.LSE": PositionEntry(2.5, None, 0.01)}
    book = Portfolio(10.0, {"L.LSE": 4.0}, entries=entries, price_units={"L.LSE": 0.01})
    strategy = Spy.__new__(Spy)
    assert strategy.decide([(1.0, "L.LSE")], book, {"L.LSE": 2.5}, date(2024, 1, 2)) == []
    seen = sent["portfolio"]
    assert (seen.cash, seen.positions, seen.entries) == (10.0, {"L.LSE": 4.0}, entries)
    assert seen.unit("L.LSE") == 0.01
