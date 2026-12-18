"""Block values in the Studio (REQ-FLOW-LIVE-1, -2, -12): after a draft opens,
every block shows what it says for one stock up to one day, the line above
says how many names the counts cover, and a limit moves on its chart with
the arrow keys and is saved as one change.

With ``STONKS_E2E_SHOTS=<folder>`` it also saves the Build tab at 375, 768
and 1440 px, light and dark, in English and Greek, for a design review.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.conftest import Visit
from tests.e2e.flow_steps import show, step

pytestmark = pytest.mark.e2e

SHOTS = os.environ.get("STONKS_E2E_SHOTS")
WIDTHS = (375, 768, 1440)


def _draft(v: Visit, name: str) -> str:
    templates = v.api("GET", "/api/studio/templates").json()
    spec = next(t["spec"] for t in templates if t["id"].startswith("rsi"))
    made = v.api("POST", "/api/studio/drafts", data={"name": name, "kind": "rule", "spec": spec})
    assert made.ok, made.text()
    draft_id = made.json()["id"]
    v.go(f"/studio/{draft_id}")
    expect(v.page.get_by_role("heading", level=1)).to_have_text(name)
    return draft_id


def _values_ready(page: Page) -> None:
    strip = page.locator("app-values-strip")
    expect(strip).to_contain_text(
        re.compile(r"Showing \d+ of \d+ stocks|Φαίνονται"), timeout=30_000
    )


def test_every_block_shows_its_value_and_a_limit_moves_on_its_chart(browse, stack, viewport):
    v: Visit = browse(stack.trader)
    page = v.page
    draft_id = _draft(v, f"Values {viewport}")
    _values_ready(page)
    if viewport == "desktop":
        show(page, "Steps")
    values = page.locator("app-flow-steps app-block-value:not(.empty)")
    expect(values.first).to_be_visible()
    assert values.count() >= 3
    v.check_page("studio-values")

    step(page, "Buy when").click()
    line = page.get_by_role("slider").first
    expect(line).to_be_visible()
    before = line.get_attribute("aria-valuenow")
    edits = re.compile(rf"/api/studio/drafts/{draft_id}/flow/edits$")
    with page.expect_response(lambda r: edits.search(r.url) is not None and r.ok):
        line.focus()
        line.press("ArrowUp")
    expect(line).not_to_have_attribute("aria-valuenow", before or "", timeout=10_000)
    expect(page.locator("app-limit-line .say").first).to_contain_text("of the days shown")


@pytest.mark.skipif(not SHOTS, reason="set STONKS_E2E_SHOTS to a folder to save the shots")
@pytest.mark.parametrize("viewport", ["desktop"], indirect=True)
def test_shots_of_the_values_for_a_design_review(browse, stack, viewport):
    out = Path(str(SHOTS))
    out.mkdir(parents=True, exist_ok=True)
    v: Visit = browse(stack.trader)
    page = v.page
    draft_id = _draft(v, "Values review")
    _values_ready(page)
    for language in ("en", "el"):
        for scheme in ("light", "dark"):
            page.evaluate(
                "([l, s]) => { localStorage.setItem('stonks.language', l);"
                " localStorage.setItem('stonks.theme', s); }",
                [language, scheme],
            )
            for width in WIDTHS:
                page.set_viewport_size({"width": width, "height": 900})
                v.go(f"/studio/{draft_id}")
                _values_ready(page)
                page.wait_for_timeout(400)
                page.screenshot(
                    path=str(out / f"values-{width}-{scheme}-{language}.png"), full_page=True
                )
                if width == 1440:
                    page.locator('[data-block="buy"]').first.click()
                    page.wait_for_timeout(400)
                    page.screenshot(path=str(out / f"values-form-{width}-{scheme}-{language}.png"))
