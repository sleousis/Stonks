"""REQ-UX-PERF-1: the CI performance check reads Lighthouse reports and the
320 px reflow measure, and only warns."""

from __future__ import annotations

from pathlib import Path

import yaml

from tests.e2e.perf_check import (
    PAGES,
    Finding,
    budget_findings,
    median_metrics,
    metrics_of,
    reflow_finding,
    summary_table,
    warn,
)

ROOT = Path(__file__).resolve().parents[2]


def _report(lcp: float, cls: float, tbt: float) -> dict:
    return {
        "audits": {
            "largest-contentful-paint": {"numericValue": lcp},
            "cumulative-layout-shift": {"numericValue": cls},
            "total-blocking-time": {"numericValue": tbt},
            "speed-index": {"numericValue": 1.0},
        }
    }


def test_the_requirement_pages_are_measured():
    assert PAGES == {"Today": "/", "Portfolio": "/portfolios", "Strategies": "/strategies"}


def test_metrics_come_from_the_lighthouse_audits():
    assert metrics_of(_report(2100, 0.02, 90)) == {
        "largest-contentful-paint": 2100.0,
        "cumulative-layout-shift": 0.02,
        "total-blocking-time": 90.0,
    }
    assert metrics_of({}) == {}
    assert metrics_of({"audits": {"largest-contentful-paint": {}}}) == {}


def test_the_median_tames_one_slow_run():
    runs = [metrics_of(_report(v, 0.0, 0.0)) for v in (2000, 9000, 2200)]
    assert median_metrics(runs)["largest-contentful-paint"] == 2200.0
    assert median_metrics([]) == {}


def test_only_metrics_over_budget_warn():
    assert budget_findings("Today", metrics_of(_report(2500, 0.1, 200))) == []
    found = budget_findings("Today", metrics_of(_report(3100, 0.25, 450)))
    assert [f.text for f in found] == [
        "LCP 3100 ms is over the budget of 2500 ms",
        "CLS 0.250 is over the budget of 0.100",
        "TBT 450 ms is over the budget of 200 ms",
    ]


def test_a_page_wider_than_320_px_warns():
    assert reflow_finding("Today", 320, 320) is None
    found = reflow_finding("Portfolio", 352, 320)
    assert found == Finding("Portfolio", "scrolls sideways at 320 px: the page is 352 px wide")
    assert warn(found).startswith("::warning title=Console performance (Portfolio)::")


def test_the_summary_has_a_row_per_page():
    table = summary_table(
        {"Today": metrics_of(_report(2100, 0.01, 300))}, {"Today": 320, "Portfolio": 400}
    )
    lines = table.strip().splitlines()
    assert len(lines) == 2 + len(PAGES)
    assert "300 ms (over)" in lines[2] and "320 px" in lines[2]
    assert "not measured" in lines[3] and "400 px" in lines[3]


def test_the_ci_step_warns_and_never_fails_the_build():
    flow = yaml.safe_load((ROOT / ".github/workflows/e2e.yml").read_text(encoding="utf-8"))
    job = flow["jobs"]["perf"]
    assert job["continue-on-error"] is True
    assert any("tests.e2e.perf_check" in str(step.get("run", "")) for step in job["steps"])
    # The required check does not wait on it.
    assert "perf" not in flow["jobs"]["e2e"]["needs"]
