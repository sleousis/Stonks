"""Find a step of a strategy in the step list (REQ-FLOW-STEP-2)."""

from __future__ import annotations

import re

from playwright.sync_api import Locator, Page


def step(page: Page, name: str) -> Locator:
    """The step whose name is exactly ``name``. Its sentence may name other steps."""
    exact = page.locator(".step-name", has_text=re.compile(rf"^{re.escape(name)}$"))
    return page.locator("app-flow-steps .step-main").filter(has=exact)
