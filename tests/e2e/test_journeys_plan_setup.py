"""A monthly plan in four short screens on a 360 px phone, in at most 12 taps
(REQ-LEAD-EASE-1). Every tap counts, and so does every key of the on-screen
keyboard. Each screen passes axe and never scrolls sideways, in English and
in Greek."""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import Locator, expect

from stonks.accounts import PortfolioRepository, Scope
from stonks.accounts.users import UserRepository
from stonks.store.state import SqliteState
from tests.e2e.test_journeys_account import fresh_person, sign_in

pytestmark = pytest.mark.e2e

MOST_TAPS = 12


class Finger:
    """Taps and types, and counts both."""

    def __init__(self) -> None:
        self.taps = 0

    def tap(self, target: Locator) -> None:
        target.click()
        self.taps += 1

    def type(self, target: Locator, text: str) -> None:
        target.press_sequentially(text)
        self.taps += len(text)


@pytest.mark.parametrize("language", ["en", "el"])
def test_a_monthly_plan_takes_at_most_twelve_taps(browse, stack, viewport, language):
    if viewport != "phone":
        pytest.skip("the taps are counted on a phone")
    person = fresh_person(stack, "trader", f"setup.{language}@example.com", "Sam Setup")
    with SqliteState(stack.data_dir / "state.sqlite") as state:
        user = UserRepository(state).get(person.user_id)
        PortfolioRepository(state).create(Scope.for_user(user), name="Rainy day")

    v = sign_in(browse, person)
    v.page.set_viewport_size({"width": 360, "height": 740})
    assert v.api("PUT", "/api/auth/me/language", data={"language": language}).ok
    v.page.evaluate("l => localStorage.setItem('stonks.language', l)", language)
    page = v.go("/plans")
    expect(page.locator("html")).to_have_attribute("lang", language)
    finger = Finger()

    finger.tap(page.locator("a[href='/plans/new']"))
    forward = page.locator("app-plan-setup-page .actions button[type=submit]")
    expect(page.locator("#setup-amount")).to_be_visible()
    v.check_page(f"plan-setup-1-{language}")
    finger.tap(page.locator("app-plan-setup-page .amounts button").nth(1))
    finger.tap(forward)

    expect(page.locator("#setup-first")).to_be_visible()
    v.check_page(f"plan-setup-2-{language}")
    finger.tap(forward)

    field = page.locator("app-plan-setup-page [role=combobox]")
    v.check_page(f"plan-setup-3-{language}")
    finger.tap(field)
    finger.type(field, "AAA")
    finger.tap(page.get_by_role("option").filter(has_text="AAA.US").first)
    done = page.locator("app-plan-setup-page .ti-sheet-head button")
    if done.is_visible():
        finger.tap(done)
    finger.tap(forward)

    expect(page.locator("app-plan-setup-page .summary")).to_contain_text("AAA.US")
    v.check_page(f"plan-setup-4-{language}")
    finger.tap(forward)

    expect(page).to_have_url(re.compile(r"/plans/pln_"))
    assert finger.taps <= MOST_TAPS, f"{finger.taps} taps"
    plan = v.api("GET", f"/api/plans/{page.url.rsplit('/', 1)[-1]}").json()
    assert plan["terms"]["cadence"] == "monthly"
    assert plan["terms"]["amount"] == 100
    assert plan["terms"]["target"]["weights"] == {"AAA.US": 1.0}
