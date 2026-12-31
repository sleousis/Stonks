"""The books pages (Journal, Insights, Risk, Behaviour, Look-through, Cash
flows, Tax, Books history and Import) on desktop and on a phone.

- Every page passes axe, and at 375px its tables are cards with the money
  figure on the first line and its controls are 44px (REQ-BOOKS-X-2, X-3).
- Hide money amounts hides every amount, across a reload (REQ-BOOKS-X-10).
- A day of the P&L calendar opens its trades in a sheet, and the review form
  keeps Save in view (REQ-BOOKS-PERF-1, PERF-2).
- A viewer reads and exports, sees no write control, and a forced write is
  refused (REQ-BOOKS-ROLE-2, INS-11).
- Someone with no portfolio or no fill is told the next step
  (REQ-BOOKS-ROLE-1, JRN-27).
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

import pytest
from playwright.sync_api import Page, expect

from stonks.accounts import PortfolioRepository, Scope
from stonks.accounts.users import UserRepository
from stonks.store.state import SqliteState
from tests.e2e.conftest import Visit
from tests.e2e.stack import Person, Stack
from tests.e2e.test_journeys_account import fresh_person

pytestmark = pytest.mark.e2e

JOURNAL_TABS = ("trades", "calendar", "results", "playbooks", "costs")
INSIGHTS_PAGES = (
    "/insights",
    "/insights/risk",
    "/insights/together",
    "/insights/cash-flows",
    "/insights/report",
    "/insights/tax",
    "/insights/behaviour",
    "/insights/history",
)
BOOKS_PAGES = (*(f"/journal?tab={tab}" for tab in JOURNAL_TABS), *INSIGHTS_PAGES)
IMPORT_PAGE = "/connections/import"

#: A money amount: with its currency, or the bare figures of `_book` that a table
#: shows under a header naming the currency.
MONEY = re.compile(r"[$€£]\s?\d|\d\s?[$€£]|\d,\d{3}\.\d\d|382\.00")


def _book(stack: Stack, person: Person, name: str, *, traded: bool = True) -> str:
    """A simulated book of the person's own. When traded: one win and one
    loss closed today by hand, and one position still open."""
    now = datetime.now(UTC)
    opened = (now - timedelta(days=5)).isoformat()
    closed = now.replace(hour=0, minute=1).isoformat()
    with SqliteState(stack.data_dir / "state.sqlite") as state:
        user = UserRepository(state).get(person.user_id)
        pid = PortfolioRepository(state).create(Scope.for_user(user), name=name).id
        if not traded:
            return pid
        for n, (ticker, side, qty, price, at) in enumerate(
            [
                ("AAA.US", "buy", 50, 100.0, opened),
                ("AAA.US", "sell", 50, 124.5, closed),
                ("BBB.US", "buy", 20, 80.0, opened),
                ("BBB.US", "sell", 20, 61.0, closed),
                ("CCC.US", "buy", 10, 40.0, opened),
            ]
        ):
            cid = f"manual:{pid}:{n}"
            state.execute(
                "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status,"
                " created_at, updated_at, portfolio_id, origin) VALUES (?, ?, ?, ?, 'market',"
                " 'filled', ?, ?, ?, 'manual')",
                [cid, ticker, side, qty, at, at, pid],
            )
            state.execute(
                "INSERT INTO fills (order_client_id, ticker, quantity, price, fee, filled_at,"
                " portfolio_id) VALUES (?, ?, ?, ?, 1, ?, ?)",
                [cid, ticker, qty, price, at, pid],
            )
        # A saved day, so the overview has figures to show (REQ-PORT-PNL-17
        # shows "No P&L yet" without one). It lies before the stack's tick days:
        # a real run may not go behind the last one, so a later saved day would
        # stop the paper run journeys that share this stack.
        day = (stack.market_end - timedelta(days=21)).isoformat()
        tick_id = f"tick-e2e-books-{pid}"
        state.execute(
            "INSERT INTO tick_runs (id, started_at, finished_at, status) VALUES (?, ?, ?, 'ok')",
            [tick_id, f"{day}T21:00:00+00:00", f"{day}T21:01:00+00:00"],
        )
        state.execute(
            "INSERT INTO portfolio_snapshots (tick_id, portfolio_id, as_of, taken_at, cash,"
            " positions_json, total_value) VALUES (?, ?, ?, ?, ?, ?, ?)",
            [tick_id, pid, day, f"{day}T21:00:00+00:00", 1000.0, '{"CCC.US": 10.0}', 1400.0],
        )
    return pid


LOOK_THROUGH_FUND = "SPY.US"


def _with_a_fund(v: Visit, pid: str) -> None:
    """The look-through panel shows only when the book holds a fund, and the
    market of the stack has none. Answer its one read."""

    def share(key: str, value: float, **extra) -> dict:
        return {
            "key": key,
            "value": value,
            "weight": value / 5000,
            "direct_value": 0.0,
            "fund_value": value,
            **extra,
        }

    v.context.route(
        "**/api/insights/look-through**",
        lambda route: route.fulfill(
            json={
                "portfolio_id": pid,
                "currency": "USD",
                "total_value": 5000.0,
                "look_through": {
                    "names": [share("AAA.US", 3000.0, name="Alpha", funds=[LOOK_THROUGH_FUND])],
                    "sector": [share("Technology", 3000.0)],
                    "country": [share("US", 3000.0)],
                    "funds": [
                        {
                            "fund": LOOK_THROUGH_FUND,
                            "value": 5000.0,
                            "covered": 0.6,
                            "as_of": "2026-01-02",
                            "stale": False,
                            "age_days": 3,
                        }
                    ],
                    "fund_value": 5000.0,
                    "listed_fund_value": 3000.0,
                },
                "funds_without_list": [],
                "not_looked_through": [],
                "notes": [],
            }
        ),
    )


def _open(v: Visit, path: str) -> Page:
    page = v.go(path)
    expect(page.get_by_role("heading", level=1)).to_be_visible()
    page.wait_for_load_state("networkidle")
    return page


#: Each table row on a phone: is it a card, and does money come on line one?
CARDS = """() => [...document.querySelectorAll('main table:not(.cal, .months)')]
  .filter(t => t.checkVisibility())
  .flatMap(t => {
    const row = t.querySelector('tbody tr:not(.skeleton)');
    if (!row) return [];
    const name = (t.caption?.textContent ?? t.className).trim();
    if (getComputedStyle(row).display === 'table-row') return [`${name}: rows are not cards`];
    const cells = [...row.children].filter(
      c => c.checkVisibility() && c.getBoundingClientRect().height > 1);
    const money = cells.find(c => c.matches('.card-money, .cell-figure'));
    if (!money) return /[$€£]\\s?\\d/.test(row.innerText) ? [`${name}: no money figure first`] : [];
    const top = Math.min(...cells.map(c => c.getBoundingClientRect().top));
    const line = money.getBoundingClientRect();
    return line.top - top > 24 ? [`${name}: money is not on the first line`] : [];
  })"""


def test_books_pages_pass_axe_and_stack_into_cards(browse, stack, viewport):
    person = fresh_person(stack, "trader", f"books-pages-{viewport}@e2e.test", "Bo Books")
    pid = _book(stack, person, f"Books {viewport}")
    v = browse(person)
    _with_a_fund(v, pid)
    flow = v.api(
        "POST",
        f"/api/portfolios/{pid}/cash-flows",
        data={"kind": "deposit", "amount": 750, "flow_date": f"{datetime.now(UTC):%Y-%m-%d}"},
    )
    assert flow.ok, flow.text()
    problems: list[str] = []
    for path in (*BOOKS_PAGES, IMPORT_PAGE):
        page = _open(v, path)
        v.check_page(f"books {path}")
        v.check_touch_targets(path)
        if v.phone:
            problems += [f"{path}: {p}" for p in page.evaluate(CARDS)]
    assert not problems, "\n".join(problems)
    # One trade, with its review form.
    page = _open(v, "/journal")
    page.locator("app-journal-trades .trade-link").first.click()
    expect(page.get_by_role("button", name="Save review")).to_be_visible()
    v.check_page("books trade")
    v.check_touch_targets("trade")


#: Text a person can read or hear in the page body.
SAID = """() => [document.querySelector('main').innerText,
  ...[...document.querySelectorAll('main [aria-label], main [title], main .visually-hidden')]
    .map(e => `${e.getAttribute('aria-label') ?? ''} ${e.title} ${e.textContent}`)].join('\\n')"""


def test_hide_money_amounts_covers_every_books_page_and_a_reload(browse, stack, viewport):
    person = fresh_person(stack, "trader", f"books-priv-{viewport}@e2e.test", "Pri Vate")
    pid = _book(stack, person, f"Private {viewport}")
    v = browse(person)
    _with_a_fund(v, pid)
    page = _open(v, "/journal")
    assert MONEY.search(page.evaluate(SAID)), "the amounts show before they are hidden"
    if v.phone:
        page.locator("app-bottom-nav button[data-open-nav]").click()
    else:
        page.locator("app-account-menu button").first.click()
    page.get_by_role("button", name="Hide money amounts").click()
    page.keyboard.press("Escape")
    page.reload()
    leaks: list[str] = []
    for path in BOOKS_PAGES:
        page = _open(v, path)
        said = page.evaluate(SAID)
        leaks += [
            f"{path}: {said[max(0, m.start() - 30) : m.end() + 12]!r}" for m in MONEY.finditer(said)
        ]
    assert not leaks, "\n".join(leaks)
    # The short figures of the calendar have no currency sign: check them by place.
    page = _open(v, "/journal?tab=calendar")
    cells = page.locator("table.cal td.traded .amt-short").all_text_contents()
    assert cells and all(not re.search(r"\d", c) for c in cells), cells
    # Percentages stay: the weight of each group on the overview.
    page = _open(v, "/insights")
    assert re.search(r"\d\s?%", page.evaluate(SAID))


def test_a_calendar_day_opens_its_trades_and_a_review_saves(browse, stack, viewport):
    person = fresh_person(stack, "trader", f"books-day-{viewport}@e2e.test", "Dee Day")
    _book(stack, person, f"Days {viewport}")
    v = browse(person)
    page = _open(v, "/journal?tab=calendar")
    days = page.locator("table.cal button.day-pick")
    expect(days.first).to_be_visible()  # the days are read after the page
    sizes = [d.bounding_box() for d in days.all()]
    assert len(sizes) >= 28
    assert all(b and b["width"] >= 44 and b["height"] >= 44 for b in sizes), sizes
    if v.phone:
        expect(page.locator("table.cal .week-head")).to_be_hidden()
        expect(page.get_by_role("heading", name="By week")).to_be_visible()
    page.locator("table.cal td.traded button.day-pick").click()
    sheet = page.locator("app-journal-day-sheet dialog")
    expect(sheet).to_be_visible()
    expect(sheet.get_by_role("link")).to_have_count(2)
    expect(sheet).to_contain_text("AAA.US")
    v.check_page("books day sheet")
    sheet.get_by_role("button", name="Write the day note").click()
    expect(sheet).to_be_hidden()
    expect(page.locator("#note-plan")).to_be_focused()

    page.locator("table.cal td.traded button.day-pick").click()
    sheet.get_by_role("link").filter(has_text="AAA.US").click()
    expect(sheet).to_be_hidden()
    expect(page.get_by_role("heading", level=1)).to_contain_text("AAA.US")
    text = page.locator("#review-text")
    before = text.bounding_box()
    text.fill("\n".join(f"line {i}" for i in range(12)))
    after = text.bounding_box()
    assert before and after and after["height"] > before["height"] + 40, (before, after)
    page.get_by_role("button", name="late entry").click()
    expect(page.locator("#mistakes")).to_have_value("late entry")
    save = page.get_by_role("button", name="Save review")
    if v.phone:
        # With the top of the form on screen, Save is in view too, and on top.
        page.locator("#tags").scroll_into_view_if_needed()
        page.locator("#tags").focus()
        expect(save).to_be_in_viewport(ratio=1)
        box = save.bounding_box()
        assert box
        on_top = page.evaluate(
            "([x, y]) => document.elementFromPoint(x, y)?.closest('button')?.textContent?.trim()",
            [box["x"] + box["width"] / 2, box["y"] + box["height"] / 2],
        )
        assert on_top == "Save review"
    save.click()
    expect(page.get_by_text("Saved the review.")).to_be_visible()


#: Controls that write, by the words on them.
WRITES = re.compile(
    r"^(Save|Record|Add|Correct|Archive|Restore|Import|Undo|Use oldest first|Delete|Write)\b"
)


def test_a_viewer_reads_every_books_page_and_can_write_none(browse, stack, viewport):
    person = fresh_person(stack, "viewer", f"books-viewer-{viewport}@e2e.test", "Vi Ewer")
    pid = _book(stack, person, f"Viewer books {viewport}")
    v = browse(person)
    found: list[str] = []
    for path in (*BOOKS_PAGES, IMPORT_PAGE):
        page = _open(v, path)
        v.check_page(f"books viewer {path}")
        # The ticker field's own buttons pick names for a read, they save nothing.
        names = page.locator(
            "main button:not(app-ticker-input button), main a.btn"
        ).all_inner_texts()
        found += [f"{path}: {n}" for n in names if WRITES.match(n.strip())]
        if page.locator("main textarea, main input[type=file]").count():
            found.append(f"{path}: a field to write in")
    page = _open(v, "/journal")
    page.locator("app-journal-trades .trade-link").first.click()
    expect(page.get_by_role("heading", name="Review", exact=True)).to_be_visible()
    if page.locator("main textarea, main form").count():
        found.append("trade: a review form")
    trade_id = int(page.url.rsplit("/", 1)[-1].split("?")[0])
    assert not found, "\n".join(found)

    # Reading and exporting work.
    for path in (
        "/api/exports/round-trips",
        "/api/exports/cash-flows",
        f"/api/tax/exports/gains?year={datetime.now(UTC).year}",
    ):
        sep = "&" if "?" in path else "?"
        assert v.api("GET", f"{path}{sep}portfolio_id={pid}").status == 200, path

    # A write forced past the console is refused, on every books route.
    day = f"{datetime.now(UTC):%Y-%m-%d}"
    q = f"portfolio_id={pid}"
    writes = (
        ("PUT", f"/api/journal/trades/{trade_id}/review?{q}", {"review": "x"}),
        ("PUT", f"/api/journal/days/{day}?{q}", {"plan": "x"}),
        ("POST", "/api/journal/playbooks", {"name": "x"}),
        ("PUT", f"/api/tax/settings?{q}", {"base_currency": "EUR"}),
        ("PUT", f"/api/tax/lots/picks?{q}", {"sell_fill_id": 1, "picks": []}),
        ("POST", f"/api/tca/orders/manual:{pid}:0/notes?{q}", {"note": "x"}),
        (
            "POST",
            f"/api/portfolios/{pid}/cash-flows",
            {"kind": "deposit", "amount": 1, "flow_date": day},
        ),
        ("POST", "/api/statement-imports/preview", {"text": "a,b", "filename": "x.csv"}),
        ("PUT", "/api/risk/limits", {"max_open_positions": 1}),
    )
    statuses = {f"{m} {p}": v.api(m, p, data=body).status for m, p, body in writes}
    assert all(s == 403 for s in statuses.values()), statuses


def test_the_first_visit_names_the_next_step_on_every_books_page(browse, stack, viewport):
    person = fresh_person(stack, "trader", f"books-first-{viewport}@e2e.test", "Fay First")
    v = browse(person)
    for path in BOOKS_PAGES:
        page = _open(v, path)
        empty = page.locator("main app-no-book")
        expect(empty).to_have_count(1)
        expect(empty.locator("a[href='/welcome?step=portfolio']")).to_be_visible()
        expect(empty.locator("a[href='/connections/import']")).to_be_visible()
    v.check_page("books no portfolio")

    _book(stack, person, f"First {viewport}", traded=False)
    for tab in JOURNAL_TABS:
        page = _open(v, f"/journal?tab={tab}")
        empty = page.locator("main app-first-trade")
        expect(empty).to_have_count(1)
        for href in ("/strategies", "/orders/new", "/connections/import"):
            expect(empty.locator(f"a[href='{href}']")).to_be_visible()
        v.check_page(f"books no fills {tab}")
        v.check_touch_targets(f"no fills {tab}")
