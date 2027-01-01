"""The phone sweep (REQ-QUAL-LIFT-6): every page, with touch, at 320, 360 and
430 px wide has no sideways page scroll, controls of at least 44 x 44 px,
fields of 16 px, no text under 12 px and no action that only shows on hover.

- every page the admin, a trader and a signed-out visitor can open;
- the money pages with something on them: a waiting ticket and its reject
  sheet, the manual ticket with its errors and its review, Stop trading, a
  halt, Resume trading and the P&L pages (REQ-EXEC-TKT-14, REQ-EXEC-X-8,
  REQ-PORT-UX-5);
- screen results, universe members and the calendar tables, with the ticker
  and the sort metric in sight (REQ-UNIV-XC-7);
- options results and the intraday engine with engines reporting
  (REQ-ADV-XC-3).

The stack is this file's own, with calendar rows in it.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from playwright.sync_api import Locator, Page, expect

from stonks.calendars.store import CalendarStore
from stonks.ingest.calendar_schemas import (
    DividendEventRow,
    EarningsEventRow,
    EconomicEventRow,
    ReportTiming,
)
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState
from tests.e2e.conftest import Visit, serve_stack
from tests.e2e.phone_rules import (
    PHONES,
    hover_only,
    phone_problems,
    sideways_scroll,
    small_fields,
    small_targets,
    small_text,
)
from tests.e2e.stack import Stack
from tests.e2e.test_accessibility import (
    ADMIN_PAGES,
    _expect_live_settings_refusals,
    _settle,
    _trader_pages,
)
from tests.e2e.test_journeys_account import allow_step_up, answer_step_up_if_asked
from tests.e2e.test_journeys_money_keys import _follow
from tests.e2e.test_journeys_stream import _clear_engines, _report
from tests.e2e.test_journeys_ux_shell import _portfolio, _tickets, _trader
from tests.e2e.ticker_field import add_tickers, ticker_field

pytestmark = pytest.mark.e2e

SIGNED_OUT_PAGES = ("/login", "/landing", "/signup", "/password", "/legal")


def _seed_calendars(stack: Stack) -> None:
    """Two reports, a dividend and a release in the days the page opens on."""
    today = datetime.now(UTC).date()
    reports: list[tuple[str, int, ReportTiming]] = [("AAA.US", 1, "before"), ("BBB.US", 2, "after")]
    with DuckDBLake(stack.data_dir / "lake.duckdb") as lake:
        store = CalendarStore(lake)
        store.upsert_earnings(
            [
                EarningsEventRow(
                    ticker=ticker,
                    period_end=today - timedelta(days=30),
                    report_date=today + timedelta(days=days),
                    before_after_market=when,
                    currency="USD",
                    eps_estimate=1.234,
                )
                for ticker, days, when in reports
            ],
            source="e2e",
        )
        store.upsert_dividends(
            [
                DividendEventRow(
                    ticker="AAA.US",
                    ex_date=today + timedelta(days=2),
                    amount=0.42,
                    currency="USD",
                    pay_date=today + timedelta(days=20),
                )
            ],
            source="e2e",
        )
        store.upsert_economic(
            [
                EconomicEventRow(
                    country="US",
                    event_time=datetime.now(UTC) + timedelta(days=1),
                    event_type="Core Personal Consumption Expenditures Price Index",
                    comparison="yoy",
                    previous=2.7,
                    estimate=2.6,
                )
            ],
            source="e2e",
        )


@pytest.fixture(scope="module")
def stack(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Stack]:
    yield from serve_stack(tmp_path_factory, "phone", prepare=_seed_calendars)


@pytest.fixture
def viewport() -> str:
    """A phone context (touch on). Each check sets its own width."""
    return "phone"


@pytest.fixture
def lift_halts_after(stack):
    """A failed journey must not leave trading halted for the rest."""
    yield
    with SqliteState(stack.data_dir / "state.sqlite") as state:
        state.execute(
            "UPDATE risk_halts SET cleared_at = ?, cleared_by = 'test:e2e',"
            " clear_reason = 'e2e cleanup' WHERE cleared_at IS NULL",
            [datetime.now(UTC).isoformat()],
        )


def _check(page: Page, what: str) -> None:
    problems = phone_problems(page)
    assert not problems, f"{what}:\n  " + "\n  ".join(problems)


def _in_sight(page: Page, item: Locator, what: str) -> None:
    """``item`` is on the screen, not cut by the bars at the top and bottom."""
    expect(item).to_be_visible()
    reached = item.evaluate(
        """(e) => {
          const b = e.getBoundingClientRect();
          const hit = document.elementFromPoint(b.left + b.width / 2, b.top + b.height / 2);
          return b.left >= 0 && b.right <= innerWidth + 1 && !!hit && (e.contains(hit) || hit.contains(e));
        }"""
    )
    assert reached, f"{what} is out of sight"


# ---- the checks themselves ----------------------------------------------------


def test_the_phone_checks_find_planted_faults(page):
    page.set_viewport_size({"width": 360, "height": 800})
    page.set_content(
        """<style>
          body { margin: 0 } button, label { min-width: 44px; min-height: 44px }
          .tiny { min-height: 0; height: 30px }
          .narrow { min-width: 0; width: 20px; padding: 0 }
          .pill { position: relative; min-height: 0; height: 24px; margin: 40px }
          .pill::before { content: ''; position: absolute; inset: -12px 0 }
          .row .act { opacity: 0 } .row:hover .act { opacity: 1 }
        </style>
        <button>Fine</button> <button class="tiny">Tiny</button>
        <button class="narrow">i</button> <button class="pill">Grown pill</button>
        <p>Read <a href="#x">the guide</a> first.</p>
        <div class="row">Row <button class="act">Delete row</button></div>"""
    )
    small = small_targets(page)
    assert len(small) == 2, small
    assert "Tiny" in small[0] and '"i"' in small[1]
    assert sideways_scroll(page) == []
    assert [h for h in hover_only(page) if "Delete row" in h]
    page.evaluate("() => { document.body.style.width = '500px' }")
    assert sideways_scroll(page)
    page.set_content('<dialog style="width:200px"><p style="width:400px">Wide</p></dialog>')
    page.evaluate("() => document.querySelector('dialog').showModal()")
    assert [p for p in sideways_scroll(page) if p.startswith("dialog")]


def test_small_fields_and_small_text_are_found(page: Page):
    page.set_content(
        """<style>* { font-size: 16px } .s { font-size: 11.5px } .f { font-size: 13.5px }</style>
        <label>Name <input id="a"></label> <label>Price <input class="f"></label>
        <select class="f" aria-label="Side"><option>Buy</option></select>
        <input type="checkbox" class="s"> <input type="hidden" class="s">
        <p>Fine</p><p class="s" aria-hidden="true">Too small</p>
        <span class="visually-hidden s">Only for a screen reader</span>"""
    )
    assert small_fields(page) == [
        'field text under 16 px: input "Price" 13.5 px',
        'field text under 16 px: select "Side" 13.5 px',
    ]
    assert small_text(page) == ['text under 12 px: p.s "Too small" 11.5 px']


@pytest.mark.parametrize("shift", [0, 0.25, 0.5, 0.75])
def test_a_target_two_pixels_short_is_found_wherever_it_sits(page: Page, shift: float):
    """As in test_accessibility_gates.py: a layer's edges are rounded to pixels."""
    page.set_viewport_size({"width": 400, "height": 400})
    page.set_content(
        f'<!doctype html><body style="margin:0"><div style="height:{400 + shift}px"></div>'
        '<div style="will-change:transform">'
        '<a href="#a" style="font:12px/18px monospace;padding:14px 0">BTC-USD.CC</a></div>'
        '<div style="height:400px"></div>'
    )
    assert len(small_targets(page)) == 1


@pytest.mark.parametrize(("height", "found"), [(48, 0), (22, 1)])
def test_a_link_over_its_whole_row_counts_the_whole_row(page: Page, height: int, found: int):
    """As in test_accessibility_gates.py: the press area need not be centred."""
    page.set_viewport_size({"width": 400, "height": 400})
    page.set_content(
        "<!doctype html><style>.over::after{content:'';position:absolute;inset:0}</style>"
        f'<div style="height:400px"></div><div style="position:relative;height:{height}px">'
        '<a href="#a" class="over" style="font:12px/18px monospace">Scheduler stopped</a></div>'
        '<div style="height:400px"></div>'
    )
    assert len(small_targets(page)) == found


# ---- every page ---------------------------------------------------------------


def _sweep(v: Visit, pages: tuple[str, ...], who: str) -> list[str]:
    found: list[str] = []
    for path in pages:
        page = v.go(path)
        expect(page.get_by_role("heading", level=1)).to_be_visible()
        _settle(page, path)
        found += [f"{who} {path} {problem}" for problem in phone_problems(page)]
    return found


def test_every_signed_out_page_keeps_the_phone_rules(browse):
    found = _sweep(browse(), SIGNED_OUT_PAGES, "signed out")
    assert not found, "\n".join(found)


def test_every_admin_page_keeps_the_phone_rules(browse, stack):
    v = browse(stack.admin)
    _expect_live_settings_refusals(v)
    found = _sweep(v, (*ADMIN_PAGES, "/help", "/whats-new"), "admin")
    assert not found, "\n".join(found)


def test_every_trader_page_keeps_the_phone_rules(browse, stack):
    v = browse(stack.trader)
    _expect_live_settings_refusals(v)
    found = _sweep(v, _trader_pages(stack), "trader")
    assert not found, "\n".join(found)


def _leaves_the_screen(page: Page) -> list[str]:
    """Words past the edge of the screen, also where a box cuts them off."""
    return page.evaluate(
        """() => {
          const words = document.createTreeWalker(document.querySelector('main') ?? document.body, 4);
          const out = [];
          while (words.nextNode()) {
            const e = words.currentNode.parentElement, text = words.currentNode.textContent.trim();
            if (!text || e.closest('.visually-hidden, .table-scroll, script, style')) continue;
            if (!e.checkVisibility({ visibilityProperty: true, opacityProperty: true })) continue;
            const range = document.createRange();
            range.selectNodeContents(words.currentNode);
            const right = Math.max(...[...range.getClientRects()].map((r) => r.right));
            if (right > innerWidth + 1) out.push(`"${text.slice(0, 30)}" ends at ${Math.round(right)} px`);
          }
          return out;
        }"""
    )


def test_greek_words_stay_on_a_narrow_phone(browse, stack):
    """WCAG 1.4.10 at 320 px: Greek runs longer, so headings and their links take two lines."""
    person = _trader(stack, "phone-greek")
    _portfolio(stack, person, "Greek phone")
    v = browse(person)
    assert v.api("PUT", "/api/auth/me/language", data={"language": "el"}).ok
    v.page.evaluate("() => localStorage.setItem('stonks.language', 'el')")
    found: list[str] = []
    page = v.go("/")
    _settle(page, "/")
    page.set_viewport_size({"width": 320, "height": 568})
    expect(page.locator("#home-portfolio")).to_be_visible()
    found += [f"Today: {p}" for p in sideways_scroll(page) + _leaves_the_screen(page)]
    gaps = page.locator("nav.bottom-nav").evaluate(
        """(nav) => {
          const ends = [...nav.querySelectorAll('.tab')].map((tab) => {
            const range = document.createRange();
            range.selectNode([...tab.childNodes].find((n) => n.nodeType === 3 && n.data.trim()));
            return range.getBoundingClientRect();
          });
          return ends.slice(1).map((r, i) => r.left - ends[i].right);
        }"""
    )
    assert len(gaps) == 4
    found += [f"the names in the bottom bar are {g:.1f} px apart" for g in gaps if g < 4]

    page.context.clear_cookies()
    page = v.go("/signup")
    expect(page.locator(".door-stamp")).to_have_text("Λογαριασμός")
    found += [f"sign-up: {p}" for p in sideways_scroll(page) + _leaves_the_screen(page)]
    assert not found, "\n".join(found)


# ---- money pages --------------------------------------------------------------


def test_a_ticket_is_approved_and_rejected_on_a_phone(browse, stack):
    """REQ-EXEC-TKT-14: one card per ticket, and the reject reason in a bottom sheet."""
    person = _trader(stack, "phone-tickets")
    pid = _portfolio(stack, person, "Phone tickets")
    _tickets(stack, pid, ["AAA.US", "BBB.US"])
    v = browse(person)
    page = v.go("/orders/approvals")
    tickets = page.locator("article.ticket")
    expect(tickets).to_have_count(2)
    _check(page, "approvals")
    first, second = (tickets.nth(i).bounding_box() for i in (0, 1))
    assert first and second and second["y"] >= first["y"] + first["height"], "one card per row"

    v.guard.expect_refusal(403, r"/api/tickets/approve$", "a stale code asks for a fresh one")
    tickets.first.get_by_role("button", name="Approve", exact=True).click()
    answer_step_up_if_asked(v, person, page.locator(".toast", has_text="is approved"))
    expect(tickets).to_have_count(1)

    tickets.first.get_by_role("button", name="Reject", exact=True).click()
    sheet = page.get_by_role("dialog", name=re.compile("^Reject"))
    expect(sheet).to_be_visible()
    _check(page, "reject sheet")
    box = sheet.bounding_box()
    size = page.viewport_size
    assert box and size
    assert abs(box["x"]) < 1 and abs(box["width"] - size["width"]) < 1, "edge to edge"
    assert abs(box["y"] + box["height"] - size["height"]) <= 1, "on the bottom edge"
    assert box["y"] > size["height"] / 4, "the ticket stays in sight above the sheet"
    sheet.get_by_label("Reason").fill("Too big for me")
    sheet.get_by_role("button", name="Reject", exact=True).click()
    expect(page.locator(".toast", has_text="is rejected")).to_be_visible()
    expect(tickets).to_have_count(0)


@pytest.mark.parametrize("language", ["en", "el"])
def test_approving_every_order_fits_a_narrow_phone(browse, stack, language):
    """WCAG 1.4.10: the ticket names a portfolio and an amount, and Greek runs longer."""
    person = _trader(stack, f"phone-all-{language}")
    pid = _portfolio(stack, person, "A portfolio with a rather long name")
    _tickets(stack, pid, ["AAA.US", "BBB.US"])
    v = browse(person)
    assert v.api("PUT", "/api/auth/me/language", data={"language": language}).ok
    v.page.evaluate("(l) => localStorage.setItem('stonks.language', l)", language)
    page = v.go("/orders/approvals")
    name = {"en": "Approve all 2", "el": "Έγκριση και των 2"}[language]
    page.get_by_role("button", name=name).click()
    dialog = page.locator("dialog:modal")
    expect(dialog.locator(".ticket-lines")).to_be_visible()
    _check(page, f"approve every order, {language}")
    page.set_viewport_size({"width": 320, "height": 568})
    torn = dialog.locator(".whole").evaluate_all(
        "(all) => all.filter((e) => e.getClientRects().length > 1).map((e) => e.textContent)"
    )
    assert not torn, f"figures on two lines: {torn}"


def test_the_manual_ticket_is_a_bottom_sheet_on_a_phone(browse, stack):
    """REQ-EXEC-X-8: edge to edge, 44 px fields, and the first error comes into view."""
    person = _trader(stack, "phone-manual")
    _portfolio(stack, person, "Phone manual")
    v = browse(person)
    page = v.go("/orders/new")
    expect(page.get_by_role("heading", level=1)).to_have_text("New order")
    _settle(page, "/orders/new")
    _check(page, "new order")
    sheet = page.locator(".ticket-sheet")
    box = sheet.bounding_box()
    size = page.viewport_size
    assert box and size
    assert abs(box["x"]) < 1 and abs(box["width"] - size["width"]) < 1, "edge to edge"
    assert box["y"] + box["height"] >= size["height"], "down to the bottom edge"

    # Nothing filled in: the first field to fix scrolls up into view.
    review = page.get_by_role("button", name="Review order")
    review.scroll_into_view_if_needed()
    review.click()
    _in_sight(page, page.locator('[aria-invalid="true"]').first, "the first field to fix")
    # The ticker is first, and its search covers the page: it says why it opened.
    _in_sight(page, page.locator(".ti-sheet-error"), "what is wrong with it")
    _check(page, "ticker search with an error")
    page.locator("app-ticker-input").get_by_role("button", name="Done").click()
    _check(page, "new order with errors")

    # One mistake in the middle of the form, with the button far below it.
    add_tickers(ticker_field(page, "Ticker"), ["aaa.us"])
    page.get_by_label("Quantity").fill("2")
    page.get_by_role("button", name="Review order").click()
    _in_sight(page, page.locator("#mo-reason-error"), "the missing reason")

    page.get_by_label("Why this trade").fill("e2e phone rules")
    page.get_by_role("button", name="Review order").click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_contain_text("Buy 2 AAA.US?")
    _check(page, "order review")
    dialog.get_by_role("button", name="Place order").click()
    expect(page.locator(".result")).to_contain_text("Filled")
    _check(page, "order placed")

    # The trade has P&L and costs behind it now.
    for path in ("/orders", "/orders/fills", "/journal", "/journal?tab=costs", "/insights"):
        v.go(path)
        _settle(page, path)
        _check(page, path)


def test_stop_resume_and_halts_work_on_a_phone(browse, stack, lift_halts_after):
    """REQ-PORT-UX-5: the stop sheet, the halts list and the resume sheet."""
    person = _trader(stack, "phone-halts")
    pid = _portfolio(stack, person, "Phone halts")
    v = browse(person)
    allow_step_up(v)
    _follow(v, pid)
    page = v.go("/ops/halts")
    expect(page.get_by_role("heading", level=1)).to_have_text("Stop and resume")
    _settle(page, "/ops/halts")
    _check(page, "stop and resume")

    page.get_by_role("button", name="Stop trading…").click()
    sheet = page.get_by_role("dialog", name="Stop trading")
    expect(sheet.locator("app-mode-stamp")).to_contain_text("PAPER")
    _check(page, "stop sheet")
    sheet.get_by_role("button", name="Stop trading").click()
    halts = page.get_by_role("list", name="Active halts")
    expect(halts.locator("li")).to_have_count(1)
    _check(page, "halts list")

    halts.get_by_role("button", name="Resume trading").click()
    ticket = page.get_by_role("dialog", name="Resume trading?")
    expect(ticket).to_be_visible()
    _check(page, "resume sheet")
    ticket.get_by_role("button", name="Resume trading").click()
    expect(halts).to_have_count(0)


# ---- research pages -----------------------------------------------------------


def test_screen_results_keep_the_ticker_and_sort_metric_in_sight(browse, stack):
    """REQ-UNIV-XC-7: with more figures than a card shows, the sort metric stays."""
    v = browse(_trader(stack, "phone-screen"))
    page = v.go("/screener")
    page.get_by_role("checkbox", name="Stocks").check()
    page.get_by_role("button", name="Add a filter").click()
    page.get_by_label("Metric 1").select_option(label="Price")
    page.get_by_label("At least").fill("1")
    page.locator("details.columns summary").click()
    columns = page.locator("details.columns .checks input:enabled")
    for i in range(min(6, columns.count())):
        columns.nth(i).check()
    # Sorted by the last of them, the one a card has no room for.
    last = columns.nth(min(6, columns.count()) - 1)
    metric = last.evaluate("e => e.labels[0].textContent.trim()")
    page.get_by_label("Sort by").select_option(label=metric)
    page.get_by_role("button", name="Run screen").click()
    results = page.locator("section.results")
    row = results.locator("tbody tr", has_text="AAA.US").first
    expect(row).to_be_visible()
    for width in PHONES:
        page.set_viewport_size({"width": width, "height": 800})
        row.scroll_into_view_if_needed()
        _in_sight(page, row.get_by_role("link", name="AAA.US"), "the ticker")
        cell = row.locator("td.cell-figure")
        _in_sight(page, cell, f"the sort metric {metric}")
        assert cell.get_attribute("data-label") == metric
    _check(page, "screen results")


def test_universe_members_and_calendar_tables_fit_a_phone(browse, stack):
    """REQ-UNIV-XC-7: members, and each calendar as a list and as a table."""
    v = browse(stack.admin)
    made = v.api(
        "POST",
        "/api/universes",
        data={
            "id": "phone-members",
            "name": "Phone members",
            "kind": "list",
            "spec": {"tickers": ["AAA.US", "BBB.US"]},
        },
    )
    assert made.ok, made.text()
    refreshed = v.api("POST", "/api/universes/phone-members/refresh", data={})
    assert refreshed.ok, refreshed.text()
    page = v.page
    members = page.locator("section.members")
    for _ in range(30):
        v.go("/universes/phone-members")
        _settle(page, "/universes/phone-members")
        if members.locator("tbody tr").count():
            break
        page.wait_for_timeout(500)
    member = members.get_by_text("AAA.US", exact=True).first
    member.scroll_into_view_if_needed()
    _in_sight(page, member, "a member's ticker")
    _check(page, "universe members")

    v.go("/calendar")
    _settle(page, "/calendar")
    v.open_filters()
    page.get_by_role("radiogroup", name="Whose events").get_by_role(
        "radio", name="Everything"
    ).click()
    show = page.get_by_role("radiogroup", name="Show")
    expect(page.locator("li.event").first).to_be_visible()
    _check(page, "calendar, everything")
    for tab, sorted_by, name in (
        (r"^Earnings", "Date", "AAA.US"),
        (r"^Ex-dividend", "Ex-dividend", "AAA.US"),
        (r"^Economic", "Time", "Core Personal"),
    ):
        show.get_by_role("radio", name=re.compile(tab)).click()
        views = page.get_by_role("radiogroup", name="View")
        views.get_by_role("radio").first.click()
        _check(page, f"calendar {tab}, first view")
        views.get_by_role("radio").last.click()
        row = page.locator("app-data-table tbody tr", has_text=name).first
        expect(row).to_be_visible()
        row.scroll_into_view_if_needed()
        _in_sight(page, row.locator("td.cell-title"), f"{tab}: the name")
        _in_sight(page, row.locator(f'td[data-label="{sorted_by}"]'), f"{tab}: the date")
        _check(page, f"calendar {tab} table")


def test_options_and_the_engine_keep_the_phone_rules(browse, stack):
    """REQ-ADV-XC-3: the chain, a payoff, and engines that report."""
    trader = browse(_trader(stack, "phone-options"))
    page = trader.go("/options")
    expect(page.get_by_text(re.compile(r"Expiry \d{4}-\d{2}-\d{2}, \d+ days out"))).to_be_visible()
    _settle(page, "/options")
    _check(page, "options")
    page.get_by_label("Structure", exact=True).select_option(label="Bull call spread")
    page.get_by_label("Days to expiry").fill("30")
    page.get_by_role("button", name="Draw payoff").click()
    expect(page.locator("app-payoff-diagram").get_by_role("img")).to_be_visible()
    _check(page, "options payoff")

    _clear_engines(stack)
    _report(stack, "phone-steady", silent_for=timedelta(0))
    _report(stack, "phone-quiet", silent_for=timedelta(minutes=10))
    try:
        admin = browse(stack.admin)
        page = admin.go("/live")
        expect(page.get_by_role("region", name="phone-quiet")).to_contain_text("Silent")
        _settle(page, "/live")
        _check(page, "intraday engine")
    finally:
        _clear_engines(stack)
