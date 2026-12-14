"""Journey for REQ-QUAL-I18N-9: a trader switches the console to Greek.

In Profile, Display, the trader picks Ελληνικά. The page heading, the
navigation and the page language turn Greek at once, the choice survives a
reload, and Today names its day in Greek. Switching back to English brings
the English words back. Runs on desktop and on a 375px phone.

The switch is reachable from every page as well: English or Ελληνικά in the
account menu, Switch to Greek or English in the command palette, and an EN /
ΕΛ switch on the signed-out pages. Switching keeps what the person typed,
and the choice is kept on the account, so a new browser opens in it.
"""

from __future__ import annotations

import pyotp
import pytest
from playwright.sync_api import expect

from tests.e2e.test_journeys import enrol

pytestmark = pytest.mark.e2e

GREEK_WEEKDAYS = ("Δευτέρα", "Τρίτη", "Τετάρτη", "Πέμπτη", "Παρασκευή", "Σάββατο", "Κυριακή")


def test_a_trader_switches_the_console_to_greek(browse, stack, viewport):
    person = stack.add_person("trader", f"greek-{viewport}@e2e.test", "Greek Trader")
    person.totp_secret = pyotp.random_base32()
    enrol(stack, person)
    v = browse(person)
    page = v.page

    v.go("/profile")
    expect(page.get_by_role("heading", name="Display")).to_be_visible()
    language = page.get_by_role("radiogroup", name="Language")
    language.get_by_role("radio", name="Ελληνικά").click()

    expect(page.get_by_role("heading", name="Εμφάνιση")).to_be_visible()
    expect(page.locator("html")).to_have_attribute("lang", "el")
    expect(page.get_by_role("radiogroup", name="Γλώσσα")).to_be_visible()

    page.reload()
    expect(page.get_by_role("heading", name="Εμφάνιση")).to_be_visible()

    v.go("/")
    expect(page.get_by_role("heading", level=1)).to_have_text("Σήμερα")
    # The date line under the title names the weekday in Greek, never the browser's words.
    standfirst = page.locator("app-page-header .description")
    expect(standfirst).to_be_visible()
    assert any(day in standfirst.inner_text() for day in GREEK_WEEKDAYS)
    v.check_page("today-greek")

    v.go("/profile")
    page.get_by_role("radiogroup", name="Γλώσσα").get_by_role("radio", name="English").click()
    expect(page.get_by_role("heading", name="Display")).to_be_visible()
    expect(page.locator("html")).to_have_attribute("lang", "en")
    v.guard.assert_clean()


def test_signed_out_pages_switch_language_and_keep_what_was_typed(browse, viewport):
    v = browse()
    page = v.go("/login")
    page.get_by_label("Email").fill("someone@e2e.test")
    switch = page.get_by_role("group", name="Language")
    switch.get_by_role("button", name="Ελληνικά").click()
    expect(page.locator("html")).to_have_attribute("lang", "el")
    greek = page.get_by_role("group", name="Γλώσσα")
    expect(greek.get_by_role("button", name="Ελληνικά")).to_have_attribute("aria-pressed", "true")
    expect(greek.get_by_role("button", name="Ελληνικά")).to_have_attribute("lang", "el")
    # Nothing reloaded: the address typed before the switch is still there.
    expect(page.get_by_label("Email")).to_have_value("someone@e2e.test")
    v.check_page("login-greek")

    # The landing page offers the same switch, and this browser remembers it.
    page = v.go("/landing")
    expect(page.locator("html")).to_have_attribute("lang", "el")
    page.get_by_role("group", name="Γλώσσα").get_by_role("button", name="English").click()
    expect(page.locator("html")).to_have_attribute("lang", "en")
    v.guard.assert_clean()


def test_the_account_menu_and_palette_switch_and_the_account_remembers(browse, stack, viewport):
    person = stack.add_person("trader", f"switch-{viewport}@e2e.test", "Switch Trader")
    person.totp_secret = pyotp.random_base32()
    enrol(stack, person)
    v = browse(person)
    page = v.go("/profile#tokens")
    page.locator("#tokens").get_by_role("button", name="New token…").click()
    page.locator("#token-name").fill("half-typed draft")

    page.locator("button[data-account-button]").click()
    menu = page.locator("#account-menu")
    # The account is saved in the background: wait for that save, not a guess.
    with page.expect_response(
        lambda r: r.url.endswith("/api/auth/me/language") and r.request.method == "PUT"
    ):
        menu.get_by_role("radiogroup", name="Language").get_by_role(
            "radio", name="Ελληνικά"
        ).click()
    expect(page.locator("html")).to_have_attribute("lang", "el")
    expect(menu.get_by_role("button", name="Αποσύνδεση")).to_be_visible()
    # The form keeps the draft: the page re-rendered in place, nothing reloaded.
    expect(page.locator("#token-name")).to_have_value("half-typed draft")
    assert v.api("GET", "/api/auth/me").json()["language"] == "el"
    page.keyboard.press("Escape")

    # A new browser, with nothing stored, opens in the account's language.
    other = browse()
    page2 = other.go("/login")
    expect(page2.locator("html")).to_have_attribute("lang", "en")
    page2.get_by_label("Email").fill(person.email)
    page2.get_by_label("Password").fill(person.password)
    page2.get_by_role("button", name="Sign in").click()
    page2.get_by_role("textbox", name="Code").fill(person.code())
    page2.get_by_role("button", name="Continue").click()
    expect(page2.locator("html")).to_have_attribute("lang", "el")
    expect(page2.get_by_role("heading", level=1)).to_have_text("Σήμερα")

    # The command palette offers the way back, in the console language.
    page2.keyboard.press("Control+k")
    palette = page2.get_by_role("dialog")
    palette.get_by_role("combobox").fill("english")
    # The account is saved in the background: wait for that save, not a guess.
    with page2.expect_response(
        lambda r: r.url.endswith("/api/auth/me/language") and r.request.method == "PUT"
    ):
        palette.get_by_role("option", name="Αλλαγή σε αγγλικά").click()
    expect(page2.locator("html")).to_have_attribute("lang", "en")
    expect(page2.get_by_role("heading", level=1)).to_have_text("Today")
    assert other.api("GET", "/api/auth/me").json()["language"] == "en"
    v.guard.assert_clean()
    other.guard.assert_clean()
