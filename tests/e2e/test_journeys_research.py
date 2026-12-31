"""Journeys for the research screens (roadmap 22.2, 22.3, 22.5, 22.9):

- a trader finds a factor in the library, reads it, ranks names by it on a
  date, and checks a formula of their own,
- a trader compares many factors at once and can open the comparison again,
- the research sessions page explains how sessions start when there are none.

Each test runs on desktop and on a 375px phone (the ``viewport`` fixture).
"""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import Visit
from tests.e2e.fake_market import EQUITIES
from tests.e2e.ticker_field import add_tickers, ticker_field

pytestmark = pytest.mark.e2e


def test_a_trader_reads_a_factor_and_checks_a_formula(browse, stack, viewport):
    v: Visit = browse(stack.trader)
    page = v.go("/lab/factors")
    expect(page.get_by_role("heading", name="Factor library")).to_be_visible()
    table = page.locator("app-data-table")
    # The description leads each row; the id sits in the row detail.
    mom = v.api("GET", "/api/factors/mom_12_1").json()["description"]
    rev = v.api("GET", "/api/factors/reversal_1m").json()["description"]
    mom_text = re.compile(re.escape(mom), re.I)
    rev_text = re.compile(re.escape(rev), re.I)
    expect(table).to_contain_text(mom_text)
    v.check_page("factors")

    # Narrow to the classic set, then search. F59: on phones the filters
    # sit behind one Filters button.
    v.open_filters()
    page.locator("#factor-set").select_option("classic")
    expect(page).to_have_url(re.compile(r"set=classic"))
    page.locator("#factor-search").fill("reversal")
    expect(table).to_contain_text(rev_text)
    expect(table).not_to_contain_text(mom_text)

    # One factor: what it measures, then its values on the last market day.
    page.locator("#factor-search").fill("")
    # The row's link reads the factor's description; the id sits in the detail.
    mom_link = re.compile(rf"^\s*{re.escape(mom)}\s*$", re.I)
    table.get_by_role("link", name=mom_link).first.click()
    # R23: the description is the page title (first letter capitalised), the
    # id a small tag under it in the page header.
    about = v.api("GET", "/api/factors/mom_12_1").json()
    title = page.get_by_role("heading", level=1)
    expect(title).to_have_text(re.compile(re.escape(about["description"]), re.I))
    expect(page.locator("app-page-header .id-tag")).to_have_text("mom_12_1")
    expect(page.get_by_text("Higher is better")).to_be_visible()
    # One basket at the top, shared by Values, Tear sheet and Test as a strategy.
    basket = page.get_by_role("region", name="Tickers to test")
    basket.get_by_role("radio", name="Tickers").check()
    add_tickers(ticker_field(basket), EQUITIES)
    values = page.locator("section", has=page.get_by_role("heading", name="Values on a date"))
    values.get_by_label("On the close of").fill(stack.market_end.isoformat())
    values.get_by_role("button", name="Show values").click()
    expect(values.locator("app-data-table")).to_contain_text(EQUITIES[0])
    v.check_page("factor-detail")

    # A formula of your own, checked as you type.
    page.get_by_text("Show formula").click()
    page.get_by_role("link", name="Edit as a formula").click()
    expect(page.get_by_role("heading", name="Your formula")).to_be_visible()
    status = page.locator("#formula-status")
    expect(status).to_contain_text("Looks good.")
    page.locator("#formula-text").fill("Ref($close, -1)")
    expect(status).not_to_contain_text("Looks good.")
    page.locator("#formula-text").fill("$close / Ref($close, 20) - 1")
    expect(status).to_contain_text("20 bars")
    expect(page.get_by_role("heading", name="Tear sheet")).to_be_visible()
    v.check_page("factor-formula")
    v.guard.assert_clean()


def test_research_sessions_start_empty_with_a_start_form(browse, stack, viewport):
    v: Visit = browse(stack.trader)
    page = v.go("/lab/research")
    expect(page.get_by_role("heading", level=1)).to_be_visible()
    expect(page.get_by_role("link", name="Research sessions")).to_have_attribute(
        "aria-current", "page"
    )
    expect(page.get_by_label("What to look for")).to_be_visible()
    expect(page.get_by_text("No research sessions yet")).to_be_visible()
    v.check_page("research-sessions")
    v.guard.assert_clean()


def test_a_trader_compares_many_factors(browse, stack, viewport):
    """REQ-UNIV-FAC-21: the comparison is a job with its own link. Three
    names are too few to judge a factor, and the page says so."""
    v: Visit = browse(stack.trader)
    universe = f"few_{viewport}"
    body = {"id": universe, "kind": "list", "name": universe, "spec": {"tickers": list(EQUITIES)}}
    made = v.api("POST", "/api/universes", data=body)
    assert made.ok, made.text()
    filled = v.api("POST", f"/api/universes/{universe}/refresh", data={})
    assert filled.ok, filled.text()
    for _ in range(60):
        if v.api("GET", f"/api/jobs/{filled.json()['id']}").json()["status"] == "succeeded":
            break
        v.page.wait_for_timeout(500)
    page = v.go("/lab/factors")
    page.get_by_role("link", name="Compare factors").click()
    expect(page.get_by_role("heading", level=1, name="Compare factors")).to_be_visible()
    expect(page.get_by_label("Well-known signals")).to_be_checked()
    v.check_page("factor-bench")
    v.check_touch_targets("factor-bench")

    page.get_by_role("button", name="Compare the factors").click()
    expect(page.get_by_text("Pick a universe.")).to_be_visible()
    page.locator("#fb-universe").select_option(universe)
    page.locator("#fb-start").fill(
        stack.market_end.replace(year=stack.market_end.year - 1).isoformat()
    )
    page.locator("#fb-end").fill(stack.market_end.isoformat())
    page.get_by_role("button", name="Compare the factors").click()
    expect(page).to_have_url(re.compile(r"\?job="))
    result = page.locator("app-bench-result")
    expect(result).to_contain_text("Not enough data to compare factors", timeout=60_000)

    page.reload()
    expect(result).to_contain_text("Not enough data to compare factors")
