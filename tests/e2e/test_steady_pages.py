"""Work pages that wait for their first reads never move (REQ-UX-PAGE-8).

``test_web_vitals.py`` holds the pages people open every day under 0.1 on a
phone. Data, Watchlists, System settings and a universe hold their first screen
until it is read, so they have a tighter limit, on a phone and on a desktop.
"""

from __future__ import annotations

from collections.abc import Callable

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import Visit
from tests.e2e.web_vitals import FAST_4G, OBSERVER, layout_shift, moved, throttle, vitals

pytestmark = pytest.mark.e2e

#: Made by the test: the stack has none.
UNIVERSE = "steady-members"
#: Name -> path, who opens it.
WORK_PAGES: dict[str, tuple[str, str]] = {
    "Data": ("/data", "admin"),
    "Watchlists": ("/watchlists", "trader"),
    "System settings": ("/ops/settings", "admin"),
    "Universe": (f"/universes/{UNIVERSE}-VIEWPORT", "admin"),
}
#: What still counts as steady: a rounding error, not a jump.
STEADY_CLS = 0.02
#: The stack's assistant model is down, and the line that says so would push
#: every page. These pages are measured on a healthy install.
NOTHING_DOWN = {"checked_at": "2026-01-01T00:00:00Z", "outages": []}


@pytest.fixture
def viewport(request: pytest.FixtureRequest) -> str:
    return request.param


def _make_universe(visit: Visit) -> None:
    body = {
        "id": f"{UNIVERSE}-{visit.viewport}",
        "name": "Steady members",
        "kind": "list",
        "tickers": ["AAA.US", "BBB.US", "CCC.US"],
    }
    made = visit.api("POST", "/api/universes", data=body)
    assert made.status in (201, 409), made.text()
    filled = visit.api("POST", f"/api/universes/{body['id']}/refresh", data={})
    assert filled.ok, filled.text()


@pytest.mark.parametrize("viewport", ["phone", "desktop"], indirect=True)
@pytest.mark.parametrize("name", list(WORK_PAGES))
def test_a_work_page_never_moves_while_it_loads(
    browse: Callable[..., Visit], stack, viewport: str, name: str
) -> None:
    path, role = WORK_PAGES[name]
    visit = browse(getattr(stack, role))
    if name == "Universe":
        _make_universe(visit)
    visit.context.route("**/api/status/outages", lambda route: route.fulfill(json=NOTHING_DOWN))
    page = visit.context.new_page()
    page.add_init_script(OBSERVER)
    throttle(page, FAST_4G).send("Network.clearBrowserCache")
    page.goto(path.replace("VIEWPORT", viewport))
    expect(page.locator("main h1").first).to_be_visible()
    page.wait_for_load_state("networkidle")
    page.wait_for_timeout(1000)
    shifts = vitals(page)["shifts"]
    score = layout_shift(shifts)
    assert score < STEADY_CLS, f"{name} shifts by {score:.3f} ({viewport}):\n{moved(shifts)}"
    visit.guard.assert_clean()
