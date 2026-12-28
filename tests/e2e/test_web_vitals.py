"""What a phone sees while a page loads, on a slow CPU and a real link's
speed. These fail the build, because a browser measures them the same way
every time. Timings live in ``perf_check.py``, which only warns.

- nothing jumps as data arrives (REQ-UX-PAGE-8),
- Today's first screen needs at most 3 API calls (REQ-API-MOB-1),
- a slow API shows a loading state, never a blank page (REQ-OPS-PERF-9).
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import Page, Request, Route, expect

from tests.e2e.conftest import CONSOLE_EVENTS, Visit
from tests.e2e.perf_check import MAIN_PAGES
from tests.e2e.web_vitals import FAST_4G, OBSERVER, layout_shift, moved, throttle, vitals

pytestmark = pytest.mark.e2e

#: Google's "good" bound (https://web.dev/articles/cls).
CLS_BUDGET = 0.1

#: The operator pages that must open over Tailscale: name, path.
OPERATOR_PAGES = {
    "Health": "/health",
    "Schedule": "/ops/schedule",
    "Halts": "/ops/halts/all",
}


#: What ``/api/status/outages`` says while nothing is down.
NOTHING_DOWN = {"checked_at": "2026-01-01T00:00:00Z", "outages": []}


def without_outages(stream: str) -> str:
    """Today's first screen stream with the outages read answered as
    :data:`NOTHING_DOWN`. Today reads the outages over that stream, so a
    route on ``/api/status/outages`` alone never reaches it."""
    lines = stream.splitlines(keepends=True)
    for i, line in enumerate(lines):
        if not line.startswith("data:"):
            continue
        event = json.loads(line[5:])
        if isinstance(event, dict) and event.get("path") == "/api/status/outages":
            if event.get("body") is not None:
                event["body"] = NOTHING_DOWN
            ending = line[len(line.rstrip("\r\n")) :]
            lines[i] = "data: " + json.dumps(event) + ending
    return "".join(lines)


def _nothing_down(visit: Visit) -> None:
    """The stack's assistant model is a fake on a dead port, so once Stonks
    has checked it, every page gains the line that says a part is down. That
    line may push the page: these pages are measured with nothing down."""
    visit.context.route("**/api/status/outages", lambda route: route.fulfill(json=NOTHING_DOWN))

    def first_screen(route: Route) -> None:
        answer = route.fetch()
        route.fulfill(response=answer, body=without_outages(answer.text()))

    visit.context.route("**/api/console/first-screen*", first_screen)


@pytest.fixture
def viewport() -> str:
    """Phones only: the requirements name a phone."""
    return "phone"


def _open(visit: Visit, path: str) -> Page:
    """A cold, throttled load of ``path`` in a new tab of the same person."""
    page = visit.context.new_page()
    page.add_init_script(OBSERVER)
    cdp = throttle(page, FAST_4G)
    cdp.send("Network.clearBrowserCache")
    page.goto(path)
    return page


@pytest.mark.parametrize("name", list(MAIN_PAGES))
def test_nothing_jumps_while_a_main_page_loads(
    browse: Callable[..., Visit], stack, name: str
) -> None:
    visit = browse(stack.trader)
    _nothing_down(visit)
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


def test_the_outages_read_on_todays_stream_says_nothing_is_down() -> None:
    down = {"checked_at": "2026-12-18T10:00:00Z", "outages": [{"key": "assistant"}]}
    stream = (
        'event: start\r\ndata: {"paths": ["/api/status/outages"]}\r\n\r\n'
        f"event: read\r\ndata: {json.dumps({'path': '/api/status/outages', 'body': down})}\r\n\r\n"
        'event: read\r\ndata: {"path": "/api/pnl", "body": {"x": 1}}\r\n\r\n'
        'event: skip\r\ndata: {"path": "/api/status/outages", "body": null}\r\n\r\n'
        "event: end\r\ndata: {}\r\n\r\n"
    )
    out = without_outages(stream)
    events = [json.loads(x[5:]) for x in out.splitlines() if x.startswith("data:")]
    assert events[1] == {"path": "/api/status/outages", "body": NOTHING_DOWN}
    assert events[2] == {"path": "/api/pnl", "body": {"x": 1}}
    assert events[3] == {"path": "/api/status/outages", "body": None}
    assert out.count("\r\n\r\n") == stream.count("\r\n\r\n")


def test_the_lab_form_does_not_push_the_page_when_strategies_come_late(
    browse: Callable[..., Visit], stack
) -> None:
    """On a busy server the strategy list comes after the first paint. The
    form that grows from it must not push Result and the footer away."""
    visit = browse(stack.trader)
    _nothing_down(visit)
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
    _nothing_down(visit)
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
