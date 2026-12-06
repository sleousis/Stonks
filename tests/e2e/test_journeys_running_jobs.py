"""The running-jobs indicator in the top bar (docs/design/live-progress.md).

Hidden while nothing runs. While a job runs it shows the count and opens a
short list (kind, step line, percent, time left) whose rows open the job's
page: the lab page for lab runs. The lab page follows the job with only the
active path open. Runs on desktop and on a phone.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

pytestmark = pytest.mark.e2e

MOMENTUM = "stonks.strategies.examples.momentum:Momentum"


def _shot(page: Page, name: str) -> None:
    """Screenshots for the review, when STONKS_UX_SHOTS names a folder."""
    folder = os.environ.get("STONKS_UX_SHOTS")
    if folder:
        Path(folder).mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(Path(folder) / f"{name}.png"))


def test_top_bar_lists_running_jobs_and_opens_one(browse, stack, viewport):
    v = browse(stack.trader)
    page = v.go("/")
    jobs_button = page.locator("app-running-jobs button.jobs-button")
    expect(page.get_by_role("heading", level=1)).to_be_visible()
    # Nothing runs for this person yet: the indicator is not there at all.
    expect(jobs_button).to_have_count(0)

    # A long lab run (Standard tests, many settings) so it is still running.
    started = v.api(
        "POST",
        "/api/lab/runs",
        data={
            "strategy": {"class_path": MOMENTUM},
            "universe": ["AAA.US", "BBB.US"],
            "start": stack.market_end.replace(year=stack.market_end.year - 1).isoformat(),
            "end": stack.market_end.isoformat(),
            "preset": "standard",
            "budget": 1000,
        },
    )
    assert started.ok, started.text()
    job_id = started.json()["id"]
    try:
        page = v.go("/")
        expect(jobs_button).to_be_visible(timeout=30_000)
        expect(jobs_button).to_contain_text(re.compile(r"Jobs: \d+ running"))
        expect(jobs_button).to_have_attribute("aria-expanded", "false")
        box = jobs_button.bounding_box()
        assert box and box["height"] >= (43.5 if v.phone else 39.5), box
        _shot(page, f"running-jobs-{viewport}-closed")

        jobs_button.click()
        sheet = page.locator("#running-jobs")
        expect(sheet).to_be_visible()
        expect(jobs_button).to_have_attribute("aria-expanded", "true")
        expect(sheet.get_by_role("heading", name="Running jobs")).to_be_visible()
        row = sheet.locator("a.job", has_text="Lab run").first
        expect(row).to_be_visible()
        expect(row).to_contain_text(re.compile(r"\d+%|Waiting"))
        expect(sheet.get_by_role("link", name=re.compile("^All jobs"))).to_have_attribute(
            "href", "/ops/jobs"
        )
        row_box = row.bounding_box()
        assert row_box and row_box["height"] >= 43.5, row_box
        _shot(page, f"running-jobs-{viewport}-open")
        v.check_page("running-jobs-open")

        # Escape closes it and gives focus back to the button.
        page.keyboard.press("Escape")
        expect(sheet).to_have_count(0)
        expect(jobs_button).to_be_focused()

        jobs_button.click()
        sheet.locator("a.job", has_text="Lab run").first.click()
        expect(page).to_have_url(re.compile(rf"/lab\?job={job_id}$"))
        live = page.locator(".result-panel app-live-progress")
        expect(live).to_be_visible()
        # The owner's answer (PR 98): the full step tree starts closed here too.
        toggle = live.get_by_role("button", name="Show all steps")
        expect(toggle).to_be_visible(timeout=30_000)
        expect(toggle).to_have_attribute("aria-expanded", "false")
        expect(live.locator(".tree")).to_have_count(0)
    finally:
        v.api("POST", f"/api/jobs/{job_id}/cancel")
