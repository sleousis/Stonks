"""Journeys for Build (the Studio) and the Lab's research tools in the
redesigned console (critique F53-F60, F113):

- a trader writes a rule strategy in Build from blank rules, fixes a
  problem the check finds, backtests it, runs it through the lab
  and reads the verdict, then puts it on trial,
- a sweep refuses an empty basket, then runs two strategies and lists the
  results; Lab history keeps each run and opens one; lab verify reruns it
  from its stored manifest, and an admin starts the weekly recheck from
  Schedule,
- Signal check refuses a basket under ten tickers, and a finished signal
  check opens from the Lab's recent runs.

Each test runs on desktop and on a 375px phone (the ``viewport`` fixture).
"""

from __future__ import annotations

import json
import re
import time
from typing import Any

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import Visit
from tests.e2e.fake_market import EQUITIES, TICKERS
from tests.e2e.flow_steps import step
from tests.e2e.ticker_field import add_tickers, ticker_field

pytestmark = pytest.mark.e2e

LAB_TIMEOUT = 240_000
HYPOTHESIS = "Slow money keeps buying what already rises, so a trend lasts."


def _wait_job(v: Visit, job_id: str, timeout: float = 240.0) -> dict[str, Any]:
    """Poll a background job until it ends, as the console's follower does."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = v.api("GET", f"/api/jobs/{job_id}").json()
        if job["status"] in ("succeeded", "failed", "cancelled"):
            return job
        time.sleep(1.0)
    raise AssertionError(f"job {job_id} did not finish in {timeout} s")


def _catalog(v: Visit, key: str) -> dict[str, Any]:
    """One catalog entry (class path and display name) by its short key."""
    entries = v.api("GET", "/api/catalog/strategies").json()
    return next(
        e
        for e in entries
        if e["class_path"] == key
        or e["class_path"].endswith(f".{key}")
        or f".{key}:" in e["class_path"]
    )


def _window(stack) -> tuple[str, str]:
    start = stack.market_end.replace(year=stack.market_end.year - 1)
    return start.isoformat(), stack.market_end.isoformat()


def _language(v: Visit, language: str) -> None:
    """The console language of the signed-in person, as Profile sets it."""
    resp = v.api(
        "PUT",
        "/api/auth/me/language",
        data=json.dumps({"language": language}),
        headers={"Content-Type": "application/json"},
    )
    assert resp.ok, resp.text()


def _more_tool(v: Visit, name: str) -> None:
    """Open one of the Lab's advanced tools from "More tools" (F58)."""
    page = v.page
    nav = page.get_by_role("navigation", name="Lab screens")
    nav.get_by_role("button", name="More tools").click()
    nav.get_by_role("list", name="More tools").get_by_role("link", name=name, exact=True).click()


# ---- Build: a rule strategy from blank ---------------------------------------------


def test_a_trader_writes_a_rule_strategy_tests_it_and_runs_it_in_the_lab(browse, stack, viewport):
    v: Visit = browse(stack.trader)
    page = v.page
    name = f"Momentum above trend {viewport}"

    # The Strategies page's one build verb opens the start picker (F53).
    v.go("/strategies")
    page.get_by_role("link", name="Build a strategy").click()
    expect(page).to_have_url(re.compile(r"/studio\?step=new"))
    expect(page.get_by_role("heading", name="New draft")).to_be_visible()
    page.get_by_role("radio", name=re.compile(r"^Blank rules")).check()
    # A draft needs a name: the form says so and stays.
    page.locator("#new-name").fill("")
    page.get_by_role("button", name="Create draft").click()
    expect(page.get_by_text("Give the draft a name.")).to_be_visible()
    v.check_page("studio-create-refused")
    page.locator("#new-name").fill(name)
    page.get_by_role("button", name="Create draft").click()
    expect(page).to_have_url(re.compile(r"/studio/[^/?]+$"))
    expect(page.get_by_role("heading", level=1)).to_have_text(name)
    expect(page.get_by_role("tab", name=re.compile(r"Build"))).to_have_attribute(
        "aria-selected", "true"
    )

    # Write the steps: a description, then buy only while momentum is up too.
    page.get_by_role("button", name="Add a note about it").click()
    words = page.locator("#flow-description")
    words.fill("Above its 50-day average with positive momentum.")
    words.press("Tab")
    step(page, "Buy when").click()
    form = page.locator("app-block-form")
    form.get_by_role("button", name="+ Add a condition").click()
    second = form.get_by_role("group", name="Condition 2")
    second.get_by_label("Left side of condition 2").select_option(label="Change in price")
    second.get_by_label("Comparison of condition 2").select_option(">")
    number = second.get_by_label("Number on the right of condition 2")
    number.fill("0")
    number.press("Tab")
    expect(step(page, "Buy when")).to_contain_text("“Change in price” is over 0")
    if v.phone:
        form.get_by_role("button", name="Close").click()

    # A length out of range needs setting up; fixing it clears it.
    step(page, "Average price").click()
    period = page.locator("#set-period")
    period.fill("0")
    period.press("Tab")
    average = step(page, "Average price")
    expect(average).to_contain_text("Needs setup")
    expect(page.get_by_role("tab", name=re.compile(r"Build"))).to_contain_text(re.compile(r"\d"))
    v.check_page("studio-rule-problem")
    period.fill("50")
    period.press("Tab")
    expect(average).to_contain_text("Ready")
    if v.phone:
        form.get_by_role("button", name="Close").click()

    # Edits save on their own (REQ-STRAT-STUDIO-14).
    expect(page.locator(".save-state")).to_have_text("Saved")
    stored = next(
        d for d in v.api("GET", "/api/studio/drafts").json()["items"] if d["name"] == name
    )
    conditions = stored["spec"]["entry"]["conditions"]
    assert len(conditions) == 2, conditions
    assert conditions[1]["right"] == {"type": "constant", "value": 0}, conditions[1]

    # The check on sample data runs the rules and counts signals.
    page.locator(".try").get_by_role("button", name="Check on sample data").click()
    expect(page.locator(".smoke")).to_contain_text("Runs")
    v.check_page("studio-rules-valid")

    # Test: a backtest on three tickers. No tickers is refused first.
    page.get_by_role("tab", name=re.compile(r"Test")).click()
    test = page.locator("app-draft-test")
    # The quick test is the main one: the rest folds under it (U-18).
    test.locator("details.others > summary").click()
    # The starter set of funds fills the field once it loads: clear it.
    clear = test.get_by_role("button", name="Clear all")
    expect(clear).to_be_visible()
    clear.click()
    expect(page.locator("#t-tickers-input")).to_be_visible()
    test.get_by_role("button", name="Run backtest").click()
    expect(test).to_contain_text("Enter at least one ticker.")
    add_tickers(page.locator("#t-tickers-input"), list(EQUITIES))
    start, end = _window(stack)
    page.locator("#t-start").fill(start)
    page.locator("#t-end").fill(end)
    test.get_by_role("button", name="Run backtest").click()
    expect(
        test.locator("app-backtest-result").or_(
            test.get_by_role("status").filter(has_text="No trades")
        )
    ).to_be_visible(timeout=LAB_TIMEOUT)
    v.check_page("studio-backtest")

    # The lab run: the quick suite, then a plain verdict said once (R06).
    test.get_by_role("radio", name=re.compile(r"^Quick")).check()
    # It asks why the rules should work first (REQ-STRAT-STUDIO-23).
    test.get_by_role("button", name="Run lab").click()
    expect(test).to_contain_text("Write at least 20 characters")
    expect(page.locator("#t-hypothesis")).to_be_focused()
    page.locator("#t-hypothesis").fill(HYPOTHESIS)
    test.get_by_role("button", name="Run lab").click()
    result = test.locator("app-lab-run-result")
    expect(result).to_be_visible(timeout=LAB_TIMEOUT)
    expect(result).to_contain_text(re.compile(r"Held up\.|Did not hold up\."))
    expect(result.locator(".plain-verdict")).to_have_count(1)
    # A rule strategy's result leads with one answer, and the robustness
    # tests wait under More figures (REQ-FLOW-TEST-8).
    expect(result.locator("[data-part=verdict]")).to_be_visible()
    tests_heading = result.get_by_role("heading", name=re.compile(r"^Robustness tests"))
    expect(tests_heading).to_be_hidden()
    result.locator("app-flow-result > details.more > summary").click()
    expect(tests_heading).to_be_visible()
    v.check_page("studio-lab-run")

    # A reload, or another device, shows the same two finished runs (REQ-STRAT-STATE-8).
    v.go(f"/studio/{stored['id']}?tab=test")
    expect(result).to_be_visible()
    expect(page.locator("#t-hypothesis")).to_have_value(HYPOTHESIS)

    # The same results in Greek, whose words are longer: still no sideways
    # scroll on a phone and nothing axe finds (REQ-FLOW-TEST-8).
    _language(v, "el")
    v.go(f"/studio/{stored['id']}?tab=test")
    expect(page.locator("html")).to_have_attribute("lang", "el")
    expect(result).to_be_visible()
    result.locator("app-flow-result > details.more > summary").click()
    expect(result.locator("app-flow-result > details.more")).to_have_attribute("open", "")
    v.check_page("studio-results-greek")
    _language(v, "en")
    v.go(f"/studio/{stored['id']}?tab=test")
    expect(page.locator("html")).to_have_attribute("lang", "en")

    # Ship: put it on trial; the strategy page sends you back to the draft to test.
    page.get_by_role("tab", name=re.compile(r"Ship")).click()
    ship = page.locator("app-draft-ship")
    # What the newest test said stands above the button (U-18).
    expect(ship.locator(".stand")).to_be_visible()
    v.check_page("studio-ship")
    ship.get_by_role("button", name="Put on trial").click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_contain_text("Everyone on this install will see")
    expect(dialog).to_contain_text("lab run with the Full tests")
    dialog.get_by_role("button", name="Put on trial").click()
    # Wait for the shipped state. The draft state already says "Put the saved
    # rules on trial", so a bare "on trial" passes before the POST lands and
    # the draft has no strategy id yet (GET /api/strategies/None is a 404).
    expect(ship).to_contain_text("It is on trial")
    draft = next(d for d in v.api("GET", "/api/studio/drafts").json()["items"] if d["name"] == name)
    sid = draft["registered_strategy_id"]
    assert sid, draft
    card = v.api("GET", f"/api/strategies/{sid}").json()
    assert card["status"] == "shadow"
    assert card["metadata"]["hypothesis"] == HYPOTHESIS
    v.go(f"/strategies/{sid}")
    back = page.get_by_role("link", name="Test the draft").first
    expect(back).to_have_attribute("href", re.compile(rf"/studio/{draft['id']}\?tab=test"))
    back.click()
    expect(page.get_by_role("tab", name=re.compile(r"Test"))).to_have_attribute(
        "aria-selected", "true"
    )

    # Build lists the draft as a whole row, with no Open button (F113).
    v.go("/studio")
    row = page.locator("li.draft", has_text=name)
    expect(row.get_by_role("link", name=name)).to_be_visible()
    expect(row.get_by_role("button", name="Open")).to_have_count(0)
    v.check_page("studio-drafts")
    v.guard.assert_clean()


def test_the_server_refuses_a_nameless_draft_and_names_a_broken_rule(browse, stack, viewport):
    """The server is the validator of record: with the console bypassed, a
    draft without a name is refused and a broken rule set is named."""
    v: Visit = browse(stack.trader)
    v.guard.expect_refusal(422, r"/api/studio/drafts$", "a draft needs a name")
    refused = v.api("POST", "/api/studio/drafts", data={"name": "", "kind": "rule", "spec": {}})
    assert refused.status == 422, refused.status
    check = v.api(
        "POST",
        "/api/studio/spec/validate",
        data={"spec": {"version": 1, "name": "x", "indicators": [], "entry": {"type": "all"}}},
    )
    assert check.status == 200, check.status
    body = check.json()
    assert body["valid"] is False and body["issues"], body


# ---- Lab: a sweep, its runs in Lab history, then lab verify -------------------------


def test_a_sweep_lands_in_lab_history_and_lab_verify_reruns_it(browse, stack, viewport):
    v: Visit = browse(stack.trader)
    page = v.go("/lab")
    _more_tool(v, "Sweep")
    expect(page).to_have_url(re.compile(r"/lab/sweeps$"))
    nav = page.get_by_role("navigation", name="Lab screens")
    expect(nav.get_by_role("link", name="Sweep")).to_have_attribute("aria-current", "page")

    # An empty basket is refused in words before anything starts.
    form = page.locator("app-sweep-form")
    form.get_by_role("radio", name="Tickers I type").check()
    form.get_by_role("button", name="Start sweep").click()
    expect(form.get_by_role("alert").filter(has_text="Enter at least one ticker.")).to_be_visible()
    # The basket, the hypothesis and what could go wrong are all missing.
    expect(form.locator("p.summary")).to_contain_text("Fix the 3 highlighted fields")
    expect(page.locator("dialog[open]")).to_have_count(0)
    v.check_page("sweep-refused")

    add_tickers(ticker_field(form, "Tickers"), list(EQUITIES))
    start, end = _window(stack)
    page.locator("#sw-start").fill(start)
    page.locator("#sw-end").fill(end)
    form.get_by_text("Choose strategies").click()
    for box in form.locator("ul.tests input[type=checkbox]:checked").all():
        box.uncheck()
    for key in ("buy_and_hold", "momentum"):
        # Plain titles in the list ("Buy and hold"), never the code id (R04).
        title = _catalog(v, key)["title"]
        form.get_by_role("checkbox", name=title, exact=True).check()
    page.locator("#sw-suite").select_option("quick")
    page.locator("#sw-budget").fill("2")
    # REQ-LAB-RUN-12: a sweep says what it looks for before it starts.
    page.locator("#sw-hypothesis").fill("Trends in these funds persist for weeks")
    page.locator("#sw-premortem").fill("A choppy market whipsaws every entry")
    form.get_by_role("button", name="Start sweep").click()
    dialog = page.locator("dialog[open]")
    expect(dialog).to_contain_text("2 strategies on 3 tickers")
    dialog.get_by_role("button", name="Start sweep").click()
    results = page.locator("app-sweep-result")
    expect(results).to_be_visible(timeout=LAB_TIMEOUT)
    expect(results.get_by_role("table", name=re.compile("Sweep results"))).to_be_attached()
    v.check_touch_targets("sweep-result")
    v.check_page("sweep-result")

    # Lab history keeps every run; open one and read the settings it tried.
    nav.get_by_role("link", name="Lab history").click()
    expect(page).to_have_url(re.compile(r"/lab/ledger$"))
    ledger = page.locator("app-data-table")
    first_run = ledger.locator("a[href^='/lab/ledger/']").first
    expect(first_run).to_be_visible()
    v.check_touch_targets("lab-history")
    v.check_page("lab-history")
    href = first_run.get_attribute("href") or ""
    run_id = href.rsplit("/", 1)[-1]
    first_run.click()
    expect(page).to_have_url(re.compile(rf"/lab/ledger/{re.escape(run_id)}$"))
    expect(page.get_by_role("heading", name="Summary")).to_be_visible()
    expect(page.get_by_role("heading", name="Settings tried")).to_be_visible()
    expect(page.get_by_role("table", name="Every setting this run tried")).to_be_attached()
    # A row opens to show all its settings, and Escape closes it again.
    toggles = page.get_by_role("button", name=re.compile(r"^All settings for No\. \d+$"))
    if toggles.count():
        toggle = toggles.first
        toggle.click()
        expect(toggle).to_have_attribute("aria-expanded", "true")
        expect(page.get_by_role("heading", name=re.compile(r"^No\. \d+ settings$"))).to_be_visible()
        toggle.press("Escape")
        expect(toggle).to_have_attribute("aria-expanded", "false")
    v.check_page("lab-history-run")

    # A run that is not in the ledger says so and links back.
    v.guard.expect_refusal(404, r"/api/lab/ledger/no-such-run$", "unknown lab run")
    page = v.go("/lab/ledger/no-such-run")
    expect(page.get_by_text("No such lab run")).to_be_visible()
    expect(page.get_by_role("link", name="Open Lab history")).to_be_visible()

    # Lab verify reruns the stored run from its manifest: same data, same score.
    started = v.api("POST", "/api/lab/verify", data={"targets": [run_id]})
    assert started.status in (200, 201, 202), started.status
    job = _wait_job(v, started.json()["id"])
    assert job["status"] == "succeeded", job
    verified = v.api("GET", f"/api/lab/verify/jobs/{job['id']}/result").json()
    assert verified["checked"] == 1, verified
    report = verified["reports"][0]
    assert report["target"] == run_id, report
    assert report["moved"] is False, report
    assert report["data_changed"] in (False, None), report
    v.guard.assert_clean()

    # The weekly recheck is an admin job on Schedule; a trader cannot open it.
    page = v.go("/ops/schedule")
    expect(page.get_by_role("heading", level=1)).to_have_text("No access")

    admin: Visit = browse(stack.admin)
    page = admin.go("/ops/schedule")
    picker = page.get_by_label("Run another job now")
    picker.select_option(label="Recheck lab results")
    page.locator("form.run-other").get_by_role("button", name="Run now").click()
    confirm = page.locator("dialog[open]")
    expect(confirm).to_contain_text("Run the recheck lab results now?")
    confirm.get_by_label("Reason").fill("e2e recheck")
    confirm.get_by_role("button", name="Run now").click()
    expect(page.get_by_text(re.compile(r"Started the recheck lab results"))).to_be_visible()
    admin.check_page("schedule-recheck-lab")
    admin.guard.assert_clean()


# ---- Lab: signal check ----------------------------------------------------------------


def test_signal_check_refuses_a_small_basket_and_opens_a_finished_check(browse, stack, viewport):
    v: Visit = browse(stack.trader)
    page = v.go("/lab")
    _more_tool(v, "Signal check")
    expect(page).to_have_url(re.compile(r"/lab/signal-ic$"))
    expect(page.get_by_role("heading", name="Measure a signal")).to_be_visible()
    form = page.locator("app-signal-ic-form")
    # The basket comes before the strategy (F60), with look-ahead presets in days.
    expect(form.get_by_label(re.compile(r"^Look ahead \(days\)"))).to_be_visible()
    form.get_by_role("button", name="Day, week, month").click()
    expect(page.locator("#ic-horizons")).to_have_value("1, 5, 21")

    # Three tickers are too few to rank: the form refuses before anything starts.
    add_tickers(ticker_field(form, "Tickers to test"), list(EQUITIES))
    start, end = _window(stack)
    page.locator("#ic-start").fill(start)
    page.locator("#ic-end").fill(end)
    form.get_by_role("button", name="Measure signal").click()
    expect(form).to_contain_text("Needs at least 10 tickers.")
    expect(form.locator("p.summary")).to_contain_text("highlighted")
    v.check_touch_targets("signal-check-refused")
    v.check_page("signal-check-refused")

    # The canned market has five tickers, so a finished check comes from the
    # API (the server answers n/a under ten) and opens from the Lab.
    started = v.api(
        "POST",
        "/api/lab/signal-ic",
        data={
            "strategy": {"class_path": _catalog(v, "momentum")["class_path"]},
            "universe": list(TICKERS),
            "start": start,
            "end": end,
            "horizons": [1, 5],
        },
    )
    assert started.status in (200, 201, 202), started.text()
    job = _wait_job(v, started.json()["id"])
    assert job["status"] == "succeeded", job

    page = v.go("/lab")
    recent = page.locator("section", has=page.get_by_role("heading", name="Your recent runs"))
    # A row's button names the strategy and its time, never an id; newest first.
    recent.get_by_role("button", name=re.compile(r"^Open signal check of Momentum, ")).first.click()
    result = page.locator("app-signal-ic-result")
    expect(result).to_be_visible(timeout=60_000)
    # Five tickers are too few to rank: the result says so in words.
    expect(result.get_by_role("status")).to_contain_text("Not enough tickers to rank")
    expect(result).to_contain_text("needs at least 10, this one had 5")
    expect(page.locator(".result-panel .head-meta")).to_contain_text("Signal check")
    v.check_page("signal-check-result")
    v.guard.assert_clean()
