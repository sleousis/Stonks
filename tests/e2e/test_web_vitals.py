"""What a phone sees while a page loads, on a slow CPU and a real link's
speed. These fail the build, because a browser measures them the same way
every time. Timings live in ``perf_check.py``, which only warns.

- nothing jumps as data arrives (REQ-UX-PAGE-8),
- Today's first screen needs at most 3 API calls (REQ-API-MOB-1),
- a slow API shows a loading state, never a blank page (REQ-OPS-PERF-9).
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import Page, Request, Route, expect

from tests.e2e.conftest import CONSOLE_EVENTS, Visit, serve_stack
from tests.e2e.perf_check import MAIN_PAGES
from tests.e2e.serve import MODEL_UP_ENV
from tests.e2e.stack import Stack, scheduler_alive
from tests.e2e.test_journeys_ux_shell import _tickets as wait_for_ok
from tests.e2e.web_vitals import (
    FAST_4G,
    OBSERVER,
    Link,
    layout_shift,
    moved,
    throttle,
    vitals,
)

pytestmark = pytest.mark.e2e

#: Google's "good" bound (https://web.dev/articles/cls).
CLS_BUDGET = 0.1

#: The operator pages that must open over Tailscale: name, path.
OPERATOR_PAGES = {
    "Health": "/health",
    "Schedule": "/ops/schedule",
    "Halts": "/ops/halts/all",
}


#: The pages that wait for all their reads before they draw (REQ-UX-PAGE-8):
#: nothing on them moves, on a phone or a desktop. Name -> path, who reads it.
STEADY_PAGES: dict[str, tuple[str, str | None]] = {
    "Today": ("/", "trader"),
    "Calendar": ("/calendar", "trader"),
    "Schedule": ("/ops/schedule", "admin"),
    "Health": ("/health", "admin"),
    "Halts": ("/ops/halts/all", "admin"),
    "Universes": ("/universes", "admin"),
    "Broker connections": ("/connections", "trader"),
    "Risk": ("/insights/risk", "trader"),
    "Deposits and withdrawals": ("/insights/cash-flows", "trader"),
    "P&L calendar": ("/journal?tab=calendar", "trader"),
    "Intraday engine": ("/live", "admin"),
    "Data quality": ("/ops/data-quality", "admin"),
    "Terms": ("/legal/terms", None),
    "Privacy notice": ("/legal/privacy", None),
    "Risk notice": ("/legal/risk", None),
}
#: What still counts as steady on those: a rounding error, not a jump.
STEADY_CLS = 0.02


@pytest.fixture(scope="module")
def stack(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Stack]:
    """A healthy install: the scheduler checks in and the model answers. On the
    shared stack both are down, and the line that says so pushes every page.
    Nothing between the server and the browser is changed, so a page loads
    here as it does for a person: Today's first screen comes in pieces. Two
    orders wait for the trader's OK, the tallest block that opens Today."""
    for built in serve_stack(tmp_path_factory, name="steady", env={MODEL_UP_ENV: "1"}):
        closes = datetime.now(UTC) + timedelta(days=2)
        wait_for_ok(built, built.trader_portfolio, ["AAA.US", "BBB.US"], closes=closes)
        with scheduler_alive(built):
            yield built


@pytest.fixture
def viewport(request: pytest.FixtureRequest) -> str:
    """A phone, which the requirements name, unless a test asks for a desktop too."""
    return getattr(request, "param", "phone")


def _open(visit: Visit, path: str, link: Link | None = FAST_4G) -> Page:
    """A cold, throttled load of ``path`` in a new tab of the same person."""
    page = visit.context.new_page()
    page.add_init_script(OBSERVER)
    cdp = throttle(page, link)
    cdp.send("Network.clearBrowserCache")
    page.goto(path)
    return page


@pytest.mark.parametrize("name", list(MAIN_PAGES))
def test_nothing_jumps_while_a_main_page_loads(
    browse: Callable[..., Visit], stack, name: str
) -> None:
    visit = browse(stack.trader)
    page = _open(visit, MAIN_PAGES[name])
    expect(page.locator("main#main h1")).to_be_visible()
    page.wait_for_load_state("networkidle")
    # Late blocks (deferred cards, web fonts) land within a second.
    page.wait_for_timeout(1000)
    expect(page.locator("[data-notice='outage']")).to_have_count(0)
    shifts = vitals(page)["shifts"]
    score = layout_shift(shifts)
    assert score < CLS_BUDGET, f"{name} shifts by {score:.3f}:\n{moved(shifts)}"
    visit.guard.assert_clean()


@pytest.mark.parametrize("viewport", ["phone", "desktop"], indirect=True)
@pytest.mark.parametrize("name", list(STEADY_PAGES))
def test_a_page_that_waits_for_its_data_never_moves(
    browse: Callable[..., Visit], stack: Stack, viewport: str, name: str
) -> None:
    path, role = STEADY_PAGES[name]
    visit = browse(None if role is None else getattr(stack, role))
    # As a person has it: the event stream is open, and the server is near, so
    # the page draws first and its data comes after. On a slow line the first
    # screen's data overtakes the code, and a page that jumps looks steady.
    visit.context.unroute(CONSOLE_EVENTS)
    visit.page.close()
    page = _open(visit, path, link=None)
    expect(page.locator("main h1").first).to_be_visible()
    # The stream stays open, so "networkidle" never comes. A first view waits
    # five seconds at most, and what it builds then reads once more.
    page.wait_for_timeout(6000)
    expect(page.locator("app-first-view > app-loading-state")).to_have_count(0)
    expect(page.locator("[data-notice='outage']")).to_have_count(0)
    shifts = vitals(page)["shifts"]
    score = layout_shift(shifts)
    assert score < STEADY_CLS, f"{name} shifts by {score:.3f} ({viewport}):\n{moved(shifts)}"
    visit.guard.assert_clean()


@pytest.mark.parametrize("viewport", ["phone", "desktop"], indirect=True)
def test_today_waits_for_the_orders_that_need_an_ok(
    browse: Callable[..., Visit], stack: Stack, viewport: str
) -> None:
    """Behind a proxy that does not stream, Today asks for each answer on its
    own, and the orders that wait can come last. Their block opens the page, so
    nothing may stand below its place before."""
    visit = browse(stack.trader)
    held: list[Route] = []
    visit.context.route("**/api/console/first-screen*", lambda route: route.fulfill(status=204))
    visit.context.route(re.compile(r"/api/tickets(\?|$)"), lambda route: held.append(route))
    visit.page.close()
    page = _open(visit, "/", link=None)
    expect(page.locator("main h1").first).to_be_visible()
    page.wait_for_timeout(2000)
    assert held, "Today did not ask for the orders that wait"
    for route in held:
        route.continue_()
    expect(page.get_by_role("heading", name="Waiting for you")).to_be_visible()
    page.wait_for_timeout(1500)
    shifts = vitals(page)["shifts"]
    score = layout_shift(shifts)
    assert score < STEADY_CLS, f"Today shifts by {score:.3f} ({viewport}):\n{moved(shifts)}"
    visit.guard.assert_clean()


def test_the_lab_form_does_not_push_the_page_when_strategies_come_late(
    browse: Callable[..., Visit], stack
) -> None:
    """On a busy server the strategy list comes after the first paint. The
    form that grows from it must not push Result and the footer away."""
    visit = browse(stack.trader)
    held: list[Route] = []
    visit.context.route("**/api/catalog/strategies*", lambda route: held.append(route))
    page = _open(visit, "/lab")
    main = page.locator("main#main")
    expect(main.locator("h1")).to_be_visible()
    expect(main.locator(".form-panel app-loading-state")).to_be_visible()
    page.wait_for_timeout(1500)
    assert held, "the Lab did not ask for the strategies"
    for route in held:
        route.continue_()
    expect(main.locator("app-simple-test-form")).to_be_visible()
    page.wait_for_timeout(1000)
    shifts = vitals(page)["shifts"]
    score = layout_shift(shifts)
    assert score < CLS_BUDGET, f"Lab shifts by {score:.3f}:\n{moved(shifts)}"
    visit.guard.assert_clean()


def test_the_footer_waits_below_the_fold_while_a_page_is_short(
    browse: Callable[..., Visit], stack
) -> None:
    """On a busy server the trades come after the first paint. Until then the
    journal is short, and the footer must not stand in view to be pushed out
    of it when they come."""
    visit = browse(stack.trader)
    held: list[Route] = []
    visit.context.route("**/api/journal/**", lambda route: held.append(route))
    page = _open(visit, "/journal")
    expect(page.locator("main#main h1")).to_be_visible()
    footer = page.locator("footer.app-footer")
    expect(footer).to_be_attached()
    page.wait_for_timeout(1500)
    assert held, "the journal did not ask for its trades"
    top = footer.evaluate("el => el.getBoundingClientRect().top")
    assert top >= page.evaluate("innerHeight"), f"the footer stands in view at {top:.0f} px"
    # Later reads go straight through.
    visit.context.unroute("**/api/journal/**")
    for route in held:
        route.continue_()
    page.wait_for_timeout(1500)
    shifts = vitals(page)["shifts"]
    score = layout_shift(shifts)
    assert score < CLS_BUDGET, f"Journal shifts by {score:.3f}:\n{moved(shifts)}"
    visit.guard.assert_clean()


def test_today_loads_in_at_most_three_api_calls(browse: Callable[..., Visit], stack) -> None:
    visit = browse(stack.trader)
    visit.context.unroute(CONSOLE_EVENTS)
    page = visit.context.new_page()
    # One tab, like a phone: the other one would hold the event stream, and
    # tell this one to read everything again whenever it reconnects.
    visit.page.close()
    calls: list[Request] = []
    page.on("request", lambda r: calls.append(r) if urlsplit(r.url).path[:5] == "/api/" else None)
    page.goto("/")
    expect(page.get_by_role("heading", name="Strategies I follow")).to_be_attached()
    # The event stream stays open, so "networkidle" never comes. It connects
    # last, and whatever it makes the page read again would follow at once.
    page.wait_for_timeout(3000)
    # The sign of life loads nothing: a quiet page sends it every 3 s, so how
    # many fall in this window only says how slow the runner is (REQ-QUAL-RES-12).
    calls = [r for r in calls if urlsplit(r.url).path != "/api/health"]
    paths = [urlsplit(r.url).path for r in calls]
    assert len(calls) <= 3, "Today asked for:\n" + "\n".join(r.url for r in calls)
    assert "/api/console/first-screen" in paths
    size = 0
    for call in calls:
        if urlsplit(call.url).path == "/api/console/events":
            continue  # open for as long as the page is
        size += call.sizes()["responseBodySize"]
    assert 0 < size < 200_000, f"Today read {size} bytes"


@pytest.mark.parametrize("name", list(OPERATOR_PAGES))
def test_a_slow_api_shows_a_loading_state_never_a_blank_page(
    browse: Callable[..., Visit], stack, name: str
) -> None:
    visit = browse(stack.admin)
    held: list[Route] = []
    slow = True

    def hold(route: Route) -> None:
        # Who is asking is known. Everything the page itself reads hangs.
        if not slow or re.search(r"/api/auth/", route.request.url):
            route.continue_()
        else:
            held.append(route)

    page = visit.context.new_page()
    page.route(re.compile(r".*/api/(?!console/events).*"), hold)
    started = time.monotonic()
    page.goto(OPERATOR_PAGES[name])
    main = page.locator("main#main")
    expect(main.locator("h1")).to_be_visible()
    expect(main.get_by_role("status").first).to_be_visible()
    assert time.monotonic() - started < 10
    assert held, "the page read nothing, so nothing was slow"
    expect(page.locator("app-session-strip .strip")).to_be_visible()
    # The answers arrive: the page fills in.
    slow = False
    for route in held:
        route.continue_()
    # A closed sheet may still hold its own, which nobody sees.
    expect(main.locator("app-loading-state").filter(visible=True)).to_have_count(0)
    visit.guard.assert_clean()
