"""Journeys around the Studio's edges (REQ-STRAT-STUDIO-14, REQ-STRAT-UI-8,
REQ-STRAT-UI-11, REQ-FLOW-A11Y-1, REQ-FLOW-START-1, REQ-FLOW-PHONE-1):

- an edit saves on its own; a save that meets a server fault keeps the edit,
  says so and goes through on Retry,
- a three-condition strategy is built, connected, tested and put on trial
  in the step list by keyboard alone,
- a first visit opens a template draft, and on a phone the test is one tap away,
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

# Every control of the step list a person can use right now.
_CONTROLS = """() => [...document.querySelectorAll(
    'app-flow-steps :is(a[href], button, input, select, textarea, summary)'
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
    expect(v.page.locator("app-flow-steps .step-main").first).to_be_visible()
    return draft_id


def test_edits_save_on_their_own_and_a_failed_save_keeps_them(browse, stack, viewport):
    v: Visit = browse(stack.trader)
    page = v.page
    draft_id = _draft(v, f"Autosave {viewport}")
    url = re.compile(rf"/api/studio/drafts/{draft_id}/flow/edits$")
    page.get_by_role("button", name="Describe it in your words").click()
    words = page.locator("#flow-description")

    with page.expect_response(lambda r: url.search(r.url) is not None and r.ok):
        words.fill("First words")
        words.press("Tab")
    expect(page.locator(".save-state")).to_have_text("Saved")

    # The server fails: the words stay, with Retry.
    def refuse(route):
        route.fulfill(
            status=500,
            content_type="application/problem+json",
            body='{"title": "Server error", "status": 500, "detail": "the disk is full"}',
        )

    v.guard.expect_refusal(500, rf"/api/studio/drafts/{draft_id}/flow/edits$", "fails on purpose")
    page.route(url, refuse)
    words.fill("Second words")
    words.press("Tab")
    alert = page.locator("app-flow-build").get_by_role("alert")
    expect(alert).to_contain_text("Retry to send it again")
    expect(words).to_have_value("Second words")
    v.check_page("studio-save-failed")

    page.unroute(url)
    alert.get_by_role("button", name="Retry").click()
    expect(alert).to_have_count(0)
    expect(page.locator(".save-state")).to_have_text("Saved")
    stored = v.api("GET", f"/api/studio/drafts/{draft_id}/flow").json()
    assert stored["document"]["description"] == "Second words"
    v.guard.assert_clean()


def test_a_three_condition_strategy_is_built_and_put_on_trial_by_keyboard(browse, stack, viewport):
    """REQ-FLOW-A11Y-1: build, connect, test and put on trial with the keyboard alone."""
    v: Visit = browse(stack.trader)
    page = v.page
    draft_id = _draft(v, f"Keyboard {viewport}")
    keys = page.keyboard

    # Tab from the first control reaches every other one, in order.
    total = page.evaluate(
        f"() => {{ const c = ({_CONTROLS})(); c.forEach((e, i) => (e.dataset.e2eStop = i));"
        " c[0].focus(); return c.length; }}"
    )
    assert total > 8
    reached = {0}
    for _ in range(total + 10):
        keys.press("Tab")
        at = page.evaluate("() => document.activeElement.dataset.e2eStop ?? null")
        if at is not None:
            reached.add(int(at))
    assert reached == set(range(total)), sorted(set(range(total)) - reached)

    # Open Buy when: focus moves to its settings.
    page.locator("app-flow-steps .step-main", has_text="Buy when").focus()
    keys.press("Enter")
    form = page.locator("app-block-form")
    expect(page.locator("app-block-form .form-title")).to_be_focused()

    # Two more conditions, each set from the keyboard: three in all.
    for n in (2, 3):
        with page.expect_response(lambda r: r.url.endswith("/flow/edits") and r.ok):
            form.get_by_role("button", name="+ Add a condition").focus()
            keys.press("Enter")
        right = form.get_by_label(f"Number on the right of condition {n}")
        right.focus()
        with page.expect_response(lambda r: r.url.endswith("/flow/edits") and r.ok):
            keys.press("Control+A")
            keys.type(str(-n))
            keys.press("Tab")
    flow = v.api("GET", f"/api/studio/drafts/{draft_id}/flow").json()
    buy = next(b for b in flow["document"]["blocks"] if b["id"] == "buy")
    assert len(buy["set"]["all"]) == 3, buy

    # A change that swaps the control in use keeps the focus in the rule.
    with page.expect_response(lambda r: r.url.endswith("/flow/edits") and r.ok):
        form.get_by_role("button", name="Turn into “is not”").last.focus()
        keys.press("Enter")
    expect(form.get_by_text("This is not true:")).to_be_visible()
    page.wait_for_function("() => !!document.activeElement.closest('app-block-form')")
    with page.expect_response(lambda r: r.url.endswith("/flow/edits") and r.ok):
        form.get_by_role("button", name="Remove “is not”").focus()
        keys.press("Enter")

    # Connect: Hold picks the best by another measure. Escape closes the
    # settings, beside the list or in the sheet, and focus goes back to the step.
    keys.press("Escape")
    expect(page.locator("app-flow-steps .step-main", has_text="Buy when")).to_be_focused()
    page.locator("app-flow-steps .step-main", has_text="Hold").focus()
    keys.press("Enter")
    best = page.locator("#in-rank")
    best.focus()
    with page.expect_response(lambda r: r.url.endswith("/flow/edits") and r.ok):
        best.select_option(index=1)
    v.check_page("studio-steps-keyboard")
    keys.press("Escape")

    # Undo and redo from the keyboard, outside a text field.
    page.locator("app-flow-steps .step-main").first.focus()
    with page.expect_response(lambda r: r.url.endswith("/flow/edits") and r.ok):
        keys.press("Control+z")
    with page.expect_response(lambda r: r.url.endswith("/flow/edits") and r.ok):
        keys.press("Control+Shift+z")

    # Test it: the check on sample data, by keyboard.
    check = page.locator(".try").get_by_role("button", name="Check on sample data")
    check.focus()
    keys.press("Enter")
    expect(page.locator(".smoke")).to_contain_text("Runs")

    # Put on trial: the dialog says what it means, holds Tab, and Escape changes nothing.
    page.get_by_role("tab", name=re.compile("Build")).focus()
    keys.press("End")
    expect(page.get_by_role("tab", name=re.compile("Ship"))).to_be_focused()
    opener = page.locator("app-draft-ship").get_by_role("button", name="Put on trial")
    opener.focus()
    keys.press("Enter")
    dialog = page.get_by_role("dialog")
    expect(dialog).to_contain_text("Everyone on this install will see")
    for _ in range(6):
        keys.press("Tab")
        assert page.evaluate("() => !!document.activeElement.closest('dialog')")
    v.check_page("studio-trial-dialog")
    keys.press("Escape")
    expect(dialog).to_have_count(0)
    expect(opener).to_be_focused()
    keys.press("Enter")
    page.get_by_role("dialog").get_by_role("button", name="Put on trial").focus()
    keys.press("Enter")
    expect(page.locator("app-draft-ship")).to_contain_text("It is on trial")
    v.guard.assert_clean()


def test_a_first_visit_opens_a_template_and_the_test_is_one_tap_away(browse, stack, viewport):
    """REQ-FLOW-START-1, and on a phone REQ-FLOW-PHONE-1: the steps, Undo in
    the top bar and the test fixed at the bottom, with no sideways scroll."""
    person = stack.add_person("trader", f"studio-first-{viewport}@e2e.test", "Fay First")
    person.totp_secret = pyotp.random_base32()
    enrol(stack, person)
    v: Visit = browse(person)
    page = v.go("/studio")
    expect(page).to_have_url(re.compile(r"/studio/[^/?]+\?first=1$"))
    expect(page.get_by_role("heading", level=1)).to_have_text("Buy the dip in strong stocks")
    expect(page.get_by_role("link", name="Try another idea")).to_be_visible()
    expect(page.locator("app-flow-steps .step-main", has_text="Buy when")).to_be_visible()
    expect(page.locator(".undo-bar .undo")).to_be_visible()
    v.check_page("studio-first-visit")
    if v.phone:
        bar = page.locator(".test-bar")
        expect(bar).to_be_in_viewport()
        bar.get_by_role("button", name="See how it did").click()
        expect(page.get_by_role("tab", name=re.compile("Test"))).to_have_attribute(
            "aria-selected", "true"
        )
    # A later visit opens the list.
    v.go("/studio")
    expect(page.get_by_role("heading", level=1)).to_have_text("Build a strategy")
    page.get_by_role("link", name="Buy the dip in strong stocks").click()
    expect(page.get_by_role("link", name="Try another idea")).to_have_count(0)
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
