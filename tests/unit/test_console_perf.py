"""REQ-UX-PERF-1, REQ-QUAL-PERF-3: the CI performance check reads Lighthouse
reports, the 320 px reflow measure and a throttled phone's web vitals, and
only warns."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from stonks.store.state import SqliteState
from tests.e2e.perf_check import (
    LOADS,
    MAIN_PAGES,
    PAGES,
    VITALS,
    Finding,
    budget_findings,
    category_findings,
    interaction_findings,
    load_summary,
    median_metrics,
    metrics_of,
    reflow_finding,
    summary_table,
    vitals_findings,
    vitals_tables,
    warn,
)
from tests.e2e.web_vitals import layout_shift, moved, percentile_75, slowest_interaction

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


def test_a_page_under_100_in_seo_or_best_practices_names_the_failed_audit():
    refs = [{"id": "robots-txt", "weight": 1}, {"id": "note", "weight": 0}]
    report = {
        "categories": {
            "seo": {"score": 0.91, "auditRefs": refs},
            "best-practices": {"score": 1, "auditRefs": []},
        },
        "audits": {"robots-txt": {"score": 0}, "note": {"score": 0}},
    }
    assert category_findings("Today", report) == [Finding("Today", "SEO is 91 of 100: robots-txt")]
    assert [f.text for f in category_findings("Today", {})] == [
        "Best practices was not measured",
        "SEO was not measured",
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


# ---- web vitals of a throttled phone ------------------------------------------


def _shift(at: float, value: float) -> dict:
    return {"at": at, "value": value, "moved": [f"box {at}"]}


def test_layout_shift_is_the_worst_session_window():
    assert layout_shift([]) == 0.0
    # One window while shifts come less than a second apart.
    assert layout_shift([_shift(0, 0.02), _shift(900, 0.03)]) == pytest.approx(0.05)
    # A quiet second closes the window, and the worst one counts.
    assert layout_shift([_shift(0, 0.02), _shift(1000, 0.03)]) == pytest.approx(0.03)
    # A window is at most 5 s long, however steady the shifts are.
    steady = [_shift(i * 900, 0.01) for i in range(8)]
    assert layout_shift(steady) == pytest.approx(0.06)


def test_a_failure_names_what_moved_the_most_first():
    text = moved([_shift(5, 0.01), _shift(9, 0.2)])
    assert text.splitlines()[0] == "0.200 at 9 ms: box 9"


def test_p75_is_the_nearest_rank():
    assert percentile_75([100]) == 100
    assert percentile_75([5, 1, 4, 2, 3]) == 4
    with pytest.raises(ValueError):
        percentile_75([])


def test_an_interaction_is_as_slow_as_its_slowest_event():
    assert slowest_interaction([]) == 0.0
    assert slowest_interaction([{"id": 1, "ms": 24}, {"id": 1, "ms": 136}]) == 136.0


def _loads(*lcp: float, cls: float = 0.01, content: float = 900) -> list[dict[str, float]]:
    return [{"lcp": v, "cls": cls, "content": content} for v in lcp]


def test_the_pages_and_budgets_the_requirements_name():
    assert LOADS == 5  # REQ-UX-TODAY-9: the median of 5 loads
    assert set(PAGES) <= set(MAIN_PAGES)
    for name in PAGES:
        assert VITALS[name].budgets == {"lcp": 2500.0, "cls": 0.1}
    # REQ-OPS-PERF-9: over Tailscale, REQ-ADV-XC-9: the options and engine pages
    for name in ("Health", "Schedule", "Halts"):
        assert VITALS[name].budgets == {"content": 2000.0}
        assert "Tailscale" in VITALS[name].link.name
    for name in ("Options", "Intraday engine"):
        assert VITALS[name].budgets == {"content": 2500.0}
    # REQ-DATA-PERF-1: the Data page's first view with its data, on a phone on 4G
    assert VITALS["Data"].budgets == {"filled": 2000.0}
    assert VITALS["Data"].link.name == "Fast 4G"
    for part in ("daily prices", "app-coverage-panel", "summary-strip"):
        assert part in (VITALS["Data"].filled or "")


def test_the_strategies_page_is_measured_with_500_strategies(tmp_path):
    """REQ-STRAT-LIM-7: usable in under 2 s on a mid-range phone over 4G."""
    page = VITALS["500 strategies"]
    assert (page.path, page.budgets, page.link.name) == (
        "/strategies",
        {"filled": 2000.0},
        "Fast 4G",
    )
    path = tmp_path / "state.sqlite"
    with SqliteState(path) as state:
        state.migrate()
    assert page.prepare is not None
    page.prepare(SimpleNamespace(data_dir=tmp_path))
    page.prepare(SimpleNamespace(data_dir=tmp_path))  # a second call adds nothing
    with SqliteState(path) as state:
        assert state.sql("SELECT COUNT(*) AS n FROM strategies")[0]["n"] == 500


def test_one_slow_load_in_five_passes_and_two_warn():
    assert vitals_findings("Orders", _loads(1000, 1000, 1000, 1000, 9000)) == []
    found = vitals_findings("Orders", _loads(1000, 1000, 1000, 2600, 9000))
    assert [f.text for f in found] == ["LCP 2600 ms at p75 is over the budget of 2500 ms"]


def test_today_also_warns_on_its_median():
    found = vitals_findings("Today", _loads(2000, 2000, 2700, 2800, 2900))
    assert [f.text for f in found] == [
        "LCP 2800 ms at p75 is over the budget of 2500 ms",
        "LCP 2700 ms at the median is over the budget of 2500 ms",
    ]


def test_a_page_that_never_loaded_warns_instead_of_passing():
    assert [f.text for f in vitals_findings("Health", [])] == ["First content was not measured"]
    assert load_summary([{"cls": 0.0}]) == {"cls": 0.0}


def test_a_slow_interaction_warns():
    assert interaction_findings({"Open a sheet": [200] * 5}) == []
    found = interaction_findings({"Type in a filter": [40, 40, 40, 240, 320]})
    assert [(f.page, f.text) for f in found] == [
        ("Type in a filter", "the next paint took 240 ms, over the budget of 200 ms")
    ]


def test_the_vitals_tables_mark_what_is_over():
    text = vitals_tables({"Health": _loads(1, content=2400)}, {"Open a sheet": [300], "X": []})
    health = next(line for line in text.splitlines() if line.startswith("| Health"))
    assert "2400 ms (over)" in health and "4G over Tailscale" in health
    assert "| Open a sheet | 300 ms (over) |" in text and "| X | not measured |" in text
    assert "| Today | " + "not measured | " * 4 + "Fast 4G |" in text
