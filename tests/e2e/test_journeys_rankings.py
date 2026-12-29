"""From a ranking to a tested strategy in the console (REQ-LEAD-RANK-17).

A trader starts a ranking from an idea, adds a factor of their own, saves
it, sees which names come first and why, tests it as a strategy, then edits
it: the edit is a new version, and the old one is still listed.

Runs on desktop and on a 375px phone (the ``viewport`` fixture).
"""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import Visit
from tests.e2e.fake_market import EQUITIES
from tests.e2e.ticker_field import add_tickers, ticker_field

pytestmark = pytest.mark.e2e

JOB = 180_000


def test_a_trader_goes_from_a_ranking_to_a_tested_strategy(browse, stack, viewport):
    v: Visit = browse(stack.trader)
    name = f"Trend and calm {viewport}"
    page = v.go("/lab/rankings")
    expect(page.get_by_role("heading", level=1, name="Rankings")).to_be_visible()
    v.check_page("rankings")
    page.get_by_role("link", name="New ranking").click()

    # 1. The factors: an idea, one more factor, a name.
    page.get_by_role("button", name="Trend and calm").click()
    page.get_by_role("button", name="Add a factor", exact=True).click()
    page.get_by_label("Find a factor").fill("reversal_1m")
    page.get_by_role("group", name="Add a factor").get_by_role(
        "button", name=re.compile("^Add ")
    ).first.click()
    page.get_by_role("button", name="Close").click()
    page.get_by_label("Name", exact=True).fill(name)
    v.check_page("ranking-new")
    v.check_touch_targets("ranking-new")
    page.get_by_role("button", name="Save the ranking").click()
    expect(page).to_have_url(re.compile(r"/lab/rankings/rks_"))
    expect(page.get_by_role("heading", level=1)).to_have_text(name)

    # 2. Who comes first, and why.
    basket = page.get_by_role("region", name="Tickers to test")
    basket.get_by_role("radio", name="Tickers").check()
    add_tickers(ticker_field(basket), EQUITIES)
    page.get_by_label("On the close of").fill(stack.market_end.isoformat())
    page.get_by_role("button", name="Rank the names").click()
    ranked = page.locator("app-ranked-list")
    expect(ranked).to_contain_text("best first", timeout=60_000)
    ranked.locator("button.row-toggle").first.click()
    expect(ranked).to_contain_text("The points add up to the score of 100.")
    v.check_page("ranking")
    v.check_touch_targets("ranking")

    # 3. The same version as a strategy.
    run = page.locator("app-factor-lab-run")
    start = stack.market_end.replace(year=stack.market_end.year - 1)
    run.get_by_label("From").fill(start.isoformat())
    run.get_by_label("To", exact=True).fill(stack.market_end.isoformat())
    run.get_by_label("Settings to try").fill("2")
    run.get_by_label("Why it should work").fill("Strong and calm names keep going for months.")
    run.get_by_label("What could go wrong").fill("A sharp turn in the market.")
    run.get_by_role("button", name="Start lab run").click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_contain_text(name)
    dialog.get_by_role("button", name="Start lab run").click()
    expect(run.get_by_role("region", name="Next step")).to_be_visible(timeout=JOB)
    # A person reads the ranking's name, never the text the strategy holds.
    expect(run).not_to_contain_text("ranking:{")

    # 4. An edit is a new version. The first one stays.
    page.get_by_label("Weight of", exact=False).first.fill("5")
    page.get_by_role("button", name="Save as version 2").click()
    versions = page.locator("app-ranking-versions")
    expect(versions.get_by_role("button", name="Bring back version 1")).to_be_visible()
    v.check_page("ranking-versions")
