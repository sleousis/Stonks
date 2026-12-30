"""Journeys for the daily moments on Today (docs/design/ux-ease.md, flows 1
and 2, changes 1 and 9), on a 390 x 844 phone with touch:

- the pre-open check: halt state, the next trading run, what waits and the
  last trading run's result all sit in the first 844 px of Today, with and
  without a halt;
- one order approves in 2 taps from Today, the code counted;
- a paper run of 3 approves in 3 taps, the code counted, through the same
  run ticket Approvals uses;
- a live run keeps the LIVE stamp, the brass button and the code;
- a viewer sees no setup card and no Approve,
- the markets around what a trader holds, with only prices stored.

Each test has its own trader and portfolios, with order tickets written the
way a trading run writes them, so the shared trader's figures stay as the
other journeys expect them. A tap is one click; a code entry counts as one.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta

import pyotp
import pytest
from playwright.sync_api import Locator, Page, expect

from stonks.accounts import PortfolioRepository, Scope
from stonks.accounts.users import UserRepository
from stonks.core.types import Order
from stonks.production.tickets import SubmitWindow, write_tickets
from stonks.store.state import SqliteState
from tests.e2e.conftest import Visit
from tests.e2e.stack import Person, Stack
from tests.e2e.test_journeys import enrol, wait_until_second_factor_is_stale

pytestmark = pytest.mark.e2e

PHONE = {"width": 390, "height": 844}


@pytest.fixture
def viewport() -> str:
    """Every journey here is a phone journey (touch on, 390 x 844 set below)."""
    return "phone"


def _trader(stack: Stack, slug: str) -> Person:
    person = stack.add_person("trader", f"today-{slug}@e2e.test", f"Tia {slug}")
    person.totp_secret = pyotp.random_base32()
    enrol(stack, person)
    return person


def _run(stack: Stack, person: Person, name: str, tickers: list[str], *, live: bool) -> str:
    """A portfolio of ``person`` with one trading run's tickets waiting for
    approval, as a run writes them for a strategy followed in Approve each
    trade. A live one is a broker portfolio at Real money, small, written
    the way the stage machine writes it (the change row first)."""
    now = datetime.now(UTC)
    with SqliteState(stack.data_dir / "state.sqlite") as state:
        user = UserRepository(state).get(person.user_id)
        pid = (
            PortfolioRepository(state)
            .create(
                Scope.for_user(user),
                name=name,
                kind="broker" if live else "simulated",
                initial_cash=100_000,
            )
            .id
        )
        if live:
            for frm, to in (("sim_paper", "broker_paper"), ("broker_paper", "live_small")):
                state.execute(
                    "INSERT INTO live_stage_changes (portfolio_id, from_stage, to_stage,"
                    " direction, actor, reason, gate_report_json, created_at)"
                    " VALUES (?, ?, ?, 'promote', 'test:e2e', 'seeded for e2e', '{}', ?)",
                    [pid, frm, to, now.isoformat()],
                )
                state.execute("UPDATE portfolios SET live_stage = ? WHERE id = ?", [to, pid])
        orders = [
            Order(
                client_id=f"{stack.market_end}:{pid}:e2e_today:{t}:buy",
                ticker=t,
                side="buy",
                quantity=float(i + 2),
                strategy_id="e2e_today",
                portfolio_id=pid,
                decision_price=25.0,
                decision_context={"score": 0.5},
            )
            for i, t in enumerate(tickers)
        ]
        write_tickets(
            state,
            orders,
            portfolio_id=pid,
            tick_id=None,
            as_of=stack.market_end,
            window=SubmitWindow(now - timedelta(minutes=5), now + timedelta(hours=12)),
            hold=lambda _: "approve_mode",  # type: ignore[arg-type,return-value]
            now=now,
        )
    return pid


def _awaiting(v: Visit) -> int:
    items = v.api("GET", "/api/tickets?status=awaiting_approval").json()
    rows = items if isinstance(items, list) else items["items"]
    return sum(1 for t in rows if t["status"] == "awaiting_approval")


class Taps:
    """Counts taps on the way through a journey."""

    def __init__(self, page: Page) -> None:
        self.page = page
        self.count = 0

    def tap(self, target: Locator) -> None:
        target.click()
        self.count += 1

    def code(self, person: Person) -> None:
        """The step-up prompt: typing the code and confirming is one tap."""
        sheet = self.page.get_by_role("dialog").filter(
            has=self.page.get_by_label("Code from your authenticator app")
        )
        expect(sheet).to_be_visible()
        sheet.get_by_label("Code from your authenticator app").fill(person.code())
        sheet.get_by_role("button", name="Confirm").click()
        self.count += 1


def _today(v: Visit) -> Page:
    v.page.set_viewport_size(PHONE)
    page = v.go("/")
    expect(page.get_by_role("heading", level=1)).to_have_text("Today")
    return page


def _in_first_screen(page: Page, target: Locator, what: str) -> None:
    expect(target).to_be_visible()
    box = target.bounding_box()
    assert box is not None, what
    # Measured from the top of the page, before any scroll.
    top = box["y"] + page.evaluate("() => window.scrollY")
    assert top + box["height"] <= PHONE["height"], f"{what} ends at {top + box['height']:.0f}px"


def _check_today_answers(page: Page) -> None:
    standfirst = page.locator("app-page-header .standfirst")
    expect(standfirst).to_contain_text("Next trading run")
    expect(standfirst).to_contain_text(re.compile(r"Last trading run [^:]+:\d\d: \w"))
    _in_first_screen(page, page.locator("app-session-strip .strip"), "halt state")
    _in_first_screen(page, standfirst, "next and last trading run")
    waiting = page.locator("app-waiting-block section")
    _in_first_screen(
        page, waiting.get_by_role("heading", name=re.compile("Waiting for you")), "waiting"
    )
    _in_first_screen(page, waiting.locator(".ticket-row").first, "the first waiting order")


def test_today_answers_the_pre_open_check_in_the_first_screen(browse, stack):
    person = _trader(stack, "check")
    pid = _run(stack, person, "Check book", ["AAA.US", "BBB.US", "CCC.US"], live=False)
    v = browse(person)
    page = _today(v)
    _check_today_answers(page)
    v.check_page("today-ux-first-screen")

    # Halted: the red rail is still first, and the four answers still fit.
    stopped = v.api(
        "POST",
        "/api/halts/kill",
        data={"scope": "portfolio", "portfolio_id": pid, "reason": "e2e pre-open check"},
    )
    assert stopped.status == 201, stopped.text()
    page = _today(v)
    expect(page.locator("app-session-strip .strip")).to_have_attribute("data-tone", "kill")
    _check_today_answers(page)
    v.check_page("today-ux-first-screen-halted")


def test_one_order_approves_in_two_taps(browse, stack):
    person = _trader(stack, "one")
    _run(stack, person, "One book", ["AAA.US"], live=False)
    v = browse(person)
    wait_until_second_factor_is_stale(v)
    page = _today(v)
    waiting = page.locator("app-waiting-block section")
    # One order: no Approve all, only its own Approve.
    expect(waiting.locator(".run-head button")).to_have_count(0)
    taps = Taps(page)
    taps.tap(waiting.get_by_role("button", name="Approve Buy AAA.US"))
    taps.code(person)
    expect(page.locator("app-waiting-block section")).to_have_count(0)
    assert taps.count == 2
    assert _awaiting(v) == 0


def test_a_paper_run_of_three_approves_in_three_taps(browse, stack):
    person = _trader(stack, "paper")
    _run(stack, person, "Paper run book", ["AAA.US", "BBB.US", "CCC.US"], live=False)
    v = browse(person)
    wait_until_second_factor_is_stale(v)
    page = _today(v)
    head = page.locator("app-waiting-block .run-head")
    expect(head).to_contain_text("Paper run book")
    expect(head.locator("app-mode-stamp")).to_contain_text("PAPER")
    approve_all = head.get_by_role("button", name="Approve all 3 orders in Paper run book")
    expect(approve_all).not_to_have_class(re.compile(r"\bbtn-live\b"))
    box = approve_all.bounding_box()
    assert box and box["height"] >= 44, box

    taps = Taps(page)
    taps.tap(approve_all)
    # The same run ticket as Approvals: PAPER, the count, the amount, send by.
    ticket = page.get_by_role("dialog", name=re.compile("Approve 3 orders in Paper run book"))
    expect(ticket).to_contain_text("Approve a trading run")
    expect(ticket.locator("app-mode-stamp")).to_contain_text("PAPER")
    expect(ticket).to_contain_text("Send by")
    v.check_page("today-ux-run-ticket")
    taps.tap(ticket.get_by_role("button", name="Approve 3"))
    taps.code(person)
    expect(page.locator("app-waiting-block section")).to_have_count(0)
    assert taps.count <= 3, taps.count
    assert _awaiting(v) == 0


def test_a_live_run_keeps_live_brass_and_the_code(browse, stack):
    person = _trader(stack, "live")
    _run(stack, person, "Live run book", ["AAA.US", "BBB.US"], live=True)
    v = browse(person)
    wait_until_second_factor_is_stale(v)
    page = _today(v)
    head = page.locator("app-waiting-block .run-head")
    expect(head.locator("app-mode-stamp")).to_contain_text("LIVE")
    approve_all = head.get_by_role("button", name="Approve all 2 orders in Live run book")
    expect(approve_all).to_have_class(re.compile(r"\bbtn-live\b"))
    v.check_page("today-ux-live-run")
    approve_all.click()
    ticket = page.get_by_role("dialog", name=re.compile("Approve 2 orders in Live run book"))
    expect(ticket.locator("app-mode-stamp")).to_contain_text("LIVE")
    ticket.get_by_role("button", name="Approve 2").click()
    # The code is asked every time it is not fresh, live included.
    Taps(page).code(person)
    expect(page.locator("app-waiting-block section")).to_have_count(0)
    assert _awaiting(v) == 0


def test_approvals_states_the_code_step_only_when_it_will_happen(browse, stack):
    person = _trader(stack, "approvals")
    _run(stack, person, "Approvals book", ["AAA.US", "BBB.US"], live=False)
    v = browse(person)
    v.page.set_viewport_size(PHONE)
    page = v.go("/orders/approvals")
    lead = page.locator("app-tickets-page .lead")
    # Fresh from sign-in: no code will be asked.
    if v.api("GET", "/api/auth/me").json().get("mfa_fresh"):
        expect(lead).not_to_contain_text("authenticator")
    wait_until_second_factor_is_stale(v)
    page = v.go("/orders/approvals")
    expect(page.locator("app-tickets-page .lead")).to_contain_text(
        "Approving asks for a code from your authenticator app."
    )
    expect(page.locator("app-tickets-page article.ticket").first).to_contain_text("Suggested by")
    v.check_page("approvals-ux")


def test_a_viewer_sees_no_setup_and_no_approve(browse, stack):
    person = stack.add_person("viewer", "today-viewer@e2e.test", "Vic Viewer")
    person.totp_secret = pyotp.random_base32()
    enrol(stack, person)
    v = browse(person)
    page = _today(v)
    expect(page.locator("app-setup-card section, app-setup-card .setup-line")).to_have_count(0)
    main = page.locator("main")
    # A viewer holds paper.manage, so Today offers the paper start instead of
    # saying they cannot have a portfolio (open sign-up, 23.18).
    expect(main.get_by_role("link", name="Follow a strategy").first).to_be_visible()
    expect(main.get_by_role("button", name=re.compile("^Approve"))).to_have_count(0)
    v.check_page("today-ux-viewer")


def _holds(stack: Stack, person: Person, name: str, positions: dict[str, float]) -> None:
    """A paper portfolio of ``person`` that holds ``positions``."""
    with SqliteState(stack.data_dir / "state.sqlite") as state:
        owner = Scope.for_user(UserRepository(state).get(person.user_id))
        book = PortfolioRepository(state).create(owner, name=name, initial_cash=100_000)
        run = state.sql("SELECT id FROM tick_runs ORDER BY started_at DESC LIMIT 1")[0]["id"]
        state.execute(
            "INSERT INTO portfolio_snapshots (tick_id, portfolio_id, as_of, taken_at, cash,"
            " positions_json, total_value) VALUES (?, ?, ?, ?, 90000, ?, 100000)",
            [
                run,
                book.id,
                stack.market_end.isoformat(),
                f"{stack.market_end}T21:00:00+00:00",
                json.dumps(positions),
            ],
        )


def test_today_shows_the_markets_around_what_you_hold(browse, stack):
    """REQ-UX-TODAY-12 to 15: what moved, the exchanges in use, an index
    chart from the fund that stands in, and what the data does not hold said
    in words. The seeded install has prices only, as on a free data plan."""
    person = _trader(stack, "markets")
    _holds(stack, person, "Markets book", {"AAA.US": 20, "BTC-USD.CC": 0.1})
    v = browse(person)
    page = _today(v)
    moves = page.locator("app-moves-section")
    expect(moves.get_by_role("heading", name="What moved")).to_be_visible()
    expect(moves.locator(".move")).to_have_count(2)
    expect(moves.locator(".move").first).to_contain_text(re.compile(r"\d+\.\d\d%"))
    expect(moves).to_contain_text("No earnings or dividend dates are stored.")
    exchanges = page.get_by_role("list", name="Exchanges").get_by_role("listitem")
    expect(exchanges).to_have_count(2)
    expect(exchanges.filter(has_text="Crypto")).to_contain_text("Never closes")
    index = page.get_by_role("list", name="Indices").get_by_role("listitem").first
    expect(index).to_contain_text("Fund SPY.US")
    expect(page.locator("app-headlines-section")).to_contain_text("none are stored yet")
    expect(page.locator("main").locator("app-error-state")).to_have_count(0)
    v.check_page("today-ux-markets")
