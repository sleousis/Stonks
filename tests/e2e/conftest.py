"""Fixtures for the browser journeys: one seeded stack per session, a fresh
browser context per person, and the checks every page must pass.

- ``stack``: :mod:`tests.e2e.stack` built in a temp folder, ``stonks serve``
  running on a free port with the built console.
- ``viewport``: every journey runs twice, ``desktop`` (1280x800) and
  ``phone`` (375x812).
- ``browse``: opens a context for a person (signed in, or not), traced and
  watched by a :class:`Guard`. When the test fails the trace goes to
  ``test-results/<test>/``.
- :class:`Guard` fails the test on a console error or a failed request that
  the test did not expect.

The suite runs in parallel with pytest-xdist (``-n 2 --dist loadfile``).
Session fixtures run once per worker, so each worker builds its own stack
(own temp folder, stores, people and port). Files a worker writes to
``test-results/`` carry its name (:data:`WORKER_SUFFIX`).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from axe_playwright_python.sync_playwright import Axe
from playwright.sync_api import (
    Browser,
    BrowserContext,
    ConsoleMessage,
    Locator,
    Page,
    Response,
    expect,
)

from tests.e2e.a11y import AXE_OPTIONS
from tests.e2e.stack import DEFAULT_DIST, Person, Stack, build_stack, start_server, stop_server

VIEWPORTS = {
    "desktop": {"width": 1280, "height": 800},
    "phone": {"width": 375, "height": 812},
}
RESULTS_DIR = Path(os.environ.get("STONKS_E2E_RESULTS", "test-results"))
#: ``-gw0``, ``-gw1``, ... under pytest-xdist, empty in a serial run, so two
#: workers never write the same report or log.
WORKER_SUFFIX = (
    f"-{os.environ['PYTEST_XDIST_WORKER']}" if os.environ.get("PYTEST_XDIST_WORKER") else ""
)
AXE_REPORT = RESULTS_DIR / f"axe-report{WORKER_SUFFIX}.json"

expect.set_options(timeout=15_000)


@dataclass(frozen=True)
class Refusal:
    status: int
    path: str  # regex on the URL path
    why: str

    def matches(self, status: int, url: str) -> bool:
        return status == self.status and re.search(self.path, url) is not None


#: Failed requests every signed-out visit makes on purpose. Anything else
#: the console gets refused is an app issue: list it in docs/testing.md and
#: here until it is fixed.
KNOWN_NOISE: tuple[Refusal, ...] = (
    Refusal(401, r"/api/auth/me$", "signed out: the console asks who is signed in"),
)


#: axe violations the console has today, by (page path, rule). Each is an app
#: fix listed in docs/testing.md; a test keeps it visible until fixed. Empty
#: today: add an entry only for a violation that cannot be fixed yet.
KNOWN_AXE: dict[tuple[str, str], str] = {}


def new_axe_violations(page: Page, violations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    path = "/" + page.url.split("://", 1)[-1].split("/", 1)[-1].split("?", 1)[0]
    return [v for v in violations if (path, v["id"]) not in KNOWN_AXE]


@dataclass
class Guard:
    """Collects console errors and failed requests for one browser context."""

    allowed: list[Refusal] = field(default_factory=lambda: list(KNOWN_NOISE))
    problems: list[str] = field(default_factory=list)
    seen_refusals: list[str] = field(default_factory=list)

    def expect_refusal(self, status: int, path: str, why: str = "expected") -> None:
        self.allowed.append(Refusal(status, path, why))

    def on_console(self, msg: ConsoleMessage) -> None:
        if msg.type != "error":
            return
        # The browser logs every 4xx/5xx as "Failed to load resource"; the
        # response hook judges those against the allowed refusals.
        if msg.text.startswith("Failed to load resource"):
            return
        self.problems.append(f"console error: {msg.text}")

    def on_response(self, resp: Response) -> None:
        if resp.status < 400:
            return
        url = resp.url.split("?", 1)[0]
        for refusal in self.allowed:
            if refusal.matches(resp.status, url):
                self.seen_refusals.append(f"{resp.status} {url}")
                return
        self.problems.append(f"failed request: {resp.status} {resp.request.method} {resp.url}")

    def on_page_error(self, error: Exception) -> None:
        self.problems.append(f"page error: {error}")

    def attach(self, context: BrowserContext) -> None:
        context.on("console", self.on_console)
        context.on("response", self.on_response)
        context.on("weberror", lambda e: self.on_page_error(e.error))

    def assert_clean(self) -> None:
        assert not self.problems, "\n".join(self.problems)


# ---- results folder ---------------------------------------------------------


def pytest_configure(config: pytest.Config) -> None:
    """Clear the results folder once per run, in the main process. Under
    xdist that is the controller, before any worker starts, so no worker
    can delete what another already wrote."""
    if hasattr(config, "workerinput") or "e2e" not in (config.option.markexpr or ""):
        return
    shutil.rmtree(config.getoption("--output", RESULTS_DIR), ignore_errors=True)


E2E_DIR = Path(__file__).resolve().parent


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Put every journey in the xdist group ``<file>::<viewport>``. With
    ``--dist loadgroup`` a file's desktop journeys run in order on one
    worker and its phone journeys on another, so the longest file no longer
    holds one worker for all its journeys. The two viewports never share
    state: each has its own shadow strategy, ticker and tick dates."""
    for item in items:
        path = Path(str(item.path)).resolve()
        if path.parent != E2E_DIR:
            continue
        params = getattr(item, "callspec", None)
        viewport = params.params.get("viewport") if params is not None else None
        group = f"{path.name}::{viewport}" if viewport else path.name
        item.add_marker(pytest.mark.xdist_group(group))


@pytest.fixture(scope="session", autouse=True)
def delete_output_dir() -> None:
    """Overrides pytest-playwright's fixture, which deletes the results
    folder at each worker's first test: :func:`pytest_configure` does it once."""


# ---- stack ------------------------------------------------------------------


def serve_stack(
    tmp_path_factory: pytest.TempPathFactory,
    name: str = "",
    prepare: Callable[[Stack], None] | None = None,
    **build: Any,
) -> Iterator[Stack]:
    """Build a seeded stack, run its server, and on the way out stop it and
    copy its log to ``test-results/server[-name][-worker].log``. A module
    that needs a fresh stack, whatever ran before it on this worker,
    overrides ``stack`` with a module-scoped fixture that yields from this.
    ``prepare`` seeds more before the server takes the lake.
    ``build`` goes to :func:`build_stack` (``market_end``, ``lockbox_months``)."""
    dist = Path(os.environ.get("STONKS_E2E_DIST", DEFAULT_DIST))
    if not (dist / "index.html").is_file():
        pytest.fail(f"no built console at {dist}: run `npm ci && npm run build` in web/")
    built = build_stack(tmp_path_factory.mktemp(name or "stack"), dist=dist, **build)
    if prepare is not None:
        prepare(built)
    start_server(built)
    try:
        yield built
    finally:
        stop_server(built)
        if built.log_path is not None:
            RESULTS_DIR.mkdir(parents=True, exist_ok=True)
            log = RESULTS_DIR / f"server{'-' + name if name else ''}{WORKER_SUFFIX}.log"
            log.write_bytes(built.log_path.read_bytes())


@pytest.fixture(scope="session")
def stack(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Stack]:
    yield from serve_stack(tmp_path_factory)


@pytest.fixture(params=list(VIEWPORTS))
def viewport(request: pytest.FixtureRequest) -> str:
    return request.param


# ---- failure artifacts --------------------------------------------------------


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item: pytest.Item, call: pytest.CallInfo) -> Iterator[None]:
    outcome = yield
    report = outcome.get_result()
    setattr(item, f"rep_{report.when}", report)


def _slug(nodeid: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "-", nodeid.split("::", 1)[-1]).strip("-")[:120]


# ---- browsing ---------------------------------------------------------------


@dataclass
class Visit:
    """A signed-in (or signed-out) person in their own browser context."""

    stack: Stack
    context: BrowserContext
    page: Page
    guard: Guard
    viewport: str
    person: Person | None = None

    @property
    def phone(self) -> bool:
        return self.viewport == "phone"

    def go(self, path: str) -> Page:
        self.page.goto(self.stack.base_url + path)
        return self.page

    def sign_in(self, person: Person) -> None:
        """Password, then a fresh TOTP code, landing on home."""
        page = self.go("/login")
        page.get_by_label("Email").fill(person.email)
        page.get_by_label("Password").fill(person.password)
        page.get_by_role("button", name="Sign in").click()
        page.get_by_role("textbox", name="Code").fill(person.code())
        page.get_by_role("button", name="Continue").click()
        expect(page.get_by_role("heading", level=1)).to_have_text("Today")
        self.person = person

    def api(self, method: str, path: str, **kwargs: Any) -> Response:
        """A call with this context's cookies, like the console makes."""
        req = self.context.request
        headers = dict(kwargs.pop("headers", {}))
        if method.upper() != "GET":
            csrf = next(
                (c["value"] for c in self.context.cookies() if c["name"] == "stonks_csrf"), None
            )
            if csrf:
                headers["X-CSRF-Token"] = csrf
        if method.upper() == "POST":
            # The console sends a key with every POST (REQ-API-WRITE-2).
            headers.setdefault("Idempotency-Key", uuid.uuid4().hex)
        if method.upper() in ("GET", "POST"):
            # The driver may reuse a kept-alive connection the server is just
            # closing (ECONNRESET). A browser sends such a call again, and it
            # is safe here: a GET changes nothing, a POST carries its key.
            kwargs.setdefault("max_retries", 2)
        return req.fetch(self.stack.base_url + path, method=method, headers=headers, **kwargs)

    def open_nav(self) -> Locator:
        """Open the list of every page and return it: on desktop the
        workspace switcher in the chrome bar (every workspace with its pages),
        on phones the More sheet behind the bottom nav. Journeys click links
        inside it, so a page's tab in the chrome bar never doubles a match."""
        if self.phone:
            self.page.locator("app-bottom-nav button[data-open-nav]").click()
            sheet = self.page.locator("#more-sheet")
            expect(sheet).to_be_visible()
            # Every group shows open (docs/design/ux-ease.md, Navigation); this
            # opens any folded group left, so older sheets still work.
            closed = sheet.locator("details:not([open]) > summary")
            for _ in range(closed.count()):
                closed.first.click()
            expect(closed).to_have_count(0)
            return sheet
        self.page.locator("app-workspace-menu button[data-open-nav]").click()
        return self.page.locator("#workspace-menu")

    def open_filters(self) -> None:
        """Open a page's folded filters (F59, F78): on narrow screens the
        filters sit behind one button named "Filters ...". A no-op where the
        filters show in full."""
        toggle = self.page.get_by_role("button", name=re.compile(r"^Filters"))
        if not toggle.count() or not toggle.first.is_visible():
            return
        if toggle.first.get_attribute("aria-expanded") != "true":
            toggle.first.click()

    def check_touch_targets(self, name: str) -> None:
        """On a phone, every button and field of the page is at least 44 px high
        (REQ-DATA-SURF-6). Links inside a sentence are exempt, as in WCAG 2.5.8."""
        if not self.phone:
            return
        small = self.page.evaluate(
            """() => [...document.querySelectorAll(
                'main button, main select, main input:not([type=checkbox]):not([type=radio]),'
                + ' main a.btn, main summary')]
              .filter(e => e.checkVisibility({ visibilityProperty: true, opacityProperty: true }))
              .map(e => [e, e.getBoundingClientRect()])
              .filter(([e, b]) => b.width > 1 && b.height > 1 && b.height < 43.5)
              .map(([e, b]) => `${e.tagName} "${(e.textContent || e.id).trim().slice(0, 40)}"`
                + ` ${e.className} ${Math.round(b.height)}px`)"""
        )
        assert not small, f"{name}: controls under 44 px: {small}"

    def check_page(self, name: str, *, live: bool = False) -> None:
        """What every page must pass: no sideways scroll on phones and no
        axe-core violation (findings also go to the report). ``live`` is for a
        page holding an event stream open (a chat), which never goes network idle."""
        page = self.page
        page.wait_for_load_state("load" if live else "networkidle")
        if self.phone:
            widths = page.evaluate(
                "() => [document.documentElement.scrollWidth, document.documentElement.clientWidth]"
            )
            assert widths[0] <= widths[1], f"{name}: page scrolls sideways on phone {widths}"
        settle(page)
        violations = new_axe_violations(page, record_axe(page, name, self.viewport))
        assert not violations, f"{name}: axe violations {[v['id'] for v in violations]}"


def filter_long_table(page: Page, text: str) -> None:
    """Type ``text`` in the table's filter when the table is long enough to have one.

    A table shows its filter only past 20 rows, and other tests add rows too,
    so a journey cannot know which it gets.
    """
    expect(page.locator("main tbody tr").first).to_be_visible()
    box = page.get_by_role("searchbox")
    if box.count():
        box.first.fill(text)


def open_fold(page: Page, name: str) -> None:
    """Open a fold of Going live (``settings``, ``record`` or ``limits``).
    The settings start open at a Real money stage, so only a closed one is tapped. They open by themselves once the stage is
    read, and a tap in that moment closes them again, so it may tap twice."""
    fold = page.locator(f"#{name}-fold")
    expect(fold).to_be_visible()
    for _ in range(2):
        if fold.get_attribute("open") is None:
            fold.locator("> summary").click()
            page.wait_for_timeout(1_000)
    expect(fold).to_have_attribute("open", "")


def settle(page: Page) -> None:
    """Wait for finite motion to end. Axe reads colours as painted: a toast
    or panel still fading in has opacity below 1 and fails contrast it passes
    at rest. Endless animations such as the loader are fine, and so are
    scroll-driven ones such as a table's edge fade, which follow the scroll
    and never end."""
    page.wait_for_function(
        """() => document.getAnimations().every(
            a => a.playState !== 'running'
              || a.effect?.getComputedTiming().iterations === Infinity
              || !(a.timeline instanceof DocumentTimeline))""",
        timeout=5_000,
    )


_AXE = Axe()


def run_axe(page: Page) -> list[dict[str, Any]]:
    """The WCAG 2.2 AA rules, target size included, by name (REQ-UX-A11Y-2)."""
    violations = _AXE.run(page, options=AXE_OPTIONS).response.get("violations", [])
    found = []
    for v in violations:
        nodes = v.get("nodes", [])
        if v["id"] == "target-size":
            # The second look's reason is the one to report.
            looks = [(n, _small_in_view(page, n.get("target"))) for n in nodes]
            nodes = [{**n, "failureSummary": why} for n, why in looks if why]
        elif v["id"] == "color-contrast":
            nodes = _faint_at_rest(page, nodes)
        if not nodes:
            continue
        found.append(
            {
                "id": v["id"],
                "impact": v.get("impact"),
                "help": v["help"],
                "nodes": [n.get("target") for n in nodes][:5],
                "why": [n.get("failureSummary") for n in nodes][:5],
            }
        )
    return found


def _faint_at_rest(page: Page, nodes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The nodes that still fail contrast once motion has settled. A value
    that arrives after the first wait flashes from a low opacity, and axe may
    read that frame."""
    settle(page)
    again = _AXE.run(
        page, options={"runOnly": {"type": "rule", "values": ["color-contrast"]}}
    ).response["violations"]
    faint = {json.dumps(n.get("target")): n for v in again for n in v["nodes"]}
    # The second look's reason is the one to report.
    return [faint[key] for n in nodes if (key := json.dumps(n.get("target"))) in faint]


def _small_in_view(page: Page, target: list[Any]) -> str | None:
    """axe measures the part of a control it can see, so a full-size button
    half under the sticky bar reads as a small one, and so does the bar's own
    button. Ask axe again from the top of the page, with that control scrolled
    to the middle when it can be: still small means small, and the answer says why, with
    the scroll position. The page is put back where it was."""
    if len(target) != 1 or not isinstance(target[0], str):
        return f"not measured again: {target}"
    # "instant": the console scrolls smoothly otherwise, and axe would run mid-scroll.
    was = page.evaluate(
        """(selector) => {
          const was = [scrollX, scrollY];
          scrollTo({ left: 0, top: 0, behavior: 'instant' });
          document.querySelector(selector)
            ?.scrollIntoView({ block: 'center', inline: 'center', behavior: 'instant' });
          return was;
        }""",
        target[0],
    )
    again = _AXE.run(
        page,
        context=target[0],
        options={"runOnly": {"type": "rule", "values": ["target-size"]}},
    )
    at = page.evaluate("() => [scrollX, scrollY]")
    page.evaluate("([x, y]) => scrollTo({ left: x, top: y, behavior: 'instant' })", was)
    reasons = [n.get("failureSummary") for v in again.response["violations"] for n in v["nodes"]]
    return f"scrolled from {was} to {at}: {' '.join(map(str, reasons))}" if reasons else None


def record_axe(page: Page, name: str, viewport: str) -> list[dict[str, Any]]:
    violations = run_axe(page)
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    report: dict[str, Any] = {}
    if AXE_REPORT.exists():
        try:
            report = json.loads(AXE_REPORT.read_text(encoding="utf-8"))
        except ValueError:
            report = {}
    report[f"{name} [{viewport}]"] = violations
    AXE_REPORT.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    return violations


#: The console event stream (REQ-UX-SHELL-15), answered 204 unless a journey lifts it.
CONSOLE_EVENTS = "**/api/console/events"


@pytest.fixture
def browse(
    request: pytest.FixtureRequest, browser: Browser, stack: Stack, viewport: str
) -> Iterator[Callable[..., Visit]]:
    """``browse(person=None)``: a new context, signed in when ``person`` is given."""
    opened: list[Visit] = []

    def open_visit(person: Person | None = None) -> Visit:
        context = browser.new_context(
            viewport=VIEWPORTS[viewport],
            is_mobile=viewport == "phone",
            has_touch=viewport == "phone",
            base_url=stack.base_url,
            service_workers="block",
        )
        context.tracing.start(screenshots=True, snapshots=True, sources=False)
        # The console event stream stays open, so "networkidle" never comes.
        # Journeys run on the 30 s poll; a journey that tests the stream
        # lifts this with ``context.unroute(CONSOLE_EVENTS)``.
        context.route(CONSOLE_EVENTS, lambda route: route.fulfill(status=204))
        guard = Guard()
        guard.attach(context)
        visit = Visit(stack, context, context.new_page(), guard, viewport)
        opened.append(visit)
        if person is not None:
            visit.sign_in(person)
        return visit

    yield open_visit

    reports = [getattr(request.node, f"rep_{when}", None) for when in ("setup", "call")]
    failed = any(r is not None and (r.failed or hasattr(r, "wasxfail")) for r in reports)
    # A problem the guard saw fails the test below: it needs its trace too.
    refused = any(visit.guard.problems for visit in opened)
    out = RESULTS_DIR / _slug(request.node.nodeid)
    for i, visit in enumerate(opened):
        if failed or refused:
            out.mkdir(parents=True, exist_ok=True)
            visit.context.tracing.stop(path=str(out / f"trace-{i}.zip"))
        else:
            visit.context.tracing.stop()
        visit.context.close()
    if not failed:
        for visit in opened:
            visit.guard.assert_clean()
