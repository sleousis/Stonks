"""Lighthouse and the 320 px reflow check over the seeded e2e stack
(REQ-UX-PERF-1). It only warns: the CI step that runs it never fails the
build, and this script always exits 0 unless it could not run at all.

    uv run python -m tests.e2e.perf_check [--out perf-report] [--runs 3]

Steps:

1. Build and start the e2e stack (:mod:`tests.e2e.stack`) and sign the
   seeded trader in, in a Chromium that Playwright starts with a remote
   debugging port, so Lighthouse measures the signed-in pages.
2. Reflow: each page at 320 x 640 CSS px. A page wider than its viewport
   scrolls sideways (WCAG 1.4.10) and gets a warning.
3. Lighthouse (``npx lighthouse``, performance only, phone form factor,
   Fast 4G with a 4x slower CPU) on Today, Portfolio and Strategies,
   ``--runs`` times each. The median of each metric is checked against
   :data:`BUDGETS`.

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
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

#: The pages the requirement names, by the words people see.
PAGES: dict[str, str] = {"Today": "/", "Portfolio": "/portfolios", "Strategies": "/strategies"}

#: Lighthouse audit id -> (label, budget, unit). Over budget is a warning.
BUDGETS: dict[str, tuple[str, float, str]] = {
    "largest-contentful-paint": ("LCP", 2500.0, "ms"),
    "cumulative-layout-shift": ("CLS", 0.1, ""),
    "total-blocking-time": ("TBT", 200.0, "ms"),
}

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


# ---- the run (needs the e2e stack, Chromium and Node) ----------------------------


def _lighthouse(url: str, port: int, out: Path) -> dict[str, float]:
    npx = shutil.which("npx")
    if npx is None:
        raise RuntimeError("npx is not on PATH; Lighthouse needs Node")
    cmd = [
        npx,
        "--yes",
        LIGHTHOUSE,
        url,
        f"--port={port}",
        "--only-categories=performance",
        "--form-factor=mobile",
        "--disable-storage-reset",
        "--output=json",
        f"--output-path={out}",
        "--quiet",
        *THROTTLING,
    ]
    subprocess.run(cmd, check=True, timeout=300)
    return metrics_of(json.loads(out.read_text(encoding="utf-8")))


def run(out_dir: Path, runs: int) -> int:
    from playwright.sync_api import sync_playwright

    from tests.e2e.stack import build_stack, free_port, start_server, stop_server

    out_dir.mkdir(parents=True, exist_ok=True)
    findings: list[Finding] = []
    medians: dict[str, dict[str, float]] = {}
    widths: dict[str, int] = {}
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
                _sign_in(page, stack)
                for name, path in PAGES.items():
                    page.goto(path)
                    page.wait_for_load_state("networkidle")
                    width = int(page.evaluate("document.documentElement.scrollWidth"))
                    widths[name] = width
                    if f := reflow_finding(name, width, REFLOW_WIDTH):
                        findings.append(f)
                    reports: list[dict[str, float]] = []
                    for i in range(runs):
                        target = out_dir / f"{name.lower()}-{i + 1}.json"
                        try:
                            reports.append(_lighthouse(stack.base_url + path, port, target))
                        except (subprocess.SubprocessError, OSError, ValueError) as exc:
                            findings.append(Finding(name, f"Lighthouse run {i + 1} failed: {exc}"))
                    medians[name] = median_metrics(reports)
                    findings.extend(budget_findings(name, medians[name]))
                context.close()
        finally:
            stop_server(stack)
    table = summary_table(medians, widths)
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


def _sign_in(page, stack) -> None:
    """Password, then a fresh code, as a person does (tests/e2e/conftest.py)."""
    person = stack.trader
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
