"""Regular investing (REQ-LEAD-PLAN-1, -7, REQ-LEAD-EASE-2) on desktop and on
a phone: make a plan on a simulated portfolio, read what its next date does,
change how often it runs and end it. Both pages pass axe, and on a phone
nothing scrolls sideways and every control is 44px, in English and in Greek,
also when a line says why nothing can be bought for it."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

import pytest
from playwright.sync_api import expect

from stonks.accounts import PortfolioRepository, Scope
from stonks.accounts.users import UserRepository
from stonks.store.state import SqliteState
from tests.e2e.conftest import Visit
from tests.e2e.test_journeys_account import fresh_person, sign_in

pytestmark = pytest.mark.e2e


def _language(v: Visit, language: str) -> None:
    """The console in ``language``, for the account and for this browser."""
    assert v.api("PUT", "/api/auth/me/language", data={"language": language}).ok
    v.page.evaluate("l => localStorage.setItem('stonks.language', l)", language)
    v.page.reload()
    expect(v.page.locator("html")).to_have_attribute("lang", language)


def test_a_plan_is_made_changed_and_ended(browse, stack, viewport):
    person = fresh_person(stack, "trader", f"plans.{viewport}@example.com", "Pat Plans")
    with SqliteState(stack.data_dir / "state.sqlite") as state:
        user = UserRepository(state).get(person.user_id)
        PortfolioRepository(state).create(Scope.for_user(user), name="Rainy day")
    first = (datetime.now(UTC) + timedelta(days=9)).date()

    v = sign_in(browse, person)
    page = v.go("/plans")
    expect(page.get_by_role("heading", level=1)).to_have_text("Regular investing")
    expect(page.get_by_text("No plans yet")).to_be_visible()
    v.check_page("plans")
    page.get_by_label("Amount each time").fill("60")
    page.get_by_label("First date").fill(first.isoformat())
    page.locator("#plan-portfolio").select_option(label="Rainy day")
    page.get_by_label("Ticker 1", exact=True).fill("AAA.US")
    page.get_by_role("radio", name="On a simulated portfolio").click()
    page.get_by_label("Name").fill("Monthly mix")
    page.get_by_role("button", name="Save plan").click()

    expect(page).to_have_url(re.compile(r"/plans/pln_"))
    expect(page.get_by_role("heading", level=1)).to_have_text("Monthly mix")
    expect(page.get_by_text("What it costs")).to_be_visible()
    expect(page.get_by_text("No date has come yet.")).to_be_visible()
    expect(page.get_by_text("one share costs more than the money for it")).to_be_visible()
    v.check_page("plan")
    _language(v, "el")
    expect(page.get_by_role("heading", name="Επόμενη ημερομηνία")).to_be_visible()
    v.check_page("plan-el")
    _language(v, "en")

    page.get_by_role("button", name="Change amount or timing").click()
    page.get_by_role("radio", name="Weekly").click()
    page.get_by_role("button", name="Save the change").click()
    page.get_by_role("dialog").get_by_role("button", name="Save the change").click()
    expect(page.get_by_role("button", name="Save the change")).to_have_count(0)
    plan_id = page.url.rsplit("/", 1)[-1]
    plan = v.api("GET", f"/api/plans/{plan_id}").json()
    assert plan["terms"]["cadence"] == "weekly" and plan["version"] == 2
    assert plan["next"]["due_date"] == first.isoformat()

    page.get_by_role("button", name="End", exact=True).click()
    page.get_by_role("dialog").get_by_role("button", name=re.compile("End")).click()
    expect(page.get_by_text("This plan has ended.")).to_be_visible()
