"""A deputy on desktop and on a phone (REQ-OPS-ABS-1, REQ-OPS-ABS-2).

The deputy signs in with their own account and second factor, lands on the
one page they have, and stops every portfolio with one press and one yes.
Any other address leads back there, no request the page makes is refused,
and a resume forced past the console answers 403.
"""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import expect

from tests.e2e.test_journeys import lift_halts_after  # noqa: F401  (fixture)
from tests.e2e.test_journeys_account import fresh_person, sign_in

pytestmark = pytest.mark.e2e


def test_a_deputy_stops_everything_and_nothing_else(browse, stack, viewport, lift_halts_after):  # noqa: F811
    person = fresh_person(stack, "deputy", f"deputy-{viewport}@e2e.test", f"Dora {viewport}")
    v = sign_in(browse, person)
    page = v.page
    expect(page).to_have_url(re.compile(r"/deputy$"))
    expect(page.get_by_role("heading", level=1)).to_have_text("Stop all trading")
    expect(page.get_by_text("Trading is not stopped.")).to_be_visible()
    v.check_page("deputy")
    v.check_touch_targets("deputy")

    v.go("/portfolio")
    expect(page).to_have_url(re.compile(r"/deputy$"))
    expect(page.get_by_text("Trading is not stopped.")).to_be_visible()

    page.locator("main").get_by_role("button", name="Stop all trading").click()
    page.get_by_role("dialog").get_by_role("button", name="Stop all trading").click()
    expect(page.get_by_text("Trading is stopped for everyone.")).to_be_visible()
    v.check_page("deputy-stopped")

    [halt] = [h for h in v.api("GET", "/api/halts").json()["items"] if h["scope"] == "global"]
    assert halt["halt"] == "all" and halt["kind"] == "kill"
    forced = v.api(
        "POST",
        f"/api/halts/{halt['id']}/resume",
        data={"reason": "forced", "confirmation": "RESUME TRADING"},
    )
    assert forced.status == 403
    assert v.api("GET", "/api/portfolios").status == 403

    page.get_by_role("button", name="Sign out").click()
    expect(page).to_have_url(re.compile(r"/(login|landing)"))
