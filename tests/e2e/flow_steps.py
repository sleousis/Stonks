"""Find a block of a strategy on the map or in the step list (REQ-FLOW-STEP-2,
REQ-FLOW-MAP-1), and pick the view."""

from __future__ import annotations

import re

from playwright.sync_api import Locator, Page, expect


def step(page: Page, name: str) -> Locator:
    """The block whose name is exactly ``name``, in the view that is open.
    Its sentence may name other blocks."""
    exact = page.locator(
        ":is(.step-name, .block-name)", has_text=re.compile(rf"^{re.escape(name)}$")
    )
    return page.locator("app-flow-steps .step-main, app-flow-map .block").filter(has=exact)


def show(page: Page, view: str) -> None:
    """Pick "Map" or "Steps" where the switch is offered (from 1100 px wide)."""
    choice = page.get_by_role("radiogroup", name="Show the strategy as").get_by_role(
        "radio", name=view, exact=True
    )
    choice.click()
    expect(choice).to_have_attribute("aria-checked", "true")
    part = "app-flow-map .block" if view == "Map" else "app-flow-steps .step-main"
    expect(page.locator(part).first).to_be_visible()
