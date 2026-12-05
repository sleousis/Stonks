"""Helpers for the console's one ticker field (``<app-ticker-input>``).

The field is a combobox. Typed text becomes chips at a comma, semicolon,
new line or Enter, and when focus leaves the field. Each code is looked up
on the server, so a journey waits for the chips before it goes on.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from playwright.sync_api import Locator, Page, expect

CHIP = ".ti-chip:not(.ti-chip-unknown) .ti-chip-id"


def ticker_field(scope: Page | Locator, label: str = "Tickers") -> Locator:
    """The field's input, by its label (a combobox, not a textbox)."""
    return scope.get_by_role("combobox", name=label, exact=True)


def field_host(field: Locator) -> Locator:
    """The ``app-ticker-input`` element around an input."""
    return field.locator("xpath=ancestor::app-ticker-input[1]")


def chip(field: Locator, ticker: str) -> Locator:
    """The chip of one canonical id in the field."""
    pattern = re.compile(rf"^\s*{re.escape(ticker.upper())}\s*$")
    return field_host(field).locator(CHIP, has_text=pattern)


def add_tickers(field: Locator, tickers: Sequence[str]) -> None:
    """Type a list into the field, leave it, and wait for every chip.

    Leaving with Tab also closes the full-screen sheet the field opens on a
    phone, so the rest of the form can be reached.
    """
    field.fill(", ".join(tickers) + ",")
    field.press("Tab")
    for t in tickers:
        expect(chip(field, t)).to_be_visible()


def chip_count(field: Locator) -> Locator:
    """Every resolved chip shown in the field."""
    return field_host(field).locator(CHIP)
