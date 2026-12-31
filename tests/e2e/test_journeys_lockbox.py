"""Journeys with the lockbox on (REQ-LAB-DATA-12): the last 12 months that
lab runs and sweeps never read.

- a trader tests a Studio draft with the default window: the setup says every
  test ends at the strategy's practice end, the server accepts the lab run,
  and the result counts as one check (REQ-FLOW-HONEST-2, -7);
- the Lab's first test, with the defaults, ends the day before the lockbox
  and is accepted; a window typed into the lockbox is said next to the
  window before anything is sent, and "End on <date>" fixes it.

The stack is this module's own: the lockbox is on, and the synthetic market
ends six months ago, so there are prices before the lockbox to test on.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import Visit, serve_stack
from tests.e2e.fake_market import last_business_day
from tests.e2e.stack import Stack
from tests.e2e.ticker_field import add_tickers

pytestmark = pytest.mark.e2e

LAB_TIMEOUT = 240_000


@pytest.fixture(scope="module")
def stack(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Stack]:
    market_end = last_business_day(datetime.now(UTC).date() - timedelta(days=182))
    yield from serve_stack(tmp_path_factory, "lockbox", market_end=market_end, lockbox_months=12)


def _lockbox_start(v: Visit) -> date:
    view = v.api("GET", "/api/lab/lockbox").json()
    assert view["months"] == 12, view
    return date.fromisoformat(view["start"])


def test_a_studio_lab_run_with_the_default_window_is_accepted(browse, stack: Stack, viewport):
    v = browse(stack.trader)
    page = v.page
    safe_end = (_lockbox_start(v) - timedelta(days=1)).isoformat()
    name = f"Lockbox trend {viewport}"

    v.go("/studio")
    page.get_by_role("button", name="New draft").click()
    page.get_by_role("radio", name=re.compile(r"^Ride the trend")).check()
    expect(page.locator("#new-name")).to_have_value(re.compile(r"^Ride the trend"))
    page.locator("#new-name").fill(name)
    expect(page.locator("#new-name")).to_have_value(name)
    page.get_by_role("button", name="Create draft").click()
    page.get_by_role("tab", name=re.compile("Test")).click()
    test = page.locator("app-draft-test")
    test.locator("details.others > summary").click()
    test.get_by_role("button", name="Clear all").click()
    add_tickers(page.locator("#t-tickers-input"), ["AAA.US", "BBB.US", "CCC.US"])

    # The default window ends today: tests of a new strategy stop the day
    # before the lockbox.
    checks = test.locator("app-practice-note")
    expect(checks).to_contain_text(f"Practice window ends on {safe_end}")
    expect(checks).to_contain_text("Checks of this strategy so far: ")
    note = page.locator("#t-lockbox")
    expect(note).to_contain_text(f"Tests of this strategy end on {safe_end}")
    # Only admins can open the lockbox.
    expect(page.locator("#t-lockbox-reason")).to_have_count(0)
    v.check_page("lockbox-studio-setup")

    test.get_by_role("radio", name=re.compile(r"^Quick")).check()
    page.locator("#t-hypothesis").fill("Slow money keeps buying what already rises.")
    with page.expect_response(
        lambda r: r.request.method == "POST" and r.url.endswith("/lab-runs")
    ) as sent:
        test.get_by_role("button", name="Run lab").click()
    assert sent.value.ok, sent.value.status
    body = json.loads(sent.value.request.post_data or "{}")
    assert body["end"] == safe_end, body
    assert "open_lockbox_reason" not in body
    result = test.locator("app-lab-run-result")
    expect(result).to_be_visible(timeout=LAB_TIMEOUT)
    expect(result).to_contain_text(re.compile(r"Held up\.|Did not hold up\."))
    expect(result).to_contain_text("This strategy was checked")
    v.guard.assert_clean()


def test_the_first_lab_test_stays_out_of_the_lockbox(browse, stack: Stack, viewport):
    v = browse(stack.trader)
    page = v.page
    lockbox = _lockbox_start(v)
    safe_end = (lockbox - timedelta(days=1)).isoformat()

    page = v.go("/lab")
    simple = page.locator("#lab-simple")
    expect(simple).to_be_visible()
    search = simple.get_by_role("searchbox", name=re.compile(r"^Search \d+ strategies"))
    search.fill("momentum")
    simple.get_by_role("radio", name=re.compile(r"^Momentum\b")).first.check()
    add_tickers(page.locator("#st-tickers-input"), ["AAA.US", "BBB.US"])
    expect(simple.locator(".defaults")).to_contain_text(safe_end)
    expect(simple.locator("#st-lockbox")).to_have_count(0)

    with page.expect_response(
        lambda r: r.request.method == "POST" and r.url.endswith("/api/lab/runs")
    ) as sent:
        simple.get_by_role("button", name="Test it").click()
    assert sent.value.ok, sent.value.status
    assert json.loads(sent.value.request.post_data or "{}")["end"] == safe_end
    expect(page.locator(".result-panel")).to_contain_text("Test started")

    # The full form: a window typed into the lockbox is said before anything is sent.
    page.locator("#lab-view-advanced").click()
    page.locator("#lab-tab-lab_run").click()
    end = page.locator("#lr-end")
    end.fill((lockbox + timedelta(days=30)).isoformat())
    note = page.locator("#lr-lockbox")
    expect(note).to_contain_text(
        f"This window reaches into the lockbox: the last 12 months from {lockbox.isoformat()}."
    )
    v.check_page("lockbox-lab-note")
    note.get_by_role("button", name=f"End on {safe_end}").click()
    expect(end).to_have_value(safe_end)
    expect(note).to_have_count(0)
    v.guard.assert_clean()
