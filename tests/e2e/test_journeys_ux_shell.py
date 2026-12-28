"""Journeys for the shell of the fewer-steps change (docs/design/ux-ease.md,
Navigation, flows 3 and 8, changes 2, 3, 4, 5, 10 and 11), on a 390 x 844
phone with touch:

- the Orders tab opens Approvals while orders wait, and its badge counts them;
- the More sheet shows every group open, System first for admins, with one
  name per page (Dashboard, Watchlists, People, Settings);
- Stop trading sits in the first viewport on every page and stops in 2 taps;
- a halt on another portfolio is one neutral chip, the rail stays calm;
- the Stop trading sheet names the waiting orders it cancels;
- a refused action toasts plain words, no HTTP status name and no id;
- Add person preselects Trader with one line per role and one primary button;
- no page is wider than a 360 px screen.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

import pyotp
import pytest
from playwright.sync_api import Page, Request, expect

from stonks.accounts import PortfolioRepository, Scope
from stonks.accounts.users import UserRepository
from stonks.core.types import Order
from stonks.production.tickets import SubmitWindow, write_tickets
from stonks.store.state import SqliteState
from tests.e2e.conftest import CONSOLE_EVENTS, Visit
from tests.e2e.stack import Person, Stack
from tests.e2e.test_journeys import enrol

pytestmark = pytest.mark.e2e

PHONE = {"width": 390, "height": 844}
NARROW = {"width": 360, "height": 780}

#: Words the nav no longer uses (vocabulary.md, Renamed words).
OLD_NAV_WORDS = ("Lists", "Users", "System settings")
#: HTTP status names never shown to a person (Copy rules).
STATUS_NAMES = re.compile(
    r"\b(Conflict|Forbidden|Unprocessable|Bad Request|Internal Server Error|"
    r"Service Unavailable|Invalid request|HTTP \d{3})\b"
)
#: Ids a person cannot use (Copy rules).
IDS = re.compile(r"\b(?:sub|pf|tk)_[0-9a-f]{6,}\b")


@pytest.fixture
def viewport() -> str:
    """Every journey here is a phone journey (touch on, 390 x 844 set below)."""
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


def _trader(stack: Stack, slug: str) -> Person:
    person = stack.add_person("trader", f"shell-{slug}@e2e.test", f"Sam {slug}")
    person.totp_secret = pyotp.random_base32()
    enrol(stack, person)
    return person


def _portfolio(stack: Stack, person: Person, name: str) -> str:
    with SqliteState(stack.data_dir / "state.sqlite") as state:
        user = UserRepository(state).get(person.user_id)
        return PortfolioRepository(state).create(Scope.for_user(user), name=name).id


def _tickets(stack: Stack, pid: str, tickers: list[str], *, closes: datetime | None = None) -> None:
    """Order tickets waiting for approval, as a trading run writes them.
    ``closes`` ends their submit window, 12 hours from now by default."""
    now = datetime.now(UTC)
    closes = closes or now + timedelta(hours=12)
    orders = [
        Order(
            client_id=f"{stack.market_end}:{pid}:e2e_shell:{t}:buy",
            ticker=t,
            side="buy",
            quantity=float(i + 1),
            strategy_id="e2e_shell",
            portfolio_id=pid,
            decision_price=25.0,
            decision_context={"score": 0.5},
        )
        for i, t in enumerate(tickers)
    ]
    with SqliteState(stack.data_dir / "state.sqlite") as state:
        write_tickets(
            state,
            orders,
            portfolio_id=pid,
            tick_id=None,
            as_of=stack.market_end,
            window=SubmitWindow(now - timedelta(minutes=5), closes),
            hold=lambda _: "approve_mode",  # type: ignore[arg-type,return-value]
            now=now,
        )


def _phone(v: Visit, path: str = "/") -> Page:
    v.page.set_viewport_size(PHONE)
    page = v.go(path)
    expect(page.get_by_role("heading", level=1)).to_be_visible()
    return page


def _orders_tab(page: Page):
    return page.locator("app-bottom-nav nav.bottom-nav a.tab", has_text="Orders")


def _shot(page: Page, name: str) -> None:
    """After screenshots for the review, when STONKS_UX_SHOTS names a folder."""
    import os
    from pathlib import Path

    folder = os.environ.get("STONKS_UX_SHOTS")
    if folder:
        Path(folder).mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(Path(folder) / f"{name}.png"))


def test_the_orders_tab_opens_approvals_while_orders_wait(browse, stack):
    person = _trader(stack, "badge")
    pid = _portfolio(stack, person, "Badge book")
    _tickets(stack, pid, ["AAA.US", "BBB.US"])
    v = browse(person)
    page = _phone(v)
    tab = _orders_tab(page)
    expect(tab.locator(".tab-badge")).to_have_text("2")
    expect(tab).to_have_attribute("href", "/orders/approvals")
    tab.click()
    expect(page).to_have_url(re.compile(r"/orders/approvals$"))
    expect(page.locator("main")).to_contain_text("AAA.US")
    _shot(page, "shell-orders-tab-approvals-phone")

    # Nothing waits: the tab opens the Orders list.
    calm = browse(_trader(stack, "nobadge"))
    page = _phone(calm)
    expect(_orders_tab(page).locator(".tab-badge")).to_have_count(0)
    expect(_orders_tab(page)).to_have_attribute("href", "/orders")


def test_more_shows_every_page_open_with_one_name_each(browse, stack):
    v = browse(stack.admin)
    page = _phone(v)
    page.locator("app-bottom-nav button[data-open-nav]").click()
    sheet = page.locator("#more-sheet")
    expect(sheet).to_be_visible()
    # No folds: every link shows, System first for an admin.
    expect(sheet.locator("details")).to_have_count(0)
    expect(sheet.locator("section.group h3").first).to_have_text("System")
    for name in ("Dashboard", "People", "Settings", "Watchlists", "Stop and resume"):
        expect(sheet.get_by_role("link", name=name, exact=True)).to_be_visible()
    links = [t.strip() for t in sheet.locator("nav a").all_inner_texts()]
    for old in OLD_NAV_WORDS:
        assert old not in links, f"old nav word {old!r} in {links}"
    assert links.count("Overview") == 1, links
    _shot(page, "shell-more-sheet-admin-phone")
    # Data is 2 taps from Today.
    sheet.get_by_role("link", name="Data", exact=True).click()
    expect(page).to_have_url(re.compile(r"/data"))
    v.check_page("more-sheet-data")


def test_stop_is_in_the_first_screen_everywhere_and_no_page_is_too_wide(
    browse, stack, lift_halts_after
):
    v = browse(stack.admin)
    page = _phone(v)
    page.locator("app-bottom-nav button[data-open-nav]").click()
    hrefs = page.locator("#more-sheet nav a").evaluate_all(
        "links => links.map(a => a.getAttribute('href'))"
    )
    page.keyboard.press("Escape")
    routes = ["/", "/orders", "/strategies", "/insights", *hrefs]
    seen: list[str] = []
    for path in dict.fromkeys(routes):
        page.set_viewport_size(PHONE)
        page = v.go(path)
        expect(page.get_by_role("heading", level=1).first).to_be_visible()
        stop = page.locator("app-session-strip").get_by_role("button", name="Stop trading")
        expect(stop).to_be_visible()
        box = stop.bounding_box()
        assert box and box["y"] + box["height"] <= PHONE["height"], f"{path}: Stop at {box}"
        assert box["height"] >= 44, f"{path}: Stop is {box['height']}px tall"
        text = page.locator("body").inner_text()
        assert not STATUS_NAMES.search(text), f"{path}: {STATUS_NAMES.search(text)}"
        assert not IDS.search(text), f"{path}: shows an id {IDS.search(text)}"
        page.set_viewport_size(NARROW)
        page.wait_for_timeout(150)
        widths = page.evaluate(
            "() => [document.documentElement.scrollWidth, document.documentElement.clientWidth]"
        )
        assert widths[0] <= widths[1], f"{path}: wider than 360 px {widths}"
        seen.append(path)
    assert len(seen) >= 20, seen

    # Stop trading submits in 2 taps from any page, the reason filled in.
    page.set_viewport_size(PHONE)
    page = v.go("/charts")
    page.locator("app-session-strip").get_by_role("button", name="Stop trading").click()
    sheet = page.get_by_role("dialog", name="Stop trading")
    expect(sheet.locator("app-mode-stamp")).to_contain_text("PAPER")
    sheet.get_by_role("button", name="Stop trading").click()
    strip = page.locator("app-session-strip .strip")
    expect(strip).to_have_attribute("data-tone", "kill")
    # Folded below 640 px: a status line and Resume, no banner and no toast.
    # The folded line names what stopped (REQ-UX-SAFE-11).
    expect(strip.locator(".halt-line")).to_contain_text("Trading stopped for")
    expect(strip.get_by_role("button", name="Resume")).to_be_visible()
    expect(page.get_by_role("region", name="Trading halted")).to_have_count(0)
    expect(page.locator(".toast", has_text="Trading stopped")).to_have_count(0)
    _shot(page, "shell-halt-folded-phone")
    v.check_page("halt-folded")


def test_a_halt_on_another_portfolio_stays_neutral(browse, stack, lift_halts_after):
    v = browse(stack.admin)
    made = v.api("POST", "/api/portfolios", data={"name": "Side book ux", "initial_cash": 10_000})
    assert made.status == 201, made.text()
    stopped = v.api(
        "POST",
        "/api/halts/kill",
        data={"scope": "portfolio", "portfolio_id": made.json()["id"], "reason": "e2e side"},
    )
    assert stopped.status == 201, stopped.text()
    page = _phone(v)
    strip = page.locator("app-session-strip .strip")
    expect(strip).to_have_attribute("data-tone", "calm")
    chip = strip.get_by_role("link", name="1 other portfolio stopped")
    expect(chip).to_have_attribute("href", "/ops/halts/all")
    expect(strip.get_by_role("button", name="Stop trading")).to_be_visible()
    expect(page.get_by_role("region", name="Trading halted")).to_have_count(0)
    _shot(page, "shell-other-portfolio-halt-phone")
    v.check_page("halt-other-portfolio")


def test_a_halt_raised_elsewhere_reaches_every_open_tab_over_one_stream(
    browse, stack, lift_halts_after
):
    """REQ-UX-SHELL-13/15: a Stop trading from another channel shows in open
    tabs within seconds, without a reload, and the tabs share one stream."""
    v = browse(stack.admin)
    v.context.unroute(CONSOLE_EVENTS)
    made = v.api("POST", "/api/portfolios", data={"name": "Pushed book ux", "initial_cash": 10_000})
    assert made.status == 201, made.text()
    # Count the streams of the documents opened from here on. The signed-in
    # page may retry its stream just before the navigation below unloads it,
    # and that request never ends in an event, so it is left out by time.
    counting: list[bool] = []
    streams: list[Request] = []
    v.page.on("framenavigated", lambda f: counting.append(True) if f.parent_frame is None else None)
    v.context.on(
        "request",
        lambda r: streams.append(r) if counting and "/api/console/events" in r.url else None,
    )
    page = _phone(v)
    second = v.context.new_page()
    second.set_viewport_size(PHONE)
    second.goto(stack.base_url + "/")
    for p in (page, second):
        expect(p.locator("app-session-strip .strip")).to_have_attribute("data-tone", "calm")
    page.wait_for_timeout(1500)  # both tabs started; one holds the stream
    stopped = v.api(
        "POST",
        "/api/halts/kill",
        data={"scope": "portfolio", "portfolio_id": made.json()["id"], "reason": "e2e pushed"},
    )
    assert stopped.status == 201, stopped.text()
    # Well inside the 30 s poll: the stream carried it.
    for p in (page, second):
        chip = p.locator("app-session-strip .strip").get_by_role(
            "link", name="1 other portfolio stopped"
        )
        expect(chip).to_be_visible(timeout=5_000)
    assert len(streams) == 1, [r.url for r in streams]
    second.close()


def test_a_follow_changed_on_another_device_shows_without_a_reload(browse, stack):
    """REQ-QUAL-LIFT-5: the strategy page and Stop trading keep up with a
    follow made elsewhere, and the page is never loaded again."""
    from tests.e2e.stack import ACTIVE_IDS

    person = _trader(stack, "followed")
    pid = _portfolio(stack, person, "Followed book")
    v = browse(person)
    v.context.unroute(CONSOLE_EVENTS)
    page = v.go(f"/strategies/{ACTIVE_IDS['AAA.US']}")
    panel = page.get_by_role("region", name="Follow", exact=True)
    expect(panel.get_by_role("button", name="Follow", exact=True)).to_be_visible()
    stop = page.locator("app-session-strip").get_by_role("button", name="Stop trading")
    expect(stop).to_have_count(0)  # nothing trades yet (FR-06)
    page.evaluate("window.sameDocument = true")

    body = {"strategy_id": ACTIVE_IDS["AAA.US"], "portfolio_id": pid, "mode": "paper"}
    made = v.api("POST", "/api/subscriptions", data=body)
    assert made.status == 201, made.text()
    expect(panel.locator(".lead")).to_contain_text(
        "You follow it in Followed book, Paper.", timeout=5_000
    )
    expect(stop).to_be_visible(timeout=5_000)

    off = v.api("PATCH", f"/api/subscriptions/{made.json()['id']}", data={"enabled": False})
    assert off.status == 200, off.text()
    expect(panel.locator("app-follow-control").get_by_role("switch")).to_have_attribute(
        "aria-checked", "false", timeout=5_000
    )
    assert page.evaluate("window.sameDocument") is True
    v.check_page("follow-changed-elsewhere", live=True)


def test_the_stop_sheet_names_the_waiting_orders_it_holds(browse, stack, lift_halts_after):
    person = _trader(stack, "waiting")
    pid = _portfolio(stack, person, "Waiting book")
    v = browse(person)
    for i, ticker in enumerate(("AAA.US", "BBB.US")):
        made = v.api(
            "POST",
            "/api/orders/drafts",
            data={
                "portfolio_id": pid,
                "ticker": ticker,
                "side": "buy",
                "quantity": 1,
                "reason": "e2e waiting order",
                "retry_key": f"ux-shell-{i}",
            },
        )
        assert made.status == 201, made.text()
    # Stop trading shows once something trades for them (FR-06): a paper follow.
    from tests.e2e.stack import ACTIVE_IDS

    followed = v.api(
        "POST",
        "/api/subscriptions",
        data={"strategy_id": ACTIVE_IDS["AAA.US"], "portfolio_id": pid, "mode": "paper"},
    )
    assert followed.status == 201, followed.text()
    page = _phone(v)
    page.locator("app-session-strip").get_by_role("button", name="Stop trading").click()
    sheet = page.get_by_role("dialog", name="Stop trading")
    expect(sheet).to_contain_text(
        "2 orders waiting for your approval are held and come back when you resume."
    )
    expect(sheet.locator("app-mode-stamp")).to_contain_text("PAPER")
    _shot(page, "shell-kill-sheet-waiting-phone")
    v.check_page("kill-sheet-waiting")
    sheet.get_by_role("button", name="Cancel").click()


def test_a_refused_action_reads_plain_words(browse, stack, lift_halts_after):
    v = browse(stack.admin)
    v.guard.expect_refusal(409, r"/api/halts/kill$", "refused on purpose by the test")
    page = _phone(v)
    page.route(
        "**/api/halts/kill",
        lambda route: route.fulfill(
            status=409,
            content_type="application/problem+json",
            body=(
                '{"title": "Conflict", "status": 409, "code": "order_refused",'
                ' "detail": "refused for portfolio pf_65e4069a9c46 by rule tk_9f8e7d6c5b4a"}'
            ),
        ),
    )
    page.locator("app-session-strip").get_by_role("button", name="Stop trading").click()
    page.get_by_role("dialog", name="Stop trading").get_by_role(
        "button", name="Stop trading"
    ).click()
    toast = page.locator(".toast[role='alert']")
    expect(toast).to_contain_text("This was not done")
    expect(toast).not_to_contain_text("Conflict")
    expect(toast).not_to_contain_text("pf_")
    expect(toast).not_to_contain_text("tk_")
    _shot(page, "shell-refused-toast-phone")


def test_add_person_preselects_trader_with_a_line_per_role(browse, stack):
    v = browse(stack.admin)
    page = _phone(v, "/admin/users")
    expect(page.get_by_role("heading", level=1)).to_have_text("People")
    page.get_by_role("button", name="Add person").click()
    form = page.locator("#add-user")
    expect(form.get_by_role("group", name="Role").get_by_role("radio")).to_have_count(4)
    # An invite link is the default way in (REQ-UX-HELP-8).
    ways = form.get_by_role("group", name="How they get in").get_by_role("radio")
    expect(ways).to_have_count(2)
    expect(ways.first).to_be_checked()
    expect(form.get_by_role("radio", name=re.compile(r"^Trader"))).to_be_checked()
    expect(form).to_contain_text(
        "Viewer: sees everything and runs paper portfolios. No real money."
    )
    expect(form).to_contain_text(
        "Trader: follows strategies and approves orders on their own portfolios."
    )
    expect(form).to_contain_text("Admin: everything, including people and settings.")
    expect(form).to_contain_text(
        "Deputy: can stop all trading while you are away, and nothing else."
    )
    close = page.get_by_role("button", name="Close")
    expect(close).not_to_have_class(re.compile(r"\bbtn-primary\b"))
    expect(page.locator("main .btn-primary")).to_have_count(1)
    _shot(page, "shell-add-person-phone")
    v.check_page("add-person")
