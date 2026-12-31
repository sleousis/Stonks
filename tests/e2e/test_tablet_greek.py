"""The bar under the top bar holds the portfolio, the market, the scheduler
note and Stop trading. In Greek they were wider than a 768 px tablet, and
every page scrolled sideways (REQ-QUAL-I18N-6)."""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

pytestmark = pytest.mark.e2e


def test_no_page_scrolls_sideways_on_a_tablet_in_greek(browse, stack, viewport):
    if viewport != "desktop":
        pytest.skip("one run, at its own width")
    v = browse(stack.admin)  # only admins see the scheduler note
    page = v.page
    page.set_viewport_size({"width": 768, "height": 900})
    assert v.api("PUT", "/api/auth/me/language", data={"language": "el"}).ok
    try:
        page.evaluate("() => localStorage.setItem('stonks.language', 'el')")
        for path in ("/going-live", "/watchlists", "/plans"):
            v.go(path)
            expect(page.locator("html")).to_have_attribute("lang", "el")
            expect(page.locator("app-session-strip a.stopped")).to_be_visible()
            expect(page.locator("app-session-strip .stop")).to_be_in_viewport(ratio=1)
            assert page.evaluate("() => document.documentElement.scrollWidth") <= 768, path
    finally:
        # The admin is shared by the whole run.
        assert v.api("PUT", "/api/auth/me/language", data={"language": "en"}).ok
