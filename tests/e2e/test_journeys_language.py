"""Journey for REQ-QUAL-I18N-9: a trader switches the console to Greek.

In Profile, Display, the trader picks Ελληνικά. The page heading, the
navigation and the page language turn Greek at once, the choice survives a
reload, and Today names its day in Greek. Switching back to English brings
the English words back. Runs on desktop and on a 375px phone.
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
