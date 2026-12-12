"""User journeys through the real console against a real ``stonks serve``.

Each test runs on desktop and on a 375px phone (the ``viewport`` fixture).
Run with ``uv run pytest -m e2e tests/e2e`` (see docs/testing.md).
"""

from __future__ import annotations

import re
import secrets

import pyotp
import pytest
from playwright.sync_api import Page, expect

from tests.e2e.conftest import Visit
from tests.e2e.step_up import post_with_fresh_code
from tests.e2e.ticker_field import add_tickers, ticker_field

pytestmark = pytest.mark.e2e


def test_first_sign_in_enrols_totp_then_signs_in_with_a_code(browse, stack, viewport):
    # A new address per run, so the journey can repeat on one stack (--count).
    email = f"new-{viewport}-{secrets.token_hex(4)}@e2e.test"
    person = stack.add_person("trader", email, f"New {viewport.title()}")
    v: Visit = browse()
    page = v.go("/")
    # Signed out, the console opens on the landing page, which takes the
    # password and hands the second factor to /login.
    expect(page).to_have_url(re.compile(r"/landing"))
    wait_for_landing_replay(page)
    v.check_page("landing")

    page.get_by_label("Email").fill(person.email)
    page.get_by_label("Password").fill(person.password)
    page.get_by_role("button", name="Sign in").click()

    # Enrol: read the key shown next to the QR code, as a person typing it would.
    key = page.locator(".secret code")
    expect(key).to_be_visible()
    v.check_page("login-enrol")
    person.totp_secret = re.sub(r"\s+", "", key.inner_text())
    assert len(person.totp_secret) >= 16
    page.get_by_role("textbox", name="Code from the app").fill(person.code())
    page.get_by_role("button", name="Confirm").click()

    # Recovery codes are shown once; Continue waits for the checkbox.
    expect(page.get_by_role("heading", level=1)).to_contain_text(re.compile("recovery", re.I))
    codes = page.locator("app-one-time-secret")
    expect(codes).to_contain_text(re.compile(r"\w{4,}"))
    v.check_page("login-recovery-codes")
    cont = page.get_by_role("button", name="Continue")
    expect(cont).to_be_disabled()
    page.get_by_label("I saved my recovery codes").check()
    cont.click()

    # Alerts on this device: offered only where the browser can do push.
    heading = page.get_by_role("heading", level=1)
    not_now = page.get_by_role("button", name="Not now")
    expect(heading.or_(not_now).first).to_be_visible()
    if not_now.is_visible():
        not_now.click()
    expect(heading).to_have_text("Today")
    # Breadth loads late (@defer on idle). Let it finish before signing out,
    # or its request lands after the session ends and comes back 401.
    breadth = page.locator("app-breadth-card")
    expect(breadth.get_by_role("heading", name="Market breadth")).to_be_visible()
    expect(breadth.locator("app-loading-state")).to_have_count(0)

    sign_out(v)
    expect(page).to_have_url(re.compile(r"/login"))

    page.get_by_label("Email").fill(person.email)
    page.get_by_label("Password").fill(person.password)
    page.get_by_role("button", name="Sign in").click()
    v.check_page("login-verify")
    page.get_by_role("textbox", name="Code").fill(person.code())
    page.get_by_role("button", name="Continue").click()
    expect(page.get_by_role("heading", level=1)).to_have_text("Today")
    assert pyotp.TOTP(person.totp_secret).now()


def test_sign_in_from_the_landing_ticket_through_the_second_factor(browse, stack, viewport):
    """F26, F27: the landing page's ticket takes the password, names the next
    step in words, and hands the code to /login, which lands on Today."""
    person = stack.add_person("trader", f"door-{viewport}@e2e.test", "Door Trader")
    person.totp_secret = pyotp.random_base32()
    enrol(stack, person)
    v: Visit = browse()
    page = v.go("/")
    expect(page).to_have_url(re.compile(r"/landing"))
    ticket = page.locator("section.signin")
    expect(ticket.get_by_role("heading", name="Sign in")).to_be_visible()
    # A sign-in door is neither paper nor live money: no mode stamp on it.
    expect(ticket.locator("app-mode-stamp")).to_have_count(0)
    expect(ticket).to_contain_text("asked for a code from your authenticator app next")

    # The sample tape says what Stonks did at a row when it is read: focus works
    # like hover and a tap, and the row says it is open.
    halt = page.locator(".tape .row.halt .row-main")
    halt.focus()
    expect(halt).to_have_attribute("aria-expanded", "true")
    expect(page.locator(".tape .row.halt .why")).to_contain_text("until a person clears it")

    # Required fields: nothing is sent, both fields say what is missing.
    ticket.get_by_role("button", name="Sign in").click()
    expect(page.get_by_label("Email")).to_have_attribute("aria-invalid", "true")
    expect(page.get_by_label("Password")).to_have_attribute("aria-invalid", "true")
    expect(page).to_have_url(re.compile(r"/landing"))

    # A wrong password is refused on the ticket, in words.
    v.guard.expect_refusal(401, r"/api/auth/login$", "a wrong password is refused")
    page.get_by_label("Email").fill(person.email)
    page.get_by_label("Password").fill("not-the-password")
    ticket.get_by_role("button", name="Sign in").click()
    expect(ticket.get_by_role("alert")).to_be_visible()
    expect(page).to_have_url(re.compile(r"/landing"))
    wait_for_landing_replay(page)
    v.check_page("landing-refused")

    page.get_by_label("Password").fill(person.password)
    ticket.get_by_role("button", name="Sign in").click()
    expect(page).to_have_url(re.compile(r"/login\?.*step=code"))
    code = page.get_by_role("textbox", name="Code")
    expect(code).to_be_visible()
    expect(page.locator("app-mode-stamp")).to_have_count(0)
    v.check_page("login-code-from-landing")
    code.fill(person.code())
    page.get_by_role("button", name="Continue").click()
    expect(page.get_by_role("heading", level=1)).to_have_text("Today")
    expect(page).not_to_have_url(re.compile(r"/(login|landing)"))
    v.check_page("today-after-landing")


#: Old addresses (bookmarks, links in notifications) and where they land now.
MOVED_FOR_ADMINS: tuple[tuple[str, str, str], ...] = (
    ("/dashboard", r"/health$", "Dashboard"),
    ("/leaderboard", r"/strategies\?view=ranked$", "Strategies"),
    ("/paper", r"/strategies\?view=on-trial$", "Strategies"),
    ("/shadow", r"/strategies\?view=on-trial$", "Strategies"),
    ("/go-live", r"/strategies\?view=review$", "Strategies"),
    ("/trades", r"/journal\?tab=costs$", "Journal"),
    ("/tickets", r"/orders/approvals$", "Orders"),
    ("/approvals", r"/orders/approvals$", "Orders"),
    ("/orders/drafts", r"/orders/approvals$", "Orders"),
    ("/settings", r"/profile#display$", "Profile"),
    ("/settings?tab=system", r"/ops/settings$", "System settings"),
    ("/settings?tab=risk", r"/going-live#limits$", "Going live"),
    ("/profile/live/pf_default", r"/going-live\?portfolio=pf_default$", "Going live"),
)
MOVED_FOR_TRADERS: tuple[tuple[str, str, str], ...] = (
    ("/settings", r"/profile#display$", ""),
    ("/leaderboard", r"/strategies\?view=ranked$", "Strategies"),
    ("/trades", r"/journal\?tab=costs$", "Journal"),
    ("/tickets", r"/orders/approvals$", "Orders"),
)


def test_old_addresses_land_on_their_new_pages(browse, stack, viewport):
    """The simpler structure moved pages; every old address still works."""
    from tests.e2e.stack import ACTIVE_IDS

    admin = browse(stack.admin)
    admin.guard.expect_refusal(404, r"/live/account-profile$", "no account profile saved yet")
    for old, lands, title in MOVED_FOR_ADMINS:
        page = admin.go(old)
        expect(page, f"{old} for an admin").to_have_url(re.compile(lands))
        heading = page.get_by_role("heading", level=1)
        expect(heading, f"{old} for an admin").to_have_text(title)
    sid = ACTIVE_IDS["AAA.US"]
    page = admin.go(f"/go-live?strategy={sid}")
    expect(page).to_have_url(re.compile(rf"/strategies/{sid}\?tab=review$"))
    # Model versions moved under Strategies; the old address still opens it.
    page = admin.go("/ops/models")
    expect(page).to_have_url(re.compile(r"/strategies/models$"))
    expect(page.get_by_role("heading", level=1)).to_be_visible()
    admin.check_page("moved-model-versions")

    trader = browse(stack.trader)
    for old, lands, title in MOVED_FOR_TRADERS:
        page = trader.go(old)
        expect(page, f"{old} for a trader").to_have_url(re.compile(lands))
        heading = page.get_by_role("heading", level=1)
        if title:
            expect(heading, f"{old} for a trader").to_have_text(title)
        else:
            expect(heading).to_be_visible()
    # To review is for admins: a trader asking for it gets the All view.
    page = trader.go("/go-live")
    expect(page.get_by_role("heading", level=1)).to_have_text("Strategies")
    expect(page.locator("main")).not_to_contain_text("No access")
    trader.check_page("moved-review-for-a-trader")


def wait_for_landing_replay(page: Page) -> None:
    """Wait until the landing page's sample day has printed to the end.

    The replay runs about 8 s after load (longer on slow frames, its clock
    never jumps more than 0.1 s a frame), and each tape row flashes as it
    prints. The page check waits only 5 s for animations to rest, which the
    replay overran on a busy CI runner. When the day is done the flow layer
    gets ``settled`` and nothing finite moves any more.
    """
    expect(page.locator(".flow")).to_have_class(re.compile(r"\bsettled\b"), timeout=30_000)


def sign_out(v: Visit) -> None:
    """Sign out sits in the account menu behind the avatar (UX-10)."""
    v.page.locator("button[data-account-button]").click()
    v.page.get_by_role("button", name="Sign out").click()


def enrol(stack, person) -> None:
    """Give a seeded person a second factor, as the stack does for the admin."""
    from stonks.security.crypto import SecretBox
    from stonks.store.state import SqliteState

    box = SecretBox.from_env(stack.env)
    sealed = box.seal(person.totp_secret.encode(), aad=f"users.totp_secret:{person.user_id}")
    with SqliteState(stack.data_dir / "state.sqlite") as state:
        state.execute(
            "UPDATE users SET totp_secret_enc = ?, mfa_enrolled_at = '2026-01-01' WHERE id = ?",
            [sealed.token, person.user_id],
        )


def test_trader_home_shows_portfolio_signals_and_strategies(browse, stack, viewport):
    title = f"AAA.US buy signal ({viewport})"
    stack.notify(stack.trader, title, "buy_and_hold wants AAA.US at 20 percent.")
    v = browse(stack.trader)
    page = v.page
    expect(page.get_by_role("heading", name="My portfolio")).to_be_visible()
    expect(page.locator("app-portfolio-card")).to_contain_text("$4,321.00")
    expect(page.locator("app-signals-card")).to_contain_text(title)
    expect(page.get_by_role("heading", name="Strategies I follow")).to_be_visible()
    v.check_page("home-trader")


def test_trader_home_lists_followed_strategies(browse, stack, viewport):
    v = browse(stack.trader)
    card = v.page.locator("app-strategies-card")
    expect(card.locator("app-loading-state")).to_have_count(0)
    expect(card).not_to_contain_text("Coming soon")
    expect(card).not_to_contain_text("Could not load")
    v.guard.assert_clean()


def test_new_trader_home_loads_without_errors(browse, stack, viewport):
    person = stack.add_person("trader", f"empty-{viewport}@e2e.test", "Empty Trader")
    person.totp_secret = pyotp.random_base32()
    enrol(stack, person)
    v = browse(person)
    card = v.page.locator("app-portfolio-card")
    expect(card.locator("app-loading-state")).to_have_count(0)
    v.page.wait_for_load_state("networkidle")
    expect(card).to_contain_text("No portfolio yet")
    expect(card).not_to_contain_text("Could not load", timeout=1_000)
    v.guard.assert_clean()


def test_notification_appears_in_feed_and_is_marked_read(browse, stack, viewport):
    title = f"Order filled ({viewport})"
    nid = stack.notify(stack.trader, title, "Bought 12 CCC.US.")
    v = browse(stack.trader)
    card = v.page.locator("app-signals-card")
    item = card.locator("li", has_text=title)
    expect(item).to_have_class(re.compile("unread"))
    card.get_by_role("button", name="Mark all read").click()
    expect(item).not_to_have_class(re.compile("unread"))
    expect(card.get_by_role("button", name="Mark all read")).to_have_count(0)
    feed = v.api("GET", "/api/notifications?limit=100").json()
    read = {i["id"]: i["read_at"] for i in feed["items"]}
    assert read[nid], "the feed item was not marked read on the server"
    v.check_page("home-signals-read")


def test_build_universe_from_csv_and_view_members(browse, stack, viewport, tmp_path):
    uid = f"e2e_csv_{viewport}"
    csv = tmp_path / "members.csv"
    csv.write_text("ticker\nAAA.US\nBBB.US\nCCC.US\n", encoding="utf-8")
    v = browse(stack.trader)
    page = v.go("/universes")
    expect(page.get_by_role("heading", name="Stored universes")).to_be_visible()
    v.check_page("universes")
    page.get_by_role("button", name="New universe").click()
    # R22: the name comes first and the id is made from it.
    page.get_by_label("Name", exact=True).fill(uid)
    page.get_by_label("A CSV file").check()
    page.get_by_label("CSV file", exact=True).set_input_files(csv)
    v.check_page("universes-new")
    page.get_by_role("button", name="Create universe").click()

    # Creating opens the universe, and a list fills its members at once.
    expect(page.get_by_role("heading", level=1)).to_contain_text(uid)
    expect(page).to_have_url(re.compile(r"/universes/e2e-csv-"))
    main = page.locator("main")
    expect(main).to_contain_text("3 on ", timeout=60_000)
    v.check_page("universe-detail")
    for ticker in ("AAA.US", "BBB.US", "CCC.US"):
        expect(main).to_contain_text(ticker)
    v.check_page("universe-members")

    page = v.go("/universes")
    expect(page.get_by_role("link", name=uid)).to_be_visible()


def test_lab_opens_on_a_simple_test_in_plain_words(browse, stack, viewport):
    v = browse(stack.trader)
    page = v.go("/lab")
    simple = page.locator("#lab-simple")
    expect(simple).to_be_visible()
    # ux-ease flow 4: the defaults in one sentence, every other field under Advanced.
    expect(simple.locator(".defaults")).to_have_text("Quick tests on the last 12 months, daily.")
    # Plain names and summaries, never code docstrings or class names.
    expect(simple).not_to_contain_text(":meth:")
    expect(simple).not_to_contain_text("BuyAndHold")
    # The search sits inline on Buy and hold, with no Change button; Show all
    # opens the rest of the catalog.
    expect(simple.get_by_role("button", name=re.compile(r"^Change strategy"))).to_have_count(0)
    expect(
        simple.get_by_role("searchbox", name=re.compile(r"^Search \d+ strategies"))
    ).to_be_visible()
    simple.get_by_role("button", name=re.compile(r"^Show all \d+ strategies")).click()
    expect(simple.get_by_role("radio", name=re.compile(r"^Moving average trend\b"))).to_be_visible()
    # One button; a missing choice is named in plain words.
    simple.get_by_role("button", name="Test it").click()
    expect(simple).to_contain_text("Enter at least one ticker.")
    v.check_page("lab-simple-test")


def test_lab_run_with_quick_preset_shows_results(browse, stack, viewport):
    v = browse(stack.trader)
    page = v.go("/lab")
    page.locator("#lab-view-advanced").click()
    page.get_by_role("tab", name="Lab run").click()
    form = page.locator("#lab-panel-lab_run")
    expect(form).to_be_visible()
    # The picker shows six strategies first; open the rest when it offers to.
    more = form.get_by_role("button", name=re.compile(r"^Show all \d+ strategies"))
    if more.count():
        more.click()
    form.get_by_role("radio", name=re.compile(r"^Momentum\b")).check()
    add_tickers(page.locator("#lr-tickers-input"), ["AAA.US", "BBB.US", "CCC.US"])
    start = stack.market_end.replace(year=stack.market_end.year - 1)
    page.locator("#lr-start").fill(start.isoformat())
    page.locator("#lr-end").fill(stack.market_end.isoformat())
    form.get_by_role("radio", name=re.compile("^Quick")).check()
    v.check_page("lab-run-form")
    # A plain lab run starts at once: no confirm for research (UX-29).
    page.get_by_role("button", name="Start lab run").click()

    result = page.locator("section", has=page.get_by_role("heading", name="Result"))
    expect(result).to_contain_text(re.compile("pass|fail", re.I), timeout=180_000)
    # The verdict in words, said once (R06), and "trial" only means On trial (R04).
    expect(result).to_contain_text(re.compile("Held up\\.|Did not hold up\\."))
    expect(result.locator(".plain-verdict")).to_have_count(1)
    expect(result).not_to_contain_text(re.compile(r"\btrials?\b", re.I))
    v.check_page("lab-run-result")


def test_promote_gate_refuses_then_admin_overrides_and_trader_is_refused(browse, stack, viewport):
    from tests.e2e.stack import SHADOW_IDS

    sid = SHADOW_IDS[viewport]
    promote_url = rf"/api/strategies/{sid}/promote$"

    # A strategy that has not passed the go-live check offers no Approve
    # (UX-23). It opens on a plain verdict (F33). On the Review tab a trader
    # sees why they cannot change its status, and the server refuses the call
    # anyway.
    trader = browse(stack.trader)
    trader.guard.expect_refusal(403, promote_url, "traders cannot promote")
    page = trader.go(f"/strategies/{sid}")
    # The page names it in words, never by its id (NAMES).
    name = trader.api("GET", f"/api/strategies/{sid}").json()["name"]
    assert name and name != sid
    expect(page.get_by_role("heading", level=1)).to_have_text(name)
    expect(page.locator("app-strategy-verdict")).to_be_visible()
    expect(page.get_by_role("button", name="Approve", exact=True)).to_have_count(0)
    expect(page.get_by_role("button", name="Override…")).to_have_count(0)
    page.locator("app-page-tabs").get_by_role("tab", name="Review", exact=True).click()
    expect(page.get_by_role("button", name="Retire", exact=True)).to_be_disabled()
    expect(page.locator("app-permission-note").first).to_be_visible()
    refused = trader.api("POST", f"/api/strategies/{sid}/promote", data={"reason": "trader tries"})
    assert refused.status == 403
    status = trader.api("GET", f"/api/strategies/{sid}").json()["status"]
    assert status == "shadow"

    admin = browse(stack.admin)
    page = admin.go(f"/strategies/{sid}")
    admin.check_page("strategy-detail")
    # An admin gets "Override…", which asks for the override straight away,
    # on the approval ticket with the failed check. On paper money its words
    # say so and its button is not red (B2).
    expect(page.get_by_role("button", name="Approve", exact=True)).to_have_count(0)
    page.get_by_role("button", name="Override…").click()
    dialog = page.locator("dialog[open]")
    expect(dialog).to_contain_text("without passing the check")
    expect(dialog.locator("app-mode-stamp")).to_contain_text("PAPER")
    expect(dialog).to_contain_text("No real money moves")
    expect(dialog).not_to_contain_text("real orders")

    override = page.get_by_role("button", name="Override and approve")
    expect(override).to_be_visible()
    expect(override).not_to_have_class(re.compile(r"\bbtn-danger\b"))
    admin.check_page("strategy-promote-override")
    dialog = page.locator("dialog[open]")
    fill_status_dialog(dialog, "override", "Seeded e2e strategy, override recorded on purpose.")
    # The page always shows the status ladder, "Approved" step included, so
    # wait for the promote call itself before reading the audit trail.
    # STRAT3: approving needs a fresh second factor; a stale one asks for it.
    post_with_fresh_code(admin, stack.admin, override.click, promote_url)
    status = admin.api("GET", f"/api/strategies/{sid}").json()["status"]
    assert status == "active"
    history = admin.api("GET", f"/api/strategies/{sid}/history").json()
    rows = history if isinstance(history, list) else history["items"]
    assert any(r.get("override") and r.get("to_status") == "active" for r in rows), rows


def stack_cash() -> float:
    from tests.e2e.stack import TRADER_CASH

    return TRADER_CASH


def fill_status_dialog(dialog, typed: str, reason: str) -> None:
    """The status-change dialog: a reason and, when asked, a typed word."""
    reason_box = dialog.locator("textarea[id$='-reason'], input[id$='-reason']")
    typed_box = dialog.locator("input[id$='-typed']")
    expect(reason_box.or_(typed_box).first).to_be_visible()
    if reason_box.count():
        reason_box.fill(reason)
    if typed_box.count():
        typed_box.fill(typed)


def run_real_tick(v: Visit, as_of: str, ticker: str) -> None:
    page = v.go("/orders/ticks")
    page.get_by_label("Dry run").uncheck()
    page.get_by_label("As of").fill(as_of)
    add_tickers(ticker_field(page), [ticker])
    page.get_by_role("button", name="Start paper run", exact=True).click()
    dialog = page.get_by_role("dialog", name="Trading run ticket")
    # F79: a paper run is one click on its PAPER ticket, nothing typed.
    expect(dialog.get_by_role("textbox")).to_have_count(0)
    dialog.get_by_role("button", name="Start paper run").click()


def tick_result(v: Visit):
    result = v.page.locator(".result")
    expect(result).to_contain_text("Orders", timeout=90_000)
    return result


def test_paper_tick_places_orders_and_fills(browse, stack, viewport):
    """P21: a paper book fills like a backtest. The tick decides at the close
    and leaves the order working; the next session's tick fills it at the
    open (docs/operations.md, "How paper books fill")."""
    ticker = {"desktop": "AAA.US", "phone": "BBB.US"}[viewport]
    decide_on = stack.next_tick_date().isoformat()
    fill_on = stack.next_tick_date().isoformat()
    v = browse(stack.admin)
    run_real_tick(v, decide_on, ticker)
    result = tick_result(v)
    expect(result.locator("dd").nth(0)).to_have_text("1")
    expect(result.locator("dd").nth(1)).to_have_text("0")
    v.check_page("tick-result")
    expect(v.page.locator("app-session-strip .strip")).to_have_attribute("data-tone", "calm")

    page = v.go("/orders")
    working = page.locator("main tr", has_text=ticker).first
    expect(working).to_contain_text("Working")
    v.check_page("orders")

    # The next session's tick fills the working order at that day's open.
    run_real_tick(v, fill_on, ticker)
    result = tick_result(v)
    expect(result.locator("dd").nth(1)).to_have_text("1")

    page = v.go("/orders/fills")
    expect(page.locator("main")).to_contain_text(ticker)
    v.check_page("fills")


def wait_until_second_factor_is_stale(v: Visit) -> None:
    for _ in range(40):
        if not v.api("GET", "/api/auth/me").json().get("mfa_fresh"):
            return
        v.page.wait_for_timeout(1_000)
    raise AssertionError("the second factor stayed fresh")


@pytest.fixture
def lift_halts_after(stack):
    """A failed kill switch journey must not leave trading halted for the rest."""
    yield
    from datetime import UTC, datetime

    from stonks.store.state import SqliteState

    with SqliteState(stack.data_dir / "state.sqlite") as state:
        state.execute(
            "UPDATE risk_halts SET cleared_at = ?, cleared_by = 'test:e2e',"
            " clear_reason = 'e2e cleanup' WHERE cleared_at IS NULL",
            [datetime.now(UTC).isoformat()],
        )


def test_kill_switch_blocks_orders_until_resumed(browse, stack, viewport, lift_halts_after):
    v = browse(stack.admin)
    page = v.go("/ops/halts")
    v.check_page("halts")
    # M7: the Halts page opens the same Stop trading sheet as the strip.
    page.get_by_role("button", name="Stop trading…").click()
    sheet = page.get_by_role("dialog", name="Stop trading")
    # PO-13: no ticket lines, only the PAPER or LIVE stamp next to the button.
    expect(sheet.locator("app-mode-stamp")).to_be_visible()
    sheet.get_by_role("radio", name="Every portfolio, for every trader").check()
    sheet.get_by_label("Reason").fill(f"e2e kill switch drill ({viewport})")
    sheet.get_by_role("button", name="Stop trading").click()
    strip = page.locator("app-session-strip .strip")
    expect(strip).not_to_have_attribute("data-tone", "calm")
    # Below 640px the halt folds into the rail: a status line, no separate band.
    if v.phone:
        expect(strip.locator(".halt-line")).to_contain_text("Trading stopped for every portfolio.")
    else:
        expect(page.get_by_role("region", name="Trading halted")).to_be_visible()
    v.check_page("halts-engaged")

    run_real_tick(v, stack.next_tick_date().isoformat(), "CCC.US")
    expect(tick_result(v).locator("dd").first).to_have_text("0")

    # Let the sign-in code go stale: only real money asks for a fresh one.
    wait_until_second_factor_is_stale(v)
    listed = v.api("GET", "/api/halts").json()
    rows = listed if isinstance(listed, list) else listed["items"]
    kill = next(h for h in rows if h["kind"] == "kill" and h["scope"] == "global")
    page = v.go("/ops/halts")
    page.get_by_role("button", name=re.compile("^Resume")).first.click()
    dialog = page.locator("dialog[open]")
    expect(dialog).to_contain_text("Resume trading?")
    if not kill.get("real_money"):
        # PORT3: paper only, so resuming is one tap: no typed phrase, the
        # reason filled in, and no fresh code even when the last one is stale.
        expect(dialog.locator("#resume-typed")).to_have_count(0)
        expect(dialog.locator("#resume-reason")).to_have_count(0)
        expect(dialog.locator("#resume-code")).to_have_count(0)
        v.check_page("halts-resume-ticket")
        dialog.get_by_role("button", name="Resume trading").click()
    else:
        # A live book elsewhere on this stack: the global switch is real money,
        # so the reason, the typed words and the code sit inside the ticket (F138).
        expect(dialog.locator(".checks li").first).to_be_visible()
        override = dialog.locator("#resume-override")
        if override.count():
            override.check()
        dialog.locator("#resume-reason").fill("e2e drill over")
        dialog.locator("#resume-typed").fill("RESUME TRADING")
        code = dialog.get_by_label("Code from your authenticator app")
        expect(code).to_be_visible()
        v.check_page("halts-resume-ticket")
        code.fill(stack.admin.code())
    expect(page.locator("main")).to_contain_text("Trading is not halted")
    expect(page.locator("app-session-strip .strip")).to_have_attribute("data-tone", "calm")


def test_stop_trading_from_the_strip_halts_the_picked_portfolio(
    browse, stack, viewport, lift_halts_after
):
    """UX-01: from any page, one tap on Stop trading opens the kill sheet,
    preset to the portfolio on screen, and the strip turns red at once.

    FR-06: the control shows only once the trader has something that trades,
    so this trader starts with a portfolio and no follow, then follows on Paper."""
    from tests.e2e.stack import ACTIVE_IDS

    person = stack.add_person("trader", f"strip-{viewport}@e2e.test", "Strip Trader")
    person.totp_secret = pyotp.random_base32()
    enrol(stack, person)
    v = browse(person)
    book = f"Strip book {viewport}"
    made = v.api("POST", "/api/portfolios", data={"name": book, "initial_cash": 100_000})
    assert made.status == 201, made.text()
    portfolio_id = made.json()["id"]
    page = v.go("/strategies")
    strip = page.locator("app-session-strip .strip")
    stop = strip.get_by_role("button", name="Stop trading")
    expect(page.get_by_role("heading", level=1)).to_be_visible()
    expect(stop).to_have_count(0)

    followed = v.api(
        "POST",
        "/api/subscriptions",
        data={"strategy_id": ACTIVE_IDS["AAA.US"], "portfolio_id": portfolio_id, "mode": "paper"},
    )
    assert followed.status == 201, followed.text()
    page = v.go("/strategies")
    strip = page.locator("app-session-strip .strip")
    stop = strip.get_by_role("button", name="Stop trading")
    expect(stop).to_be_visible()
    if v.phone:
        box = stop.bounding_box()
        assert box and box["height"] >= 44, box
    stop.click()

    sheet = page.get_by_role("dialog", name="Stop trading")
    expect(sheet).to_be_visible()
    # PO-13: a trader with one portfolio gets no scope choice, it is theirs.
    expect(sheet.get_by_role("group", name="Stop for")).to_have_count(0)
    expect(sheet.get_by_role("radio", name="All new orders")).to_be_checked()
    expect(sheet.locator("app-mode-stamp")).to_contain_text("PAPER")
    v.check_page("kill-sheet")
    sheet.get_by_label("Reason").fill(f"e2e stop from the strip ({viewport})")
    sheet.get_by_role("button", name="Stop trading").click()

    expect(strip).to_have_attribute("data-tone", "kill")
    # Below 640px the halt folds into the rail: a status line and Resume where Stop was.
    halted = strip if v.phone else page.get_by_role("region", name="Trading halted")
    expect(strip.locator(".halt-line") if v.phone else halted).to_contain_text(book)
    # A trader resumes from the strip itself: the Halts page is an admin page (F11).
    expect(halted.get_by_role("button", name="Resume")).to_be_visible()
    expect(strip.locator('a[href="/ops/halts"]')).to_have_count(0)
    v.check_page("kill-strip")

    halts = v.api("GET", "/api/halts").json()
    rows = halts if isinstance(halts, list) else halts["items"]
    mine = [h for h in rows if h.get("reason") == f"e2e stop from the strip ({viewport})"]
    assert len(mine) == 1, rows
    assert mine[0]["scope"] == "portfolio"
    assert mine[0]["portfolio_id"] == portfolio_id


def test_admin_backs_up_now_and_lists_backups(browse, stack, viewport):
    v = browse(stack.admin)
    page = v.go("/ops/schedule")
    v.check_page("schedule")
    page.get_by_role("button", name="Back up now").click()
    page.locator("dialog[open]").get_by_role("button", name="Back up now").click()
    backups = page.locator("section", has=page.get_by_role("heading", name="Backups"))
    # R17: job pills read in words ("Done"), and the new backup is listed.
    expect(backups).to_contain_text("Done", timeout=120_000)
    # The file name sits in the backup's row detail.
    backups.locator("tbody .row-toggle").first.click()
    expect(backups).to_contain_text(re.compile(r"stonks-\d{8}T\d{6}Z"))
    v.check_page("schedule-backups")


def test_trader_cannot_see_the_admins_portfolio(browse, stack, viewport):
    from stonks.accounts.models import DEFAULT_PORTFOLIO_ID as admin_pf

    admin = browse(stack.admin)
    assert admin.api("GET", f"/api/portfolio?portfolio_id={admin_pf}").ok

    v = browse(stack.trader)
    v.guard.expect_refusal(404, r"/api/(portfolio|pnl)", "another person's portfolio")
    assert v.api("GET", f"/api/portfolio?portfolio_id={admin_pf}").status == 404
    assert v.api("GET", "/api/portfolio").json()["cash"] == pytest.approx(stack_cash())

    # The admin's tick bought AAA.US and BBB.US; none of it shows to the trader.
    # The Dashboard is an admin page: the trader gets the one No access page.
    page = v.go(f"/dashboard?portfolio_id={admin_pf}")
    expect(page.get_by_role("heading", level=1)).to_have_text("No access")
    v.check_page("dashboard-trader")
    page = v.go("/orders")
    expect(page.locator("main")).to_contain_text("No orders yet")
    v.check_page("orders-trader")
    page = v.go("/")
    expect(page.locator("app-portfolio-card")).to_contain_text("$4,321.00")
