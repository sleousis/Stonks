"""Check a lab result again from the console (REQ-LAB-REPRO-7).

A trader opens a run in Lab history, reads when its data was read
(REQ-UX-RESIL-7), follows Check it again, reruns it and reads the saved
score beside the score now. The check is then listed under Recent checks.
"""

from __future__ import annotations

import time
from typing import Any

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import Visit
from tests.e2e.stack import Stack

pytestmark = pytest.mark.e2e

MOMENTUM = "stonks.strategies.examples.momentum:Momentum"
TIMEOUT = 180_000


def _ended(v: Visit, job_id: str) -> dict[str, Any]:
    end = time.monotonic() + TIMEOUT / 1000
    while time.monotonic() < end:
        job = v.api("GET", f"/api/jobs/{job_id}").json()
        if job["status"] not in ("queued", "running"):
            return job
        time.sleep(0.25)
    raise AssertionError(f"{job_id} never ended")


def _lab_run(v: Visit, stack: Stack) -> str:
    made = v.api(
        "POST",
        "/api/lab/runs",
        data={
            "strategy": {"class_path": MOMENTUM},
            "universe": ["AAA.US", "BBB.US"],
            "start": stack.market_end.replace(year=stack.market_end.year - 1).isoformat(),
            "end": stack.market_end.isoformat(),
            "preset": "quick",
            "budget": 2,
        },
    )
    assert made.ok, made.text()
    assert _ended(v, made.json()["id"])["status"] == "succeeded"
    runs = v.api("GET", "/api/lab/ledger").json()["items"]
    return runs[0]["id"]


def test_a_trader_checks_a_run_again_from_its_page(browse, stack, viewport):
    v = browse(stack.trader)
    run_id = _lab_run(v, stack)

    page = v.go(f"/lab/ledger/{run_id}")
    expect(page.get_by_text("read on", exact=False)).to_be_visible(timeout=30_000)
    page.get_by_role("link", name="Check it again").first.click()
    expect(page).to_have_url(f"{stack.base_url}/lab/verify?target={run_id}")
    expect(page.get_by_label("Lab run or strategy")).to_have_value(run_id)

    page.get_by_role("button", name="Check again").click()
    report = page.locator(".report").first
    expect(report).to_be_visible(timeout=TIMEOUT)
    expect(report.locator(".scores")).to_contain_text("Saved score")
    expect(report.locator(".scores")).to_contain_text("Score now")
    # nothing changed under it since the run
    expect(page.locator(".summary")).to_have_text("Same score on the data today.")
    expect(page.locator(".history li").first).to_contain_text(run_id)
    # nothing scrolls the page sideways on a phone
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
