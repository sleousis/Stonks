"""Helpers for the ACHAT-E2E scenarios (docs/design/assistant-chat-e2e.md).

Every wait is a Playwright ``expect`` on a role, a name or visible text: no
sleeps. A scenario scripts the fake model with :func:`script`, which writes
the steps into the stack and returns the marker its message carries.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from playwright.sync_api import Locator, Page, expect

from tests.e2e.conftest import Visit
from tests.e2e.fake_assistant import write_script
from tests.e2e.stack import Person, Stack
from tests.e2e.test_chat_shell import chat_person

#: The phone size the owner checks on (CHAT-OBS-13).
PHONE = {"width": 390, "height": 844}

#: Records every text the polite announcer says, in order, from page load.
RECORD_ANNOUNCER = """() => {
  if (window.__said) return;
  window.__said = [];
  let last = '';
  const look = () => {
    const el = document.querySelector('stk-announcer [role="status"]');
    const text = (el?.textContent || '').trim();
    if (text && text !== last) window.__said.push(text);
    last = text;
  };
  new MutationObserver(look).observe(document.documentElement, {
    subtree: true, childList: true, characterData: true,
  });
}"""


#: Lets a page cut its event streams as a network drop would (ACHAT-E2E-24):
#: ``window.__dropStreams()`` errors every open ``/events`` body with a
#: TypeError, the way a reset connection fails a fetch read.
DROPPABLE_STREAMS = """(() => {
  const real = window.fetch.bind(window);
  window.__streams = [];
  window.fetch = async (input, init) => {
    const res = await real(input, init);
    const url = typeof input === 'string' ? input : input.url;
    if (!url.includes('/events') || !res.body) return res;
    const reader = res.body.getReader();
    let ctl;
    const body = new ReadableStream({
      start(c) { ctl = c; window.__streams.push({ c, reader }); },
      async pull(c) {
        try {
          const { done, value } = await reader.read();
          if (done) c.close(); else c.enqueue(value);
        } catch (e) { try { c.error(e); } catch {} }
      },
      cancel(r) { reader.cancel(r); },
    });
    return new Response(body, { status: res.status, statusText: res.statusText, headers: res.headers });
  };
  window.__dropStreams = () => {
    for (const s of window.__streams.splice(0)) {
      try { s.c.error(new TypeError('network error')); } catch {}
      s.reader.cancel().catch(() => {});
    }
  };
})();"""


def tracked(browse: Callable[..., Visit]) -> Iterator[Callable[..., Visit]]:
    """``browse`` that frees the model slot after the scenario: every turn a
    person left running is stopped, so a failed scenario never queues the
    next one behind it (the stack has one model slot)."""
    opened: list[Visit] = []

    def open_visit(*args: Any, **kwargs: Any) -> Visit:
        visit = browse(*args, **kwargs)
        opened.append(visit)
        return visit

    yield open_visit
    for visit in opened:
        if visit.person is not None:
            _stop_all(visit)


def _stop_all(visit: Visit) -> None:
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        resp = visit.api("GET", "/api/assistant/conversations?limit=100")
        if not resp.ok:
            return
        body = resp.json()
        items = body.get("items", []) if isinstance(body, dict) else body
        live = [c["id"] for c in items if c.get("running")]
        if not live:
            return
        for cid in live:
            detail = visit.api("GET", f"/api/assistant/conversations/{cid}?limit=1")
            turn = (detail.json() or {}).get("runningTurn") if detail.ok else None
            if turn:
                visit.api("POST", f"/api/assistant/turns/{turn['id']}/stop")
        time.sleep(0.25)  # teardown only: wait for the stopped turns to end


def person(stack: Stack, viewport: str, tag: str, role: str = "trader") -> Person:
    return chat_person(stack, viewport, f"achat-{tag}", role=role)


def script(stack: Stack, viewport: str, tag: str, steps: list[dict[str, Any]]) -> str:
    """Write a script for this scenario and viewport; return its marker."""
    return write_script(stack.root, f"{tag}-{viewport}", steps)


def desktop_only(viewport: str) -> None:
    if viewport == "phone":
        pytest.skip("hardware keys are a desktop journey")


def open_chat(visit: Visit, path: str = "/assistant") -> Page:
    """The assistant page with the composer ready, at 390 x 844 on a phone."""
    page = visit.page
    if visit.phone:
        page.set_viewport_size(PHONE)
    page.goto(visit.stack.base_url + path)
    expect(box(page)).to_be_visible()
    return page


def box(page: Page) -> Locator:
    return page.locator("stk-chat-view app-composer textarea")


def send_button(page: Page) -> Locator:
    return page.locator("app-composer button.send")


def status(page: Page) -> Locator:
    return page.locator("app-status-line .line")


def ending(page: Page) -> Locator:
    return page.locator("app-ending-line").last


def answers(page: Page) -> Locator:
    return page.locator("app-message-answer")


def tool_rows(page: Page) -> Locator:
    return page.locator("app-tool-row button.head")


def announcer(page: Page) -> Locator:
    return page.locator("stk-announcer [role='status']")


def touch(page: Page) -> bool:
    return bool(page.evaluate("matchMedia('(pointer: coarse)').matches"))


def send(page: Page, text: str) -> None:
    """Type and send: Enter on a hardware keyboard, the Send button on touch."""
    before = page.locator("app-user-message").count()
    # "queue" too: the box may still hold the last text for a moment.
    running = send_button(page).get_attribute("data-mode") in ("stop", "queue")
    field = box(page)
    field.fill(text)
    if touch(page):
        send_button(page).click()
    else:
        field.press("Enter")
    if not running:
        # It shows as a new message, or in the queue when a turn started meanwhile.
        shown = page.locator("app-user-message").nth(before)
        queued = page.get_by_role("region", name="Queued messages").get_by_text(text, exact=False)
        expect(shown.or_(queued).first).to_be_visible()


def wait_idle(page: Page, timeout: int = 30_000) -> None:
    """The turn ended: every message has its answer and Send is back."""
    expect(page.locator("app-user-message").first).to_be_visible(timeout=timeout)
    asked = page.locator("app-user-message").count()
    expect(answers(page)).to_have_count(asked, timeout=timeout)
    expect(page.locator("app-message-answer [aria-busy='true']")).to_have_count(0, timeout=timeout)
    expect(send_button(page)).not_to_have_attribute("data-mode", "stop", timeout=timeout)


def running(page: Page) -> None:
    expect(send_button(page)).to_have_attribute("data-mode", "stop")


def stop(page: Page) -> None:
    """Stop with the composer's Stop (a tap on a phone, Esc on a desktop)."""
    if touch(page):
        send_button(page).click()
    else:
        box(page).press("Escape")


def settle(page: Page) -> None:
    """Stop a turn that still runs so the next scenario finds the model free."""
    if send_button(page).get_attribute("data-mode") == "stop":
        stop(page)
    expect(send_button(page)).not_to_have_attribute("data-mode", "stop", timeout=20_000)


def record_announcer(page: Page) -> None:
    page.evaluate(RECORD_ANNOUNCER)


def said(page: Page) -> list[str]:
    return list(page.evaluate("() => window.__said || []"))


def no_sideways_scroll(page: Page) -> None:
    widths = page.evaluate(
        "() => [document.documentElement.scrollWidth, document.documentElement.clientWidth]"
    )
    assert widths[0] <= widths[1], f"page scrolls sideways {widths}"


def stop_controls(page: Page) -> Locator:
    """Every control on the page named as a Stop for the answer."""
    return page.get_by_role("button", name=re.compile(r"^Stop( the answer)?$"))


def paragraphs(n: int) -> dict[str, Any]:
    return {"paragraphs": n}
