"""The day view and "Why did it buy this?" in the Studio (REQ-FLOW-TRACE-1 to
-5, REQ-FLOW-TEST-1): the Build tab says what the strategy decided about one
stock on one day and why, lights the path on the map, and steps by day and
by signal.

With ``STONKS_E2E_SHOTS=<folder>`` it also saves the day view at 375, 768 and
1440 px, light and dark, in English and Greek, for a design review.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

import pytest
from playwright.sync_api import Locator, expect

from tests.e2e.conftest import Visit
from tests.e2e.test_journeys_studio_values import WIDTHS, _draft, _values_ready

pytestmark = pytest.mark.e2e

SHOTS = os.environ.get("STONKS_E2E_SHOTS")


def _to_the_middle(day: Locator) -> None:
    """Slide to the middle of the days shown and wait for its answer."""
    slider = day.locator("input[type=range]")
    middle = int(slider.get_attribute("max") or "0") // 2
    slider.fill(str(middle))
    expect(slider).to_have_value(str(middle), timeout=30_000)
    expect(day.locator(".sentence")).to_be_visible(timeout=30_000)


def test_the_day_says_why_and_lights_the_path(browse, stack, viewport):
    v: Visit = browse(stack.trader)
    page = v.page
    _draft(v, f"Why {viewport}")
    _values_ready(page)
    day = page.locator("app-flow-day")
    expect(day.locator(".sentence")).to_contain_text(
        re.compile(r"^\s*(Bought|Held|Sold|Not bought|No price)"), timeout=30_000
    )
    steps = day.locator(".path .step")
    expect(steps.first).to_be_visible()
    assert steps.count() >= 3
    light = day.get_by_role("button", name="Light the path on the map")
    light.click()
    expect(light).to_have_attribute("aria-pressed", "true")
    v.check_page("studio-day")
    # What happened next is free and comes only when asked, from a day
    # before the last.
    _to_the_middle(day)
    expect(day.locator("polyline.after")).to_have_count(0)
    day.get_by_role("button", name="Show what happened next").click()
    expect(day.locator("polyline.after")).to_have_count(1, timeout=30_000)


def _why_of_a_quick_test(v: Visit) -> Locator:
    """Run a quick test from the Test tab and ask why it bought its newest trade."""
    page = v.page
    page.get_by_role("tab", name="Test").click()
    page.get_by_role("button", name="Run a quick test").click()
    why = page.locator(".trades .why").first
    expect(why).to_be_visible(timeout=120_000)
    why.click()
    day = page.locator("app-flow-day")
    expect(day.locator(".sentence")).to_contain_text(
        re.compile(r"^\s*Bought because"), timeout=30_000
    )
    return day


def test_a_trade_of_a_quick_test_says_why_also_after_a_change(browse, stack, viewport):
    """REQ-FLOW-TRACE-2: the reason is the test's own, with the prices after
    the day from the start (REQ-FLOW-TRACE-5)."""
    v: Visit = browse(stack.trader)
    page = v.page
    draft_id = _draft(v, f"Why a trade {viewport}")
    _values_ready(page)
    day = _why_of_a_quick_test(v)
    said = day.locator(".sentence").inner_text()
    expect(day.locator("polyline.after")).to_have_count(1)
    expect(day.locator(".from-test")).to_contain_text("The values read the names of the test.")
    expect(day.locator(".note")).to_have_count(0)

    # The buy rule now wants something else: the reason stays the test's own.
    flow = v.api("GET", f"/api/studio/drafts/{draft_id}/flow").json()
    buy = next(b for b in flow["document"]["blocks"] if b["id"] == "buy")
    rows = json.loads(json.dumps(buy["set"]).replace('"<"', '">"'))
    changed = v.api(
        "POST",
        f"/api/studio/drafts/{draft_id}/flow/edits",
        data={
            "revision": flow["revision"],
            "edits": [{"op": "set_fields", "id": "buy", "set": rows}],
        },
    )
    assert changed.ok, changed.text()
    v.go(f"/studio/{draft_id}")
    _values_ready(page)
    page.get_by_role("tab", name="Test").click()
    page.locator(".trades .why").first.click()
    expect(day.locator(".note")).to_contain_text("from the rules it ran", timeout=30_000)
    expect(day.locator(".sentence")).to_have_text(said)
    v.check_page("studio-day-of-a-test")


@pytest.mark.skipif(not SHOTS, reason="set STONKS_E2E_SHOTS to a folder to save the shots")
@pytest.mark.parametrize("viewport", ["desktop"], indirect=True)
def test_shots_of_the_day_for_a_design_review(browse, stack, viewport):
    out = Path(str(SHOTS))
    out.mkdir(parents=True, exist_ok=True)
    v: Visit = browse(stack.trader)
    page = v.page
    draft_id = _draft(v, "Why review")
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
                day = page.locator("app-flow-day")
                expect(day.locator(".sentence")).to_be_visible(timeout=30_000)
                _to_the_middle(day)
                day.locator(".why button").first.click()
                day.locator("button.next").click()
                expect(day.locator("polyline.after")).to_have_count(1, timeout=30_000)
                page.wait_for_timeout(500)
                day.screenshot(path=str(out / f"day-{width}-{scheme}-{language}.png"))
                if width == 1440:
                    page.locator("app-flow-build app-segmented").get_by_role("radio").nth(0).click()
                    page.wait_for_timeout(1200)
                    page.locator("app-flow-map").screenshot(
                        path=str(out / f"path-map-{width}-{scheme}-{language}.png")
                    )
