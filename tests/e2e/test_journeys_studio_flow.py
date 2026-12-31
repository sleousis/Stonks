"""Journeys around the Studio's edges (REQ-STRAT-STUDIO-14, REQ-STRAT-UI-8,
REQ-STRAT-UI-11, REQ-FLOW-A11Y-1, REQ-FLOW-START-1, REQ-FLOW-PHONE-1):

- an edit saves on its own; a save that meets a server fault keeps the edit,
  says so and goes through on Retry,
- a three-condition strategy is built, connected, tested and put on trial
  in the step list by keyboard alone,
- a first visit opens a template draft, and on a phone the test is one tap away,
- a viewer reads strategies but meets no way into the Studio that would fail,
- a template goes to a backtest and on trial on the map and in the steps
  (REQ-FLOW-MAP-1, REQ-FLOW-MAP-2), and
- no Studio view meets the content security policy (REQ-FLOW-SAFE-1).
"""

from __future__ import annotations

import re

import pyotp
import pytest
from playwright.sync_api import expect

from stonks.api.csp import console_policy
from tests.e2e.conftest import Visit
from tests.e2e.fake_market import EQUITIES
from tests.e2e.flow_steps import show, step
from tests.e2e.test_journeys import enrol
from tests.e2e.ticker_field import add_tickers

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
    expect(step(v.page, "Buy when")).to_be_visible()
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
    if not v.phone:
        show(page, "Steps")
    keys = page.keyboard

    # Tab from the first control reaches every other one, in order.
    total = page.evaluate(
        f"() => {{ const c = ({_CONTROLS})(); c.forEach((e, i) => (e.dataset.e2eStop = i));"
        " c[0].focus(); return c.length; }"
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
    step(page, "Buy when").focus()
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
    # Escape is heard where the focus is, so wait until the rule has it again.
    expect(form.get_by_text("This is not true:")).to_have_count(0)
    page.wait_for_function("() => !!document.activeElement.closest('app-block-form')")

    # Connect: Hold picks the best by another measure. Escape closes the
    # settings, beside the list or in the sheet, and focus goes back to the step.
    keys.press("Escape")
    expect(step(page, "Buy when")).to_be_focused()
    step(page, "Hold").focus()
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
    expect(step(page, "Buy when")).to_be_visible()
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


def _from_template(v: Visit, name: str) -> None:
    """A new draft from the "Ride the trend" template, made in the start picker."""
    page = v.go("/studio?step=new")
    page.get_by_role("radio", name=re.compile(r"^Ride the trend")).check()
    # The choice fills the name in a frame later. Typed over before that, the
    # two names end up in the field one after the other.
    expect(page.locator("#new-name")).to_have_value(re.compile(r"^Ride the trend"))
    page.locator("#new-name").fill(name)
    page.get_by_role("button", name="Create draft").click()
    expect(page).to_have_url(re.compile(r"/studio/[^/?]+$"))
    expect(page.get_by_role("heading", level=1)).to_have_text(name)


def test_a_template_is_tested_and_put_on_trial_on_the_map_and_in_the_steps(browse, stack, viewport):
    """REQ-FLOW-MAP-1, REQ-FLOW-MAP-2 and REQ-FLOW-PHONE-1: a wide screen
    opens on the map, a phone on the steps with the map one tap away. A block
    is added and changed by tapping, and the strategy goes through a backtest
    and on trial. The same journey runs on the map and in the steps."""
    v: Visit = browse(stack.trader)
    page = v.page
    for view in ["Map", "Steps"]:
        name = f"Trend on the {view.lower()} {viewport}"
        _from_template(v, name)
        if v.phone:
            # Below 1100 px the steps open first.
            expect(page.locator("app-flow-steps")).to_be_visible()
        show(page, view)
        if view == "Map":
            lanes = page.locator("app-flow-map .lane-name")
            expect(lanes).to_have_text(["Choose from", "Measure", "Decide", "How much", "Holdings"])
            expect(page.locator("app-flow-steps")).to_have_count(0)

        # Add a block with its lane's Add button, then take it away again.
        form = page.locator("app-block-form")
        if view == "Map" and v.phone:
            # The phone map is for reading, changes are made in the steps
            # (REQ-FLOW-PHONE-2): it has no Add buttons.
            expect(page.locator("app-flow-map .add-btn")).to_have_count(0)
            expect(page.get_by_text("This map is for reading")).to_be_visible()
            expect(page.get_by_role("button", name="Edit in steps")).to_be_visible()
        else:
            if view == "Map":
                page.locator('app-flow-map [data-lane="measure"] .add-btn').click()
                page.locator("aside.panel").get_by_role(
                    "button", name=re.compile(r"Usual move")
                ).click()
            else:
                lane = page.locator('app-flow-steps [data-lane="measure"]')
                lane.get_by_role("button", name="Add a measure").click()
                lane.get_by_role("button", name=re.compile(r"Usual move")).click()
            expect(form.locator(".form-title")).to_have_text("Usual move")
            if view == "Map":
                v.check_page("studio-map-block")
            with page.expect_response(lambda r: r.url.endswith("/flow/edits") and r.ok):
                form.get_by_role("button", name="Remove this block").click()
            expect(step(page, "Usual move")).to_have_count(0)

        # Change how many it holds, by tapping a block and typing.
        step(page, "Hold").click()
        most = page.locator("#set-most")
        most.fill("4")
        with page.expect_response(lambda r: r.url.endswith("/flow/edits") and r.ok):
            most.press("Tab")
        expect(step(page, "Hold")).to_contain_text("Holds 4 names at most")
        if v.phone:
            form.get_by_role("button", name="Close").click()
        expect(page.locator(".save-state")).to_have_text("Saved")
        if view == "Map":
            v.check_page("studio-map")

        # Test: a backtest on the sample market.
        page.get_by_role("tab", name=re.compile(r"Test")).click()
        test = page.locator("app-draft-test")
        test.locator("details.others > summary").click()
        clear = test.get_by_role("button", name="Clear all")
        expect(clear).to_be_visible()
        clear.click()
        add_tickers(page.locator("#t-tickers-input"), list(EQUITIES))
        end = stack.market_end
        page.locator("#t-start").fill(end.replace(year=end.year - 1).isoformat())
        page.locator("#t-end").fill(end.isoformat())
        test.get_by_role("button", name="Run backtest").click()
        expect(
            test.locator("app-backtest-result").or_(
                test.get_by_role("status").filter(has_text="No trades")
            )
        ).to_be_visible(timeout=120_000)

        # Put on trial.
        page.get_by_role("tab", name=re.compile(r"Ship")).click()
        ship = page.locator("app-draft-ship")
        ship.get_by_role("button", name="Put on trial").click()
        page.get_by_role("dialog").get_by_role("button", name="Put on trial").click()
        expect(ship).to_contain_text("It is on trial")
    v.guard.assert_clean()


#: Collects every content security policy violation of the page it runs in.
_CSP_WATCH = """
window.__cspViolations = [];
document.addEventListener('securitypolicyviolation', (e) => {
  window.__cspViolations.push(`${e.violatedDirective} ${e.blockedURI} ${e.sourceFile}:${e.lineNumber}`);
});
"""


def test_no_studio_view_meets_the_content_security_policy(browse, stack, viewport):
    """REQ-FLOW-SAFE-1: the editor adds no exception to the policy, and no
    Studio view reports a violation: the list, the start picker, the map with
    a block and an Add list open, the steps, and the Test and Ship tabs."""
    v: Visit = browse(stack.trader)
    page = v.page
    v.context.add_init_script(_CSP_WATCH)

    def clean(where: str) -> None:
        seen = page.evaluate("() => window.__cspViolations ?? null")
        assert seen == [], f"{where}: {seen}"

    response = page.goto(f"{stack.base_url}/studio")
    assert response is not None
    assert response.headers["content-security-policy"] == console_policy()
    expect(page.get_by_role("heading", level=1)).to_be_visible()
    clean("the draft list")

    _from_template(v, f"Policy {viewport}")
    clean("the start picker")
    for view in ["Map", "Steps"]:
        show(page, view)
        step(page, "Hold").click()
        expect(page.locator("app-block-form .form-title")).to_have_text("Hold")
        if v.phone:
            page.locator("app-block-form").get_by_role("button", name="Close").click()
        if view == "Map" and not v.phone:  # the phone map is for reading
            page.locator('app-flow-map [data-lane="measure"] .add-btn').click()
            expect(page.locator("aside.panel app-add-block")).to_be_visible()
            page.locator("app-flow-map").get_by_role("button", name="Zoom out").click()
        clean(f"the {view.lower()}")
    for tab in ("Test", "Ship"):
        page.get_by_role("tab", name=re.compile(tab)).click()
        expect(page.get_by_role("tab", name=re.compile(tab))).to_have_attribute(
            "aria-selected", "true"
        )
        clean(f"the {tab} tab")
    v.guard.assert_clean()
