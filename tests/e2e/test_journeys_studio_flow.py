"""Journeys around the Studio's edges (REQ-STRAT-STUDIO-14, REQ-STRAT-UI-8,
REQ-STRAT-UI-11):

- an edit saves on its own; a save the server refuses keeps the edit, says
  so and goes through on Retry,
- the rule builder and the put-on-trial dialog work by keyboard alone,
- a viewer reads strategies but meets no way into the Studio that would fail.
"""

from __future__ import annotations

import re

import pyotp
import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import Visit
from tests.e2e.test_journeys import enrol

pytestmark = pytest.mark.e2e

# Every control of the rule builder a person can use right now.
_CONTROLS = """() => [...document.querySelectorAll(
    'app-rule-builder :is(a[href], button, input, select, textarea, summary)'
)].filter(e => !e.disabled && e.tabIndex >= 0 && e.checkVisibility()
    && (e.type !== 'radio' || e.checked))"""


def _draft(v: Visit, name: str) -> str:
    """A fresh draft from the trend template, opened on its Build tab."""
    templates = v.api("GET", "/api/studio/templates").json()
    spec = next(t["spec"] for t in templates if t["id"].startswith("sma"))
    made = v.api("POST", "/api/studio/drafts", data={"name": name, "kind": "rule", "spec": spec})
    assert made.ok, made.text()
    draft_id = made.json()["id"]
    v.go(f"/studio/{draft_id}")
    expect(v.page.get_by_role("heading", level=1)).to_have_text(name)
    return draft_id


def test_edits_save_on_their_own_and_a_failed_save_keeps_them(browse, stack, viewport):
    v: Visit = browse(stack.trader)
    page = v.page
    draft_id = _draft(v, f"Autosave {viewport}")
    url = re.compile(rf"/api/studio/drafts/{draft_id}$")
    words = page.locator("#rb-description")

    with page.expect_response(lambda r: r.request.method == "PATCH" and r.ok):
        words.fill("First words")
    expect(page.get_by_role("button", name="Saved")).to_be_disabled()

    # The server fails: the words stay, with Retry.
    def refuse(route):
        if route.request.method != "PATCH":
            route.continue_()
            return
        route.fulfill(
            status=500,
            content_type="application/problem+json",
            body='{"title": "Server error", "status": 500, "detail": "the disk is full"}',
        )

    v.guard.expect_refusal(500, rf"/api/studio/drafts/{draft_id}$", "the save fails on purpose")
    page.route(url, refuse)
    words.fill("Second words")
    bar = page.get_by_role("region", name="Changes not saved")
    expect(bar.get_by_role("alert")).to_contain_text("still on this page")
    expect(words).to_have_value("Second words")
    v.check_page("studio-save-failed")

    page.unroute(url)
    bar.get_by_role("button", name="Retry").click()
    expect(bar).to_have_count(0)
    expect(page.get_by_role("button", name="Saved")).to_be_disabled()
    stored = v.api("GET", f"/api/studio/drafts/{draft_id}").json()
    assert stored["spec"]["description"] == "Second words"
    v.guard.assert_clean()


def test_the_rules_and_the_trial_dialog_work_by_keyboard(browse, stack, viewport):
    v: Visit = browse(stack.trader)
    page = v.page
    _draft(v, f"Keyboard {viewport}")
    expect(page.locator("app-rule-builder app-condition-editor").first).to_be_visible()

    # Tab from the first control reaches every other one, in order.
    # Each is numbered first: on phones the ticker field opens a sheet with more.
    total = page.evaluate(
        f"() => {{ const c = ({_CONTROLS})(); c.forEach((e, i) => (e.dataset.e2eStop = i));"
        " c[0].focus(); return c.length; }"
    )
    assert total > 10
    reached = {0}
    for _ in range(total + 10):
        page.keyboard.press("Tab")
        at = page.evaluate("() => document.activeElement.dataset.e2eStop ?? null")
        if at is not None:
            reached.add(int(at))
    assert reached == set(range(total)), sorted(set(range(total)) - reached)

    # An edit that swaps the control in use keeps the focus in the rule.
    entry = page.locator("section[aria-labelledby='rb-entry']")
    entry.get_by_role("button", name="Turn into “is not”").first.focus()
    page.keyboard.press("Enter")
    expect(entry.get_by_text("true when the condition below is false")).to_be_visible()
    inside = "() => !!document.activeElement.closest(\"section[aria-labelledby='rb-entry']\")"
    page.wait_for_function(inside)

    # The dialog: says what it means, holds Tab, and Escape changes nothing.
    page.get_by_role("tab", name=re.compile("Build")).focus()
    page.keyboard.press("End")
    expect(page.get_by_role("tab", name=re.compile("Ship"))).to_be_focused()
    opener = page.locator("app-draft-ship").get_by_role("button", name="Put on trial")
    opener.focus()
    page.keyboard.press("Enter")
    dialog = page.get_by_role("dialog")
    expect(dialog).to_contain_text("Everyone on this install will see")
    expect(dialog).to_contain_text("lab run with the Full tests")
    for _ in range(6):
        page.keyboard.press("Tab")
        assert page.evaluate("() => !!document.activeElement.closest('dialog')")
    v.check_page("studio-trial-dialog")
    page.keyboard.press("Escape")
    expect(dialog).to_have_count(0)
    expect(opener).to_be_focused()
    expect(page.locator("app-draft-ship")).not_to_contain_text("It is on trial")
    v.guard.assert_clean()


def test_the_override_dialog_gives_focus_back(browse, stack, viewport):
    """The approval dialog opens after a wait that switches its button off."""
    from tests.e2e.test_journeys_strategies import _register_shadow

    sid = f"bah_keys_{viewport}"
    _register_shadow(stack, sid)
    v: Visit = browse(stack.admin)
    page = v.go(f"/strategies/{sid}")
    opener = page.get_by_role("button", name="Override…")
    opener.focus()
    page.keyboard.press("Enter")
    dialog = page.locator("dialog[open]")
    expect(dialog).to_contain_text("without passing the check")
    for _ in range(8):
        page.keyboard.press("Tab")
        assert page.evaluate("() => !!document.activeElement.closest('dialog')")
    page.keyboard.press("Escape")
    expect(dialog).to_have_count(0)
    expect(opener).to_be_focused()
    assert v.api("GET", f"/api/strategies/{sid}").json()["status"] == "shadow"
    v.guard.assert_clean()


def test_a_viewer_reads_strategies_and_meets_no_dead_end(browse, stack, viewport):
    from tests.e2e.test_journeys_strategies import _register_shadow

    sid = f"bah_viewer_{viewport}"
    _register_shadow(stack, sid)
    person = stack.add_person("viewer", f"studio-viewer-{viewport}@e2e.test", "Vera Viewer")
    person.totp_secret = pyotp.random_base32()
    enrol(stack, person)
    v: Visit = browse(person)
    page = v.go("/strategies")
    main = page.locator("main")
    expect(page.get_by_role("heading", level=1)).to_contain_text("Strategies")
    expect(main.locator(f'a[href="/strategies/{sid}"]').first).to_be_visible()
    for path in ("/studio", "/lab"):
        expect(main.locator(f'a[href^="{path}"]')).to_have_count(0)
    v.check_page("strategies-viewer")

    # The strategy, its results and its history are all there to read.
    v.go(f"/strategies/{sid}")
    expect(page.get_by_role("region", name="Trial result", exact=True)).to_be_visible()
    for path in ("/studio", "/lab?", "/lab/run"):
        expect(main.locator(f'a[href^="{path}"]')).to_have_count(0)
    assert v.api("GET", f"/api/strategies/{sid}/history").ok

    # A link kept from before lands on a page that says where to look instead.
    v.go("/studio")
    expect(page.get_by_role("button", name="New draft")).to_have_count(0)
    v.guard.assert_clean()
