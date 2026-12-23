"""Journey: a trader opens a paper portfolio on the profile, then follows a
strategy from its page and finds it on Today (roadmap 18.7).

Each test runs on desktop and on a 375px phone (the ``viewport`` fixture).
The follow is for signals only, so no book trades in the other journeys.
"""

from __future__ import annotations

import re

import pyotp
import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import Visit
from tests.e2e.stack import ACTIVE_IDS
from tests.e2e.test_journeys import enrol

pytestmark = pytest.mark.e2e


def test_a_trader_opens_a_portfolio_and_follows_a_strategy(browse, stack, viewport):
    person = stack.add_person("trader", f"follow-{viewport}@e2e.test", "Follow Trader")
    person.totp_secret = pyotp.random_base32()
    enrol(stack, person)
    v: Visit = browse(person)
    page = v.page

    # A paper portfolio of their own, from Portfolio > Portfolios.
    v.go("/portfolios")
    panel = page.locator("app-portfolios-panel")
    expect(panel).to_contain_text("No portfolio yet")
    name = f"Swing {viewport}"
    panel.get_by_label("Name").fill(name)
    panel.get_by_role("button", name="Open portfolio").click()
    expect(panel.locator("tbody tr", has_text=name)).to_contain_text("PAPER")
    v.check_page("portfolios")

    # Follow an approved strategy from its page.
    sid = ACTIVE_IDS["AAA.US"]
    v.go(f"/strategies/{sid}")
    follow = page.locator("app-follow-panel")
    expect(follow.get_by_role("radio")).to_have_count(2)
    follow.get_by_role("radio", name=re.compile("^Paper")).check()
    expect(follow.get_by_label("Portfolio", exact=True)).to_contain_text(name)
    follow.get_by_role("radio", name=re.compile("^Alerts only")).check()
    v.check_page("strategy-follow")
    follow.get_by_role("button", name="Follow").click()
    # The very first follow says the risk notice again and starts nothing
    # before a yes (REQ-ACCT-REG-7).
    notice = page.get_by_role("dialog", name=re.compile("^Follow .+\\?$"))
    expect(notice).to_contain_text("Signals and strategies are not advice.")
    expect(notice.get_by_role("link", name="Read the risk notice")).to_be_visible()
    v.check_page("strategy-follow-notice")
    assert v.api("GET", "/api/subscriptions").json()["items"] == []
    notice.get_by_role("button", name="Follow").click()
    # Once followed, the same follow control as Today (M8).
    control = follow.locator("app-follow-control")
    expect(control).to_be_visible()
    expect(control.get_by_role("radio", name="Alerts only")).to_be_checked()
    # FR-03: until the gate opens, only Alerts only and Paper, with one line.
    expect(control.get_by_role("radio")).to_have_count(2)
    expect(control).to_contain_text(
        "More modes unlock with a broker portfolio after 20 paper days."
    )

    # Today lists it by name, with its switches.
    subs = v.api("GET", "/api/subscriptions").json()["items"]
    assert [(s["strategy_id"], s["mode"]) for s in subs] == [(sid, "notify")]
    name = subs[0]["strategy_name"]
    assert name and name != sid
    v.go("/")
    card = page.locator("app-strategies-card")
    expect(card.get_by_role("link", name=name)).to_be_visible()
    v.guard.assert_clean()
