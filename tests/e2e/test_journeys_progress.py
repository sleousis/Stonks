"""Live job progress in the console (docs/design/live-progress.md).

A lab run shows its live progress while it runs and keeps its steps as
"Where the time went" once it ends; the Jobs page lists jobs with a thin
bar and opens one in place. Each test runs on desktop and on a phone.
"""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import expect

from tests.e2e.ticker_field import add_tickers

pytestmark = pytest.mark.e2e

BUY_AND_HOLD = "stonks.strategies.examples.buy_and_hold:BuyAndHold"


def test_lab_run_shows_live_progress_then_where_the_time_went(browse, stack, viewport):
    v = browse(stack.trader)
    page = v.go("/lab")
    page.locator("#lab-view-advanced").click()
    page.get_by_role("tab", name="Lab run").click()
    form = page.locator("#lab-panel-lab_run")
    # The picker loads the catalog first; only then does it offer "Show all".
    expect(form.get_by_role("radio").first).to_be_visible()
    more = form.get_by_role("button", name=re.compile(r"^Show all \d+ strategies"))
    if more.count():
        more.click()
    form.get_by_role("radio", name=re.compile(r"^Momentum\b")).check()
    add_tickers(page.locator("#lr-tickers-input"), ["AAA.US", "BBB.US"])
    start = stack.market_end.replace(year=stack.market_end.year - 1)
    page.locator("#lr-start").fill(start.isoformat())
    page.locator("#lr-end").fill(stack.market_end.isoformat())
    form.get_by_role("radio", name=re.compile("^Quick")).check()
    page.get_by_role("button", name="Start lab run").click()

    result = page.locator("section", has=page.get_by_role("heading", name="Result"))
    live = result.locator("app-live-progress")
    # The click has a visible result at once: the job shows before its first event.
    expect(live).to_be_visible()
    expect(result).to_contain_text(re.compile("Held up\\.|Did not hold up\\."), timeout=180_000)

    # Finished: the bar gives way to the outcome, and the steps stay as
    # "Where the time went", each with how long it took.
    expect(live.locator("progress")).to_have_count(0)
    expect(live).to_contain_text("Lab run: Finished.")
    toggle = live.get_by_role("button", name="Where the time went")
    expect(toggle).to_have_attribute("aria-expanded", "false")
    toggle.click()
    expect(toggle).to_have_attribute("aria-expanded", "true")
    tree = live.locator(".tree")
    expect(tree).to_contain_text("Tuning")
    expect(tree.locator('[data-status="done"]').first).to_be_visible()
    v.check_page("lab-run-time-went")


#: Samples the live progress block every 100 ms in the page, keeping each
#: distinct reading: the percent and the text of each line of the active
#: path (level 0 the task, 1 the step inside it, 2 the sub-step).
_SAMPLER = """() => {
  window.__progress = [];
  let last = '';
  window.__sampler = setInterval(() => {
    const live = document.querySelector('app-live-progress');
    const pct = live?.querySelector('.pct')?.textContent?.trim();
    if (!pct) return;
    const lines = [0, 1, 2].map(
      (n) => live.querySelector(`.path .line[data-level="${n}"] .line-text`)?.textContent?.trim() ?? null,
    );
    const key = JSON.stringify([pct, lines]);
    if (key !== last) {
      last = key;
      window.__progress.push({ pct, lines });
    }
  }, 100);
}"""


def test_lab_run_progress_moves_while_it_runs(browse, stack, viewport):
    """The owner's ask: while a run works, the page shows a percent, the
    task, the step inside it and the sub-step, and all of them move."""
    v = browse(stack.trader)
    page = v.go("/lab")
    page.locator("#lab-view-advanced").click()
    page.get_by_role("tab", name="Lab run").click()
    form = page.locator("#lab-panel-lab_run")
    expect(form.get_by_role("radio").first).to_be_visible()
    more = form.get_by_role("button", name=re.compile(r"^Show all \d+ strategies"))
    if more.count():
        more.click()
    form.get_by_role("radio", name=re.compile(r"^Momentum\b")).check()
    add_tickers(page.locator("#lr-tickers-input"), ["AAA.US", "BBB.US"])
    start = stack.market_end.replace(year=stack.market_end.year - 1)
    page.locator("#lr-start").fill(start.isoformat())
    page.locator("#lr-end").fill(stack.market_end.isoformat())
    # Standard tests and 60 settings: long enough (several seconds) to watch.
    form.get_by_role("radio", name=re.compile("^Standard")).check()
    form.locator("details.advanced > summary").click()
    page.locator("#lr-budget").fill("60")

    page.evaluate(_SAMPLER)
    page.get_by_role("button", name="Start lab run").click()
    result = page.locator("section", has=page.get_by_role("heading", name="Result"))
    live = result.locator("app-live-progress")
    expect(live.locator(".pct")).to_be_visible(timeout=30_000)
    expect(live.locator(".path .line")).not_to_have_count(0)
    expect(result).to_contain_text(re.compile(r"Held up\.|Did not hold up\."), timeout=240_000)
    seen = page.evaluate("() => { clearInterval(window.__sampler); return window.__progress; }")

    percents = [int(s["pct"].rstrip("%")) for s in seen]
    assert all(re.fullmatch(r"\d+%", s["pct"]) for s in seen), seen
    assert len(set(percents)) >= 3, percents
    assert percents[-1] > percents[0], percents
    tasks = {s["lines"][0] for s in seen if s["lines"][0]}
    steps = {s["lines"][1] for s in seen if s["lines"][1]}
    subs = {s["lines"][2] for s in seen if s["lines"][2]}
    assert any(t.startswith("Tuning") for t in tasks), tasks
    assert any(t.startswith("Robustness tests") for t in tasks), tasks
    assert len(tasks) >= 2, tasks
    assert len(steps) >= 2, steps
    assert len(subs) >= 2, subs
    assert any(re.search(r"Trial \d+", t) for t in steps), steps


def test_jobs_page_lists_jobs_and_opens_one_in_place(browse, stack, viewport):
    v = browse(stack.admin)
    made = v.api(
        "POST",
        "/api/lab/backtests",
        data={
            "strategy": {"class_path": BUY_AND_HOLD, "params": {"ticker": "AAA.US"}},
            "universe": ["AAA.US"],
            "start": stack.market_end.replace(year=stack.market_end.year - 1).isoformat(),
            "end": stack.market_end.isoformat(),
        },
    )
    assert made.ok, made.text()

    page = v.go("/ops/jobs")
    expect(page.get_by_role("heading", level=1)).to_have_text("Jobs")
    row = page.locator(".job-row", has=page.locator(".row-label", has_text="Backtest")).first
    expect(row).to_be_visible()
    toggle = row.locator("button.row-toggle")
    expect(toggle).to_have_attribute("aria-expanded", "false")
    toggle.click()
    expect(toggle).to_have_attribute("aria-expanded", "true")
    detail = row.locator("app-live-progress")
    expect(detail).to_be_visible()
    expect(detail).to_contain_text("Backtest")
    v.check_page("jobs")
