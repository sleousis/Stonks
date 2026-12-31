"""What a lab result shows on every screen size (docs/requirements/lab.md).

- a finished run says its figures are hypothetical, shows its window, its
  counts beside the score, and its heatmap as a table that fits a phone;
- a backtest charges the fee schedule a person picks, names it, and shows
  what the trades cost in money and per cent;
- a run stopped while it works shows what it finished and "Stopped before
  the verdict", in the page's one live region, and never a verdict;
- every lab page keeps its controls at 44 px or more on a phone.
"""

from __future__ import annotations

import re
import time
from typing import Any

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import Visit
from tests.e2e.stack import Stack

pytestmark = pytest.mark.e2e

MOMENTUM = "stonks.strategies.examples.momentum:Momentum"
LAB_TIMEOUT = 180_000


def _start(v: Visit, stack: Stack, **over: Any) -> str:
    body = {
        "strategy": {"class_path": MOMENTUM},
        "universe": ["AAA.US", "BBB.US"],
        "start": stack.market_end.replace(year=stack.market_end.year - 1).isoformat(),
        "end": stack.market_end.isoformat(),
        "preset": "quick",
        "budget": 4,
        **over,
    }
    made = v.api("POST", "/api/lab/runs", data=body)
    assert made.ok, made.text()
    return made.json()["id"]


def _ended(v: Visit, job_id: str) -> dict[str, Any]:
    end = time.monotonic() + LAB_TIMEOUT / 1000
    while time.monotonic() < end:
        job = v.api("GET", f"/api/jobs/{job_id}").json()
        if job["status"] not in ("queued", "running"):
            return job
        time.sleep(0.25)
    raise AssertionError(f"{job_id} never ended")


def test_a_result_reads_whole_on_a_phone_with_its_heatmap_as_a_table(browse, stack, viewport):
    v = browse(stack.trader)
    job_id = _start(v, stack, heatmap={})
    assert _ended(v, job_id)["status"] == "succeeded"
    page = v.go(f"/lab?job={job_id}")
    result = page.locator("app-lab-run-result")
    expect(result).to_be_visible(timeout=30_000)
    # REQ-LAB-UI-5, UI-12, LEDG-8: hypothetical, the window, the count by the score.
    expect(result.locator("app-research-only")).to_contain_text("hypothetical")
    expect(result.locator(".window")).to_contain_text(re.compile(r"Data from \d{4}-\d\d-\d\d to"))
    expect(result.locator(".best-score")).to_contain_text(re.compile(r"\(\d+ (try|tries)\)"))
    # REQ-LAB-UI-11: the heatmap is a real table, reachable by keyboard. On a
    # phone it scrolls inside its own frame, so the page never does.
    frame = result.locator("app-param-heatmap .wrap")
    frame.scroll_into_view_if_needed()
    expect(frame).to_have_attribute("tabindex", "0")
    expect(frame.get_by_role("table")).to_be_visible()
    v.check_touch_targets("lab-result")
    v.check_page("lab-result-heatmap")

    # The settings it tried, on its own page.
    run_id = v.api("GET", f"/api/lab/runs/{job_id}/trials").json()["run_id"]
    page = v.go(f"/lab/ledger/{run_id}")
    expect(page.get_by_role("table", name="Every setting this run tried")).to_be_attached()
    expect(page.locator("app-research-only")).to_contain_text("hypothetical")
    v.check_touch_targets("lab-history-run")
    v.check_page("lab-history-run-trials")
    v.guard.assert_clean()


def test_a_backtest_charges_the_fees_a_person_picks_and_names_them(browse, stack, viewport):
    """REQ-LAB-DATA-18, REQ-LAB-DATA-19."""
    v = browse(stack.trader)
    page = v.go("/lab?tickers=AAA.US,BBB.US")
    page.locator("#lab-view-advanced").click()
    fees = page.locator("#bt-cost")
    expect(fees).to_be_visible(timeout=30_000)
    page.locator("#bt-strategy-list").get_by_role("radio", name=re.compile("Buy and hold")).check()
    form = page.locator("app-backtest-form")
    form.get_by_role("textbox", name="Ticker", exact=True).fill("AAA.US")
    fees.select_option("ibkr_tiered")
    expect(page.locator("#bt-cost-hint")).to_contain_text("IBKR Pro Tiered commissions")
    with page.expect_request(
        lambda r: r.method == "POST" and r.url.endswith("/api/lab/backtests")
    ) as sent:
        form.get_by_role("button", name="Run backtest").click()
    assert sent.value.post_data_json["cost_model"] == "ibkr_tiered"

    costs = page.locator("app-backtest-costs")
    expect(costs).to_be_visible(timeout=LAB_TIMEOUT)
    expect(costs).to_contain_text("Charged with IBKR tiered fees.")
    expect(costs).to_contain_text("Total cost")
    expect(costs).to_contain_text(re.compile(r"\d+\.\d\d% of the starting cash"))
    v.check_touch_targets("lab-backtest-costs")
    v.check_page("lab-backtest-costs")
    v.guard.assert_clean()


def test_a_stopped_run_keeps_what_it_finished_and_has_no_verdict(browse, stack, viewport):
    """REQ-LAB-STATE-2, and the announcement half of REQ-LAB-UI-11."""
    v = browse(stack.trader)
    job_id = _start(v, stack, preset="standard", budget=400)
    page = v.go(f"/lab?job={job_id}")
    panel = page.locator(".result-panel")
    stop = panel.get_by_role("button", name="Stop this run")
    expect(stop).to_be_visible(timeout=30_000)
    # Let at least one setting finish, so there is something to keep.
    expect(panel.locator("app-trials-table")).to_be_visible(timeout=60_000)
    stop.click()
    dialog = page.locator("dialog[open]")
    dialog.get_by_role("button", name="Cancel job").click()

    left = panel.locator("app-lab-partial-result")
    expect(left).to_be_visible(timeout=60_000)
    expect(left.get_by_role("heading", name="Stopped before the verdict")).to_be_visible()
    expect(left.locator(".stages [data-state='done']").first).to_be_visible()
    expect(left.locator(".stages [data-state='stopped']")).to_have_count(1)
    expect(left.locator("app-trials-table")).to_be_visible()
    expect(panel.locator(".panel-body > [aria-live]")).to_contain_text("Stopped before the verdict")
    # The words never took the keyboard, and no verdict shows.
    assert page.evaluate("() => !document.activeElement?.closest('app-lab-partial-result')")
    expect(panel.locator("#lab-verdict")).to_have_count(0)
    v.check_touch_targets("lab-stopped")
    v.check_page("lab-stopped")
    v.guard.assert_clean()


LAB_PAGES = (
    "/lab",
    "/lab/sweeps",
    "/lab/signal-ic",
    "/lab/ledger",
    "/lab/research",
    "/lab/factors",
    "/lab/factors/bench",
)


def test_every_lab_page_is_usable_by_touch(browse, stack, viewport):
    """REQ-LAB-UI-2: 44 px controls, no sideways scroll, nothing behind a hover title."""
    v = browse(stack.trader)
    for path in LAB_PAGES:
        page = v.go(path)
        expect(page.get_by_role("heading", level=1)).to_be_visible()
        page.wait_for_load_state("networkidle")
        v.check_touch_targets(path)
        v.check_page(f"touch {path}")
        expect(page.locator("main button[title], main input[title]")).to_have_count(0)
    v.guard.assert_clean()
