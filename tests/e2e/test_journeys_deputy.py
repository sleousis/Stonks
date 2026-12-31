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


def test_the_deputy_practises_on_a_paper_portfolio(browse, stack, viewport):
    """REQ-OPS-ABS-6: an admin asks, the deputy stops that one portfolio and
    says what was unclear, and the admin reads it."""
    email = f"{viewport}@e2e.test"
    boss = sign_in(browse, fresh_person(stack, "admin", f"boss-{email}", "Ada"))
    name = f"Practice {viewport}"
    made = boss.api("POST", "/api/portfolios", data={"name": name})
    assert made.ok, made.text()
    book = made.json()["id"]

    admin = boss.go("/ops/schedule")
    card = admin.locator("app-deputy-practice-card")
    card.scroll_into_view_if_needed()
    card.get_by_label("Paper portfolio to stop").select_option(label=name)
    card.get_by_role("button", name="Ask the deputy to practise").click()
    expect(card.get_by_role("status")).to_contain_text("has not started yet")
    boss.check_page("schedule-practice")
    boss.check_touch_targets("schedule-practice")

    helper = sign_in(browse, fresh_person(stack, "deputy", f"helper-{email}", "Dora"))
    page = helper.page
    practice = page.locator("app-deputy-practice")
    practice.get_by_role("button", name="Start the practice").click()
    helper.check_page("deputy-practice")
    helper.check_touch_targets("deputy-practice")
    practice.get_by_role("button", name="Stop the paper portfolio").click()
    expect(practice.get_by_text("The paper portfolio is stopped.")).to_be_visible()
    # everyone else still trades
    expect(page.get_by_text("Trading is not stopped.")).to_be_visible()
    practice.get_by_label("What was unclear?").fill("Which button came first?")
    practice.get_by_role("button", name="Finish the practice").click()
    expect(practice.get_by_text("The practice is finished")).to_be_visible()

    halts = [h for h in boss.api("GET", "/api/halts").json()["items"] if h["active"]]
    assert [h["scope"] for h in halts if h["portfolio_id"] == book] == ["portfolio"]
    assert not [h for h in halts if h["scope"] == "global"]
    boss.go("/ops/schedule")
    expect(admin.locator("app-deputy-practice-card")).to_contain_text("Which button came first?")
