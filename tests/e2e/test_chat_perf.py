"""A long chat stays fast (CHAT-PERF-10): a conversation with 500 messages
opens in under 1 s, and scrolling all of it with the CPU slowed 4x has no
long task over 50 ms. The transcript renders a window (the latest page, older
pages on request) and off-screen messages skip layout (content-visibility).
"""

from __future__ import annotations

import re
import time

import pytest
from playwright.sync_api import expect

from stonks.assistant.chat_store import ChatStore
from stonks.store.state import SqliteState
from tests.e2e.achat import desktop_only
from tests.e2e.stack import Stack
from tests.e2e.test_chat_shell import chat_person, open_assistant, seed_chat
from tests.e2e.web_vitals import throttle

pytestmark = pytest.mark.e2e

MESSAGES = 500
OPEN_BUDGET_MS = 1000
LONG_TASK_MS = 50

ANSWER = (
    "## Week {n}\n\nThe book **gained {n}.2%**, led by `AAPL.US`.\n\n"
    "- cash stayed at 12%\n- fees were small\n\n"
    "| Ticker | Weight |\n|---|---:|\n| AAPL.US | 20% |\n| MSFT.US | 15% |\n"
)

OBSERVE = """() => {
  window.__longTasks = [];
  new PerformanceObserver((list) => {
    for (const e of list.getEntries()) window.__longTasks.push(e.duration);
  }).observe({ type: 'longtask' });
}"""

SCROLLER = """() => {
  let el = document.querySelector('app-transcript .log');
  while (el && !(el.scrollHeight > el.clientHeight &&
      /(auto|scroll)/.test(getComputedStyle(el).overflowY))) el = el.parentElement;
  el = el || document.scrollingElement;
  return el.scrollHeight;
}"""


def _seed(stack: Stack, cid: str) -> None:
    """500 stored messages, question and answer in turn, as one path."""
    store = ChatStore(lambda: SqliteState(stack.data_dir / "state.sqlite"))
    parent: int | None = None
    for i in range(MESSAGES // 2):
        parent = store.add_message(cid, "user", f"How did week {i} go?", parent_id=parent)
        parent = store.add_message(cid, "assistant", ANSWER.format(n=i), parent_id=parent)
    assert store.conversation(cid) is not None


def test_a_500_message_chat_opens_in_a_second_and_scrolls_without_long_tasks(
    browse, stack, viewport
):
    desktop_only(viewport)
    person = chat_person(stack, viewport, "perf-500")
    visit = browse(person)
    cid = seed_chat(visit, "Long history")
    _seed(stack, cid)
    page = open_assistant(visit)
    last = page.locator('app-transcript article.msg[data-role="assistant"]').filter(
        has_text=re.compile("Week 249")
    )

    started = time.monotonic()
    page.get_by_text("Long history", exact=True).first.click()
    expect(last).to_be_visible(timeout=10_000)
    opened_ms = (time.monotonic() - started) * 1000
    assert opened_ms < OPEN_BUDGET_MS, f"the chat opened in {opened_ms:.0f} ms"

    # every earlier page, so the whole history is in the transcript
    more = page.get_by_role("button", name="Load earlier messages")
    for _ in range(MESSAGES // 40 + 2):
        if not more.count():
            break
        more.click()
        expect(page.get_by_text("Loading earlier messages")).to_have_count(0)
    expect(page.locator("app-transcript article.msg")).to_have_count(MESSAGES)

    cdp = throttle(page, None, cpu=4)
    try:
        page.evaluate(OBSERVE)
        height = int(page.evaluate(SCROLLER))
        box = page.locator("app-transcript").bounding_box()
        assert box is not None
        page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        # up to the first message and back down, a wheel step at a time
        steps = height // 600 + 1
        for delta in [-600] * steps + [600] * steps:
            page.mouse.wheel(0, delta)
            page.wait_for_timeout(16)
        page.wait_for_timeout(500)
        tasks = page.evaluate("() => window.__longTasks")
    finally:
        cdp.send("Emulation.setCPUThrottlingRate", {"rate": 1})
    worst = max(tasks, default=0)
    assert worst <= LONG_TASK_MS, f"a long task of {worst:.0f} ms while scrolling"
