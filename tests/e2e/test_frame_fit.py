"""The frame fits every width and language: the session rail and the day spine.

- nothing on the rail leaves the screen or covers its neighbour from 768 to
  1440 px, in English and Greek, with the scheduler running and stopped, and
  Stop trading can always be pressed (REQ-UX-SHELL-18);
- the day spine shows only labels that fit (REQ-UX-SHELL-19);
- an order that starts to wait is said once (REQ-UX-A11Y-15).
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from playwright.sync_api import Page, expect

from stonks.store.state import SqliteState
from tests.e2e import frame
from tests.e2e.conftest import CONSOLE_EVENTS, Visit, serve_stack
from tests.e2e.stack import Stack
from tests.e2e.test_accessibility import _settle
from tests.e2e.test_journeys_account import fresh_person
from tests.e2e.test_journeys_portfolio import _live_trader
from tests.e2e.test_journeys_ux_shell import _portfolio, _tickets, _trader
from tests.e2e.test_web_vitals import _nothing_down

pytestmark = pytest.mark.e2e

WIDTHS = (768, 820, 900, 1024, 1100, 1280, 1440)
_TWO_FRAMES = "() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)))"


@pytest.fixture(scope="module")
def stack(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Stack]:
    """Its own: these tests start and stop the scheduler's heartbeat."""
    yield from serve_stack(tmp_path_factory, "frame")


@pytest.fixture
def viewport() -> str:
    """Desktop: the tests set their own widths."""
    return "desktop"


def _scheduler(stack: Stack, running: bool) -> None:
    now = datetime.now(UTC).isoformat()
    with SqliteState(stack.data_dir / "state.sqlite") as state:
        state.execute("DELETE FROM scheduler_instances")
        if running:
            state.execute(
                "INSERT INTO scheduler_instances (id, host, pid, started_at, heartbeat_at)"
                " VALUES ('e2e', 'e2e', 0, ?, ?)",
                [now, now],
            )


def _nothing_down(v: Visit) -> None:
    """The line that says a part of Stonks is down stays away: it would sit
    above the rail, which these tests read with the scheduler stopped too."""
    nothing = {"checked_at": "2026-01-01T00:00:00Z", "outages": []}
    v.context.route("**/api/status/outages", lambda route: route.fulfill(json=nothing))


def _speak(v: Visit, language: str) -> None:
    assert v.api("PUT", "/api/auth/me/language", data={"language": language}).ok
    v.page.evaluate("(l) => localStorage.setItem('stonks.language', l)", language)


def _at(page: Page, width: int, height: int = 800) -> None:
    page.set_viewport_size({"width": width, "height": height})
    page.evaluate(_TWO_FRAMES)


# ---- the rail -----------------------------------------------------------------


@pytest.mark.parametrize("language", ["en", "el"])
@pytest.mark.parametrize("who", ["admin", "live"])
def test_the_rail_fits_every_width(browse, stack, language: str, who: str) -> None:
    """REQ-UX-SHELL-18, REQ-UX-SHELL-19: an admin sees the scheduler chip, a
    real-money trader the LIVE stamp and the brass ring."""
    tag = f"rail-{who}-{language}"
    if who == "admin":
        person = fresh_person(stack, "admin", f"{tag}@e2e.test", "Rae Admin")
        name = "A long portfolio name that no rail can hold"
        _portfolio(stack, person, name)
    else:
        person, _ = _live_trader(stack, language, "rail")
        name = f"Liv real rail {language}"
    v = browse(person)
    _nothing_down(v)
    _speak(v, language)
    found: list[str] = []
    for running in (True, False):
        _scheduler(stack, running)
        page = v.go("/orders")
        _settle(page, "/orders")
        expect(page.locator("app-session-strip .phase:not(.hold)")).to_be_visible()
        if who == "admin":
            expect(page.locator("app-session-strip .next.stopped")).to_have_count(int(not running))
        # The whole name is there for a pointer and for a screen reader, cut or not.
        picker = page.locator("app-session-strip .picker")
        expect(picker).to_have_attribute("title", name)
        for width in WIDTHS:
            _at(page, width)
            on = "scheduler on" if running else "scheduler off"
            found += [f"{width} px, {on}: {p}" for p in frame.rail(page)["problems"]]
    assert not found, "\n".join(found)


@pytest.mark.parametrize("role", ["viewer", "trader"])
def test_the_rail_keeps_its_height_on_a_tablet(browse, stack, role: str) -> None:
    """REQ-UX-PAGE-8: 44 px controls arrive with the schedule and must not push the page."""
    _scheduler(stack, True)
    signed_in = browse(fresh_person(stack, role, f"rail-{role}@e2e.test", "Tab Let"))
    page = signed_in.context.browser.new_context(
        base_url=stack.base_url,
        viewport={"width": 1180, "height": 820},
        is_mobile=True,
        has_touch=True,
        service_workers="block",
        storage_state=signed_in.context.storage_state(),
    ).new_page()
    try:
        page.route(CONSOLE_EVENTS, lambda route: route.fulfill(status=204))
        page.add_init_script(
            """window.__heights = [];
            const look = () => {
              const h = document.querySelector('app-session-strip .rail')?.offsetHeight;
              if (h && h !== window.__heights.at(-1)) window.__heights.push(h);
              requestAnimationFrame(look);
            };
            look();"""
        )
        page.goto("/orders")
        _settle(page, "/orders")
        expect(page.locator("app-session-strip a.next")).to_be_visible()
        assert page.evaluate("matchMedia('(pointer: coarse)').matches")
        page.evaluate(_TWO_FRAMES)
        assert page.evaluate("window.__heights") == [52]
    finally:
        page.context.close()


def test_the_rail_check_finds_planted_faults(browse) -> None:
    page = browse().page
    page.set_viewport_size({"width": 800, "height": 300})
    page.set_content(
        """<style>body { margin: 0; overflow-x: hidden } .rail { display: flex } .rail > * { flex: none }
          .picker { display: block; width: 60px; height: 30px; white-space: nowrap }
          app-day-spine { position: relative; width: 100px } .label { position: absolute }</style>
        <app-session-strip><div class="rail"><span class="pick"><span class="picker">A name far too long</span></span>
          <p class="phase">Market open</p>
          <app-day-spine><span class="label">Run 23:45</span><span class="label" style="left:9px">Close</span></app-day-spine>
          <button class="stop" style="width:700px">Stop trading</button></div></app-session-strip>"""
    )
    found = "\n".join(frame.rail(page)["problems"])
    for fault in (
        "off the screen",
        "share",
        "cannot be pressed",
        "two spine labels",
        "picker is 60",
    ):
        assert fault in found, found


# ---- what is said -------------------------------------------------------------


def test_a_new_order_to_approve_is_said_once(browse, stack) -> None:
    """REQ-UX-A11Y-15: the badge grows in silence, so the live region says it."""
    person = _trader(stack, "said")
    pid = _portfolio(stack, person, "Said")
    _tickets(stack, pid, ["AAA.US"])
    v = browse(person)
    v.context.unroute(CONSOLE_EVENTS)
    page = v.context.new_page()
    v.page.close()
    page.add_init_script(
        """window.__said = [];
        new MutationObserver(() => {
          const text = document.querySelector('app-live-region [aria-live=polite]')?.textContent.trim();
          if (text && text !== window.__said.at(-1)) window.__said.push(text);
        }).observe(document, { childList: true, subtree: true, characterData: true });"""
    )
    page.goto("/journal")
    badge = page.locator("app-workspace-tabs .count")
    expect(badge).to_have_text("1")
    page.wait_for_timeout(3000)
    said = "window.__said.filter((t) => /wait/.test(t))"
    assert page.evaluate(said) == [], "the first load says nothing"
    _tickets(stack, pid, ["BBB.US"])
    expect(badge).to_have_text("2")
    page.wait_for_timeout(3000)
    assert page.evaluate(said) == ["2 orders wait for you."]
