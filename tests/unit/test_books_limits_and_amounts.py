"""Busy slots per person (REQ-BOOKS-LIM-2) and hidden amounts in
notification text (REQ-BOOKS-INT-5)."""

from __future__ import annotations

import pytest

from stonks.api.limits import Busy, PersonSlots
from stonks.notify.amounts import MASK, hide_amounts


def test_a_person_holds_at_most_the_limit_and_others_are_free():
    slots = PersonSlots()
    held = [slots.take("import", "alice", 3, retry_after=7) for _ in range(3)]
    with pytest.raises(Busy) as busy:
        slots.take("import", "alice", 3, retry_after=7)
    assert busy.value.http_status == 429
    assert busy.value.headers == {"Retry-After": "7"}
    assert "3 imports" in str(busy.value) and ";" not in str(busy.value)
    slots.take("import", "bob", 3)  # another person
    slots.take("export", "alice", 10)  # another kind
    held[0]()
    held[0]()  # giving a slot back twice counts once
    assert slots.in_use("import", "alice") == 2
    slots.take("import", "alice", 3)
    assert slots.in_use("import", "alice") == 3


def test_a_zero_limit_turns_the_limit_off():
    slots = PersonSlots()
    for _ in range(50):
        slots.take("export", "alice", 0)
    assert slots.in_use("export", "alice") == 50


@pytest.mark.parametrize(
    ("text", "hidden"),
    [
        ("Bought 10 AAPL for $1,901.00", f"Bought 10 AAPL for ${MASK}"),
        ("P&L +€250.10 today, up 2.5%", f"P&L €{MASK} today, up 2.5%"),
        ("Value 12,345.67 USD", f"Value {MASK} USD"),
        ("Cash EUR 1.234,50 left", f"Cash EUR {MASK} left"),
        ("Loss -£3k on SHEL.LSE", f"Loss £{MASK} on SHEL.LSE"),
        ("Sold 4 IBM at 200", "Sold 4 IBM at 200"),
        ("Drawdown 12.5% over 3 days", "Drawdown 12.5% over 3 days"),
    ],
)
def test_amounts_are_masked_and_the_rest_stays(text, hidden):
    assert hide_amounts(text) == hidden
