"""Lighthouse, the 320 px reflow check and the web vitals of a throttled
phone over the seeded e2e stack (REQ-UX-PERF-1, REQ-QUAL-PERF-3). It only
warns: the CI step that runs it never fails the build, and this script always
exits 0 unless it could not run at all.

    uv run python -m tests.e2e.perf_check [--out perf-report] [--runs 3]

Steps:

1. Build and start the e2e stack (:mod:`tests.e2e.stack`) and sign the
   seeded trader in, in a Chromium that Playwright starts with a remote
   debugging port, so Lighthouse measures the signed-in pages.
2. Reflow: each page at 320 x 640 CSS px. A page wider than its viewport
   scrolls sideways (WCAG 1.4.10) and gets a warning.
3. Lighthouse (``npx lighthouse``, phone form factor, Fast 4G with a 4x
   slower CPU) on Today, Portfolio and Strategies, ``--runs`` times each. The
   median of each metric is checked against :data:`BUDGETS`, and every audit
   of :data:`CATEGORIES` that fails is named.
4. Web vitals (:mod:`tests.e2e.web_vitals`): cold loads with the CPU and the
   link really slowed, :data:`LOADS` times each, read at the 75th percentile
   (:data:`VITALS`). Today's largest paint is also read at the median
   (REQ-UX-TODAY-9), the operator pages load over a 4G link with a tunnel's
   round trip (REQ-OPS-PERF-9), and the options and engine pages have their
   own first content budget (REQ-ADV-XC-9).
5. Interactions: the time to the next paint of opening a sheet, switching
   portfolio and typing in a filter, with the CPU slowed
   (:data:`INP_BUDGET_MS`, REQ-UX-PERF-2).

Every finding is a GitHub ``::warning::`` line, and the summary table goes
to ``$GITHUB_STEP_SUMMARY`` when set. The raw Lighthouse JSON stays in
``--out`` for the workflow to upload.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from tests.e2e.web_vitals import (
    FAST_4G,
    OBSERVER,
    PHONE,
    TAILSCALE_4G,
    Link,
    filled_script,
    layout_shift,
    percentile_75,
    slowest_interaction,
    throttle,
    vitals,
)

#: The console event stream, open for as long as a page is.
EVENTS_URL = "**/api/console/events"

#: The pages the requirement names, by the words people see.
PAGES: dict[str, str] = {"Today": "/", "Portfolio": "/portfolios", "Strategies": "/strategies"}

#: The pages a trader opens every day. tests/e2e/test_web_vitals.py holds
#: each one's layout shift, which fails the build.
MAIN_PAGES: dict[str, str] = {
    **PAGES,
    "Strategy Studio": "/studio",
    "Lab": "/lab",
    "Orders": "/orders",
    "Insights": "/insights",
    "Charts": "/charts",
    "Journal": "/journal",
    "Watchlists": "/watchlists",
    "Screener": "/screener",
    "Calendar": "/calendar",
    "Notifications": "/notifications",
}

#: Cold loads per page for the web vitals.
LOADS = 5

#: Core Web Vitals "good" for an interaction (https://web.dev/articles/inp).
INP_BUDGET_MS = 200.0

#: What a load reports -> (label, unit). ``content`` is when the page's own
#: heading shows, not the frame around it. ``filled`` is when a page's
#: ``filled`` test holds: its first view shows data, not a skeleton.
LOAD_METRICS: dict[str, tuple[str, str]] = {
    "lcp": ("LCP", "ms"),
    "cls": ("CLS", ""),
    "content": ("First content", "ms"),
    "filled": ("First view filled", "ms"),
}


@dataclass(frozen=True)
class VitalsPage:
    """One page's cold loads: who opens it, over what, and its budgets."""

    path: str
    budgets: Mapping[str, float]
    person: Literal["trader", "admin"] = "trader"
    link: Link = FAST_4G
    #: JavaScript that is true once the first view shows its data.
    filled: str | None = None
    #: Changes the stack first. Such a page is measured last, after every
    #: other page and the interactions.
    prepare: Callable[[Any], None] | None = None


_GOOD = {"lcp": 2500.0, "cls": 0.1}

#: The Data page's first view: the freshness sentence, the coverage rows and
#: the last update (REQ-DATA-PERF-1).
_DATA_FILLED = (
    "document.querySelector('app-page-header')?.textContent.includes('daily prices')"
    " && document.querySelector('app-coverage-panel tbody tr')"
    " && document.querySelector('.summary-strip')"
)

#: How many strategies REQ-STRAT-LIM-7 names.
MANY_STRATEGIES = 500

#: The Strategies page shows rows a person can open.
_STRATEGIES_FILLED = "document.querySelector('main .strategy-table a.row-link')"


def register_strategies(stack: Any, total: int = MANY_STRATEGIES) -> None:
    """Fill the stack's registry up to ``total`` strategies."""
    from stonks.store.state import SqliteState

    now = "2026-01-02T00:00:00+00:00"
    with SqliteState(stack.data_dir / "state.sqlite") as state, state.transaction():
        have = state.sql("SELECT COUNT(*) AS n FROM strategies")[0]["n"]
        state.con.executemany(
            "INSERT INTO strategies (id, class_path, params_json, artifact_path, status,"
            " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    f"many_{i:04d}",
                    "stonks.strategies.examples.buy_and_hold:BuyAndHold",
                    json.dumps({"ticker": "CCC.US", "allocation": 0.5}),
                    f"many_{i:04d}",
                    ("shadow", "active", "retired")[i % 3],
                    now,
                    now,
                )
                for i in range(total - have)
            ],
        )


#: Page name -> how its loads are measured.
VITALS: dict[str, VitalsPage] = {
    **{name: VitalsPage(MAIN_PAGES[name], _GOOD) for name in (*PAGES, "Orders", "Insights")},
    "Options": VitalsPage("/options", {"content": 2500.0}),
    "Intraday engine": VitalsPage("/live", {"content": 2500.0}, "admin"),
    "Health": VitalsPage("/health", {"content": 2000.0}, "admin", TAILSCALE_4G),
    "Schedule": VitalsPage("/ops/schedule", {"content": 2000.0}, "admin", TAILSCALE_4G),
    "Halts": VitalsPage("/ops/halts/all", {"content": 2000.0}, "admin", TAILSCALE_4G),
    "Data": VitalsPage("/data", {"filled": 2000.0}, "admin", FAST_4G, _DATA_FILLED),
    # REQ-STRAT-LIM-7: usable means its first rows are there to open
    f"{MANY_STRATEGIES} strategies": VitalsPage(
        "/strategies",
        {"filled": 2000.0},
        filled=_STRATEGIES_FILLED,
        prepare=register_strategies,
    ),
}

#: Lighthouse audit id -> (label, budget, unit). Over budget is a warning.
BUDGETS: dict[str, tuple[str, float, str]] = {
    "largest-contentful-paint": ("LCP", 2500.0, "ms"),
    "cumulative-layout-shift": ("CLS", 0.1, ""),
    "total-blocking-time": ("TBT", 200.0, "ms"),
}

#: Lighthouse categories every page passes in full, by the name in the report.
#: Accessibility has its own gate that fails the build (test_accessibility.py).
CATEGORIES: dict[str, str] = {"best-practices": "Best practices", "seo": "SEO"}

#: The narrowest phone the console supports (WCAG 1.4.10 reflow).
REFLOW_WIDTH = 320

#: Lighthouse, pinned to a major version so a new release cannot move the numbers.
LIGHTHOUSE = "lighthouse@12"

#: Fast 4G with a 4x slower CPU (docs/design/ux-ease.md Targets).
THROTTLING = (
    "--throttling-method=simulate",
    "--throttling.rttMs=60",
    "--throttling.throughputKbps=9000",
    "--throttling.cpuSlowdownMultiplier=4",
)


@dataclass(frozen=True)
class Finding:
    page: str
    text: str


def metrics_of(report: Mapping[str, object]) -> dict[str, float]:
    """The budgeted metrics of one Lighthouse JSON report (missing ones left out)."""
    audits = report.get("audits")
    out: dict[str, float] = {}
    if not isinstance(audits, Mapping):
        return out
    for audit_id in BUDGETS:
        audit = audits.get(audit_id)
        value = audit.get("numericValue") if isinstance(audit, Mapping) else None
        if isinstance(value, int | float):
            out[audit_id] = float(value)
    return out


def category_findings(page: str, report: Mapping[str, Any]) -> list[Finding]:
    """A finding for each category under 100, with the audits that failed."""
    found: list[Finding] = []
    categories, audits = report.get("categories") or {}, report.get("audits") or {}
    for key, label in CATEGORIES.items():
        category = categories.get(key) or {}
        score = category.get("score")
        if score is None:
            found.append(Finding(page, f"{label} was not measured"))
        elif score < 1:
            failed = [
                ref["id"]
                for ref in category.get("auditRefs", [])
                if ref.get("weight") and (audits.get(ref["id"]) or {}).get("score") not in (None, 1)
            ]
            found.append(Finding(page, f"{label} is {score * 100:.0f} of 100: {', '.join(failed)}"))
    return found


def median_metrics(runs: Sequence[Mapping[str, float]]) -> dict[str, float]:
    """The median of each metric over the runs that measured it."""
    out: dict[str, float] = {}
    for audit_id in BUDGETS:
        values = [r[audit_id] for r in runs if audit_id in r]
        if values:
            out[audit_id] = statistics.median(values)
    return out


def _shown(audit_id: str, value: float) -> str:
    _label, _budget, unit = BUDGETS[audit_id]
    return f"{value:.0f} {unit}" if unit else f"{value:.3f}"


def budget_findings(page: str, metrics: Mapping[str, float]) -> list[Finding]:
    """A finding for each metric over its budget."""
    found: list[Finding] = []
    for audit_id, (label, budget, _unit) in BUDGETS.items():
        value = metrics.get(audit_id)
        if value is not None and value > budget:
            found.append(
                Finding(
                    page,
                    f"{label} {_shown(audit_id, value)} is over the budget of "
                    f"{_shown(audit_id, budget)}",
                )
            )
    return found


def reflow_finding(page: str, scroll_width: int, viewport_width: int) -> Finding | None:
    """A finding when the page is wider than the viewport (it scrolls sideways)."""
    if scroll_width <= viewport_width:
        return None
    return Finding(
        page,
        f"scrolls sideways at {viewport_width} px: the page is {scroll_width} px wide",
    )


def summary_table(rows: Mapping[str, Mapping[str, float]], reflow: Mapping[str, int]) -> str:
    """A Markdown table for the job summary: one row per page."""
    head = ["Page", *(BUDGETS[a][0] for a in BUDGETS), f"Width at {REFLOW_WIDTH} px"]
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for page in PAGES:
        metrics = rows.get(page, {})
        cells = [page]
        for audit_id, (_label, budget, _unit) in BUDGETS.items():
            value = metrics.get(audit_id)
            if value is None:
                cells.append("not measured")
            else:
                mark = " (over)" if value > budget else ""
                cells.append(_shown(audit_id, value) + mark)
        width = reflow.get(page)
        cells.append("not measured" if width is None else f"{width} px")
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines) + "\n"


def warn(finding: Finding) -> str:
    """A GitHub Actions warning annotation."""
    return f"::warning title=Console performance ({finding.page})::{finding.text}"


def load_summary(loads: Sequence[Mapping[str, float]]) -> dict[str, float]:
    """The 75th percentile of each metric over a page's loads."""
    out: dict[str, float] = {}
    for metric in LOAD_METRICS:
        values = [load[metric] for load in loads if metric in load]
        if values:
            out[metric] = percentile_75(values)
    return out


def _metric(metric: str, value: float) -> str:
    unit = LOAD_METRICS[metric][1]
    return f"{value:.0f} {unit}" if unit else f"{value:.3f}"


def vitals_findings(page: str, loads: Sequence[Mapping[str, float]]) -> list[Finding]:
    """A finding for each budget the page's loads miss at the 75th
    percentile, and for Today's median largest paint (REQ-UX-TODAY-9)."""
    summary = load_summary(loads)
    found = [
        Finding(
            page,
            f"{LOAD_METRICS[metric][0]} {_metric(metric, summary[metric])} at p75 is over "
            f"the budget of {_metric(metric, budget)}",
        )
        for metric, budget in VITALS[page].budgets.items()
        if metric in summary and summary[metric] > budget
    ]
    found += [
        Finding(page, f"{LOAD_METRICS[metric][0]} was not measured")
        for metric in VITALS[page].budgets
        if metric not in summary
    ]
    paints = [load["lcp"] for load in loads if "lcp" in load]
    if page == "Today" and paints and (middle := statistics.median(paints)) > _GOOD["lcp"]:
        found.append(
            Finding(page, f"LCP {middle:.0f} ms at the median is over the budget of 2500 ms")
        )
    return found


def interaction_findings(times: Mapping[str, Sequence[float]]) -> list[Finding]:
    """A finding for each interaction slower than the budget at p75."""
    return [
        Finding(name, f"the next paint took {slow:.0f} ms, over the budget of 200 ms")
        for name, values in times.items()
        if values and (slow := percentile_75(values)) > INP_BUDGET_MS
    ]


def vitals_tables(
    loads: Mapping[str, Sequence[Mapping[str, float]]], times: Mapping[str, Sequence[float]]
) -> str:
    """The web vitals as Markdown: one row per page, then per interaction."""
    head = ["Page (p75, cold)", *(label for label, _unit in LOAD_METRICS.values()), "Link"]
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for name, page in VITALS.items():
        summary = load_summary(loads.get(name, ()))
        cells = [name]
        for metric in LOAD_METRICS:
            if metric not in summary:
                cells.append("not measured")
                continue
            budget = page.budgets.get(metric)
            over = " (over)" if budget is not None and summary[metric] > budget else ""
            cells.append(_metric(metric, summary[metric]) + over)
        lines.append("| " + " | ".join([*cells, page.link.name]) + " |")
    lines += ["", "| Interaction (p75, 4x CPU) | Next paint |", "|---|---|"]
    for name, values in times.items():
        slow = percentile_75(values) if values else None
        over = " (over)" if slow is not None and slow > INP_BUDGET_MS else ""
        lines.append(f"| {name} | {'not measured' if slow is None else f'{slow:.0f} ms'}{over} |")
    return "\n".join(lines) + "\n"


# ---- the run (needs the e2e stack, Chromium and Node) ----------------------------


def _lighthouse(url: str, port: int, out: Path) -> dict[str, Any]:
    npx = shutil.which("npx")
    if npx is None:
        raise RuntimeError("npx is not on PATH; Lighthouse needs Node")
    cmd = [
        npx,
        "--yes",
        LIGHTHOUSE,
        url,
        f"--port={port}",
        f"--only-categories={','.join(('performance', *CATEGORIES))}",
        "--form-factor=mobile",
        "--disable-storage-reset",
        "--output=json",
        f"--output-path={out}",
        "--quiet",
        *THROTTLING,
    ]
    subprocess.run(cmd, check=True, timeout=300)
    return json.loads(out.read_text(encoding="utf-8"))


def run(out_dir: Path, runs: int) -> int:
    from playwright.sync_api import sync_playwright

    from tests.e2e.stack import build_stack, free_port, start_server, stop_server

    out_dir.mkdir(parents=True, exist_ok=True)
    findings: list[Finding] = []
    medians: dict[str, dict[str, float]] = {}
    widths: dict[str, int] = {}
    loads: dict[str, list[dict[str, float]]] = {}
    times: dict[str, list[float]] = {}
    with tempfile.TemporaryDirectory(prefix="stonks-perf-") as tmp:
        stack = start_server(build_stack(Path(tmp) / "stack"))
        port = free_port()
        try:
            with sync_playwright() as pw:
                context = pw.chromium.launch_persistent_context(
                    str(Path(tmp) / "profile"),
                    headless=True,
                    args=[f"--remote-debugging-port={port}"],
                    base_url=stack.base_url,
                    viewport={"width": REFLOW_WIDTH, "height": 640},
                    service_workers="block",
                )
                page = context.new_page()
                # The event stream never ends, so "networkidle" would never come.
                # Only this tab: Lighthouse opens its own and loads the real thing.
                page.route(EVENTS_URL, lambda route: route.fulfill(status=204))
                _sign_in(page, stack.trader)
                for name, path in PAGES.items():
                    page.goto(path)
                    page.wait_for_load_state("networkidle")
                    width = int(page.evaluate("document.documentElement.scrollWidth"))
                    widths[name] = width
                    if f := reflow_finding(name, width, REFLOW_WIDTH):
                        findings.append(f)
                    reports: list[dict[str, Any]] = []
                    for i in range(runs):
                        target = out_dir / f"{name.lower()}-{i + 1}.json"
                        try:
                            reports.append(_lighthouse(stack.base_url + path, port, target))
                        except (subprocess.SubprocessError, OSError, ValueError) as exc:
                            findings.append(Finding(name, f"Lighthouse run {i + 1} failed: {exc}"))
                    medians[name] = median_metrics([metrics_of(r) for r in reports])
                    if reports:
                        findings.extend(category_findings(name, reports[-1]))
                    findings.extend(budget_findings(name, medians[name]))
                context.close()
                browser = pw.chromium.launch(headless=True)
                try:
                    loads, times = _measure_phone(browser, stack, findings)
                finally:
                    browser.close()
        finally:
            stop_server(stack)
    for name, measured in loads.items():
        findings.extend(vitals_findings(name, measured))
    findings.extend(interaction_findings(times))
    table = summary_table(medians, widths) + "\n" + vitals_tables(loads, times)
    sys.stdout.write(table)
    for f in findings:
        sys.stdout.write(warn(f) + "\n")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write("## Console performance (warnings only)\n\n" + table)
            for f in findings:
                fh.write(f"- {f.page}: {f.text}\n")
    (out_dir / "summary.md").write_text(table, encoding="utf-8")
    return 0


def _cold_load(context: Any, page_spec: VitalsPage) -> dict[str, float]:
    """One load with an empty HTTP cache, a slow CPU and a slow link."""
    page = context.new_page()
    try:
        page.add_init_script(OBSERVER)
        if page_spec.filled:
            page.add_init_script(filled_script(page_spec.filled))
        cdp = throttle(page, page_spec.link)
        cdp.send("Network.clearBrowserCache")
        page.goto(page_spec.path)
        page.locator("main#main h1").first.wait_for()
        page.wait_for_load_state("networkidle")
        # A late block (a deferred card, a web font) still counts.
        page.wait_for_timeout(1000)
        seen = vitals(page)
    finally:
        page.close()
    out = {"cls": layout_shift(seen["shifts"])}
    out |= {m: float(seen[m]) for m in ("lcp", "content", "filled") if seen.get(m) is not None}
    return out


def _measure_phone(
    browser: Any, stack: Any, findings: list[Finding]
) -> tuple[dict[str, list[dict[str, float]]], dict[str, list[float]]]:
    """Every :data:`VITALS` page's cold loads, then the interactions."""
    loads: dict[str, list[dict[str, float]]] = {}
    times: dict[str, list[float]] = {}
    contexts: dict[str, Any] = {}
    for role in ("trader", "admin"):
        context = browser.new_context(
            base_url=stack.base_url,
            viewport=PHONE,
            is_mobile=True,
            has_touch=True,
            service_workers="block",
        )
        # The stream never ends, so "networkidle" would never come.
        context.route(EVENTS_URL, lambda route: route.fulfill(status=204))
        page = context.new_page()
        _sign_in(page, getattr(stack, role))
        for name, spec in VITALS.items():
            if spec.person == role and spec.prepare is None:
                loads[name] = _cold_loads(context, name, spec, findings)
        if role == "trader":
            times = _interactions(context, findings)
        contexts[role] = context
    for name, spec in VITALS.items():
        if spec.prepare is not None:
            spec.prepare(stack)
            loads[name] = _cold_loads(contexts[spec.person], name, spec, findings)
    for context in contexts.values():
        context.close()
    return loads, times


def _cold_loads(
    context: Any, name: str, spec: VitalsPage, findings: list[Finding]
) -> list[dict[str, float]]:
    """:data:`LOADS` cold loads of one page. A load that fails is a finding."""
    loads: list[dict[str, float]] = []
    for i in range(LOADS):
        try:
            loads.append(_cold_load(context, spec))
        except Exception as exc:
            findings.append(Finding(name, f"load {i + 1} failed: {_first_line(exc)}"))
    return loads


def _interactions(context: Any, findings: list[Finding]) -> dict[str, list[float]]:
    """Time to the next paint of the three things people do most
    (REQ-UX-PERF-2), :data:`LOADS` times each."""
    _second_portfolio(context)
    page = context.new_page()
    page.add_init_script(OBSERVER)
    throttle(page, None)

    def open_sheet() -> None:
        page.locator("app-bottom-nav button[data-open-nav]").tap()
        page.locator("#more-sheet").wait_for()

    def close_sheet() -> None:
        page.keyboard.press("Escape")
        page.locator("#more-sheet").wait_for(state="hidden")

    def switch_portfolio() -> None:
        # The system picker opens outside the page, so the keyboard picks.
        picker = page.locator("#portfolio-picker")
        picker.focus()
        before = picker.input_value()
        page.keyboard.press("ArrowDown")
        if picker.input_value() == before:
            page.keyboard.press("ArrowUp")

    def type_filter() -> None:
        page.get_by_role("searchbox").first.press_sequentially("bah", delay=60)

    def clear_filter() -> None:
        page.get_by_role("searchbox").first.fill("")

    steps: dict[str, tuple[str, Callable[[], None], Callable[[], None]]] = {
        "Open a sheet": ("/", open_sheet, close_sheet),
        "Switch portfolio": ("/", switch_portfolio, lambda: None),
        "Type in a filter": ("/strategies", type_filter, clear_filter),
    }
    out: dict[str, list[float]] = {}
    for name, (path, act, undo) in steps.items():
        out[name] = []
        try:
            page.goto(path)
            page.wait_for_load_state("networkidle")
            for _ in range(LOADS):
                page.evaluate("window.__vitals.events.length = 0")
                act()
                # Event timing entries arrive a moment after the paint.
                page.wait_for_timeout(400)
                out[name].append(slowest_interaction(vitals(page)["events"]))
                undo()
                page.wait_for_load_state("networkidle")
        except Exception as exc:
            findings.append(Finding(name, f"could not be measured: {_first_line(exc)}"))
    page.close()
    return out


def _second_portfolio(context: Any) -> None:
    """The picker needs two portfolios to switch between."""
    csrf = next((c["value"] for c in context.cookies() if c["name"] == "stonks_csrf"), "")
    answer = context.request.post(
        "/api/portfolios",
        data={"name": "Second paper book", "initial_cash": 5000},
        headers={"X-CSRF-Token": csrf, "Idempotency-Key": uuid.uuid4().hex},
    )
    if not answer.ok:
        raise RuntimeError(f"no second portfolio: {answer.status} {answer.text()[:200]}")


def _first_line(exc: Exception) -> str:
    return (str(exc).splitlines() or [type(exc).__name__])[0]


def _sign_in(page: Any, person: Any) -> None:
    """Password, then a fresh code, as a person does (tests/e2e/conftest.py)."""
    page.goto("/login")
    page.get_by_label("Email").fill(person.email)
    page.get_by_label("Password").fill(person.password)
    page.get_by_role("button", name="Sign in").click()
    page.get_by_role("textbox", name="Code").fill(person.code())
    page.get_by_role("button", name="Continue").click()
    page.get_by_role("heading", level=1, name="Today").wait_for()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=Path("perf-report"))
    parser.add_argument("--runs", type=int, default=3)
    args = parser.parse_args(argv)
    return run(args.out, max(1, args.runs))


if __name__ == "__main__":
    raise SystemExit(main())
