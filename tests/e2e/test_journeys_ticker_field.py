"""Journeys for the console's one ticker field (``<app-ticker-input>``):

- a trader types part of a ticker, picks a suggestion, then adds every
  member of an index through Add from (the canned source serves the S&P 500
  with the three equities, so no vendor is called),
- a trader saves the field's tickers as a new list of their own with Save
  as list, then adds that list into another form's field through Add from,
  My lists.

Each test runs on desktop and on a 375px phone.
"""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.conftest import Visit
from tests.e2e.ticker_field import add_tickers, chip, field_host, ticker_field

pytestmark = pytest.mark.e2e


def _lab_run_form(v: Visit) -> Page:
    page = v.go("/lab")
    page.locator("#lab-view-advanced").click()
    page.get_by_role("tab", name="Lab run").click()
    expect(page.locator("#lab-panel-lab_run")).to_be_visible()
    return page


def test_a_trader_picks_a_suggestion_then_adds_a_whole_index(browse, stack, viewport):
    v: Visit = browse(stack.trader)
    page = _lab_run_form(v)
    field = page.locator("#lr-tickers-input")
    host = field_host(field)

    # Part of a ticker: ranked suggestions, then a pick makes a chip.
    field.fill("aa")
    option = page.locator("#lr-tickers-suggestions").get_by_role(
        "option", name=re.compile(r"^AAA\.US")
    )
    expect(option).to_be_visible()
    v.check_page("ticker-field-suggestions")
    option.click()
    expect(chip(field, "AAA.US")).to_be_visible()
    expect(field).to_have_value("")
    # Leave the field (on a phone this closes its full-screen panel).
    field.press("Tab")

    # Add from, Index: the S&P 500 holds the three canned equities.
    host.get_by_role("button", name="Add a list or index").click()
    sheet = page.get_by_role("dialog", name="Add tickers from")
    expect(sheet).to_be_visible()
    sheet.get_by_role("tab", name="Index").click()
    sheet.get_by_role("radio", name=re.compile(r"^S&P 500")).click()
    # Not stored yet, it says the fetch uses data calls; once stored, it shows the count.
    add = sheet.get_by_role("button", name=re.compile(r"^(Fetch and add S&P 500|Add 3 tickers)$"))
    expect(add).to_be_enabled()
    v.check_page("ticker-field-add-from-index")
    add.click()
    expect(sheet).to_be_hidden(timeout=30_000)
    for t in ("AAA.US", "BBB.US", "CCC.US"):
        expect(chip(field, t)).to_be_visible()
    expect(host.locator(".ti-notice")).to_contain_text(
        "Added 2 from S&P 500, 1 already in the list."
    )
    v.guard.assert_clean()


def test_a_trader_saves_a_list_and_adds_it_into_another_form(browse, stack, viewport):
    v: Visit = browse(stack.trader)
    name = f"Growth leaders {viewport}"
    page = _lab_run_form(v)
    field = page.locator("#lr-tickers-input")
    host = field_host(field)
    add_tickers(field, ["AAA.US", "BBB.US"])

    # Save as list: named inline, no navigation.
    host.get_by_role("button", name="Save as list").click()
    host.get_by_label("List name").fill(name)
    host.get_by_role("button", name="Save 2 tickers").click()
    expect(host.locator(".ti-notice")).to_contain_text(f"Saved 2 tickers to {name}.")
    expect(page).to_have_url(re.compile(r"/lab"))

    # Another form: a new list universe, filled from My lists.
    page = v.go("/universes")
    page.get_by_role("button", name="New universe").click()
    other = ticker_field(page)
    field_host(other).get_by_role("button", name="Add a list or index").click()
    sheet = page.get_by_role("dialog", name="Add tickers from")
    expect(sheet.get_by_role("tab", name="My lists")).to_have_attribute("aria-selected", "true")
    sheet.get_by_role("radio", name=re.compile(rf"^{re.escape(name)}")).click()
    v.check_page("ticker-field-add-from-list")
    sheet.get_by_role("button", name="Add 2 tickers").click()
    expect(sheet).to_be_hidden()
    expect(chip(other, "AAA.US")).to_be_visible()
    expect(chip(other, "BBB.US")).to_be_visible()
    expect(field_host(other).locator(".ti-notice")).to_contain_text(f"Added 2 from {name}.")

    # The list is one of the person's own, on the server.
    lists = v.api("GET", "/api/watchlists").json()["items"]
    saved = next(w for w in lists if w["name"] == name)
    assert saved["tickers"] == ["AAA.US", "BBB.US"]
    v.guard.assert_clean()
