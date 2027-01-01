"""Account journeys in the redesigned console: Profile (security, tokens,
display), the alert settings, and Help's task cards.

Each journey runs on desktop and on a phone (the ``viewport`` fixture) with
its own person, so a changed password or new recovery codes never reach the
seeded trader the other journeys sign in as.

The helpers at the top (signing in, answering the step-up prompt) are shared
with ``test_journeys_admin.py`` and ``test_journeys_portfolio.py``.
"""

from __future__ import annotations

import re
from collections.abc import Callable

import pyotp
import pytest
from playwright.sync_api import Locator, Page, expect

from tests.e2e.conftest import Visit
from tests.e2e.stack import PASSWORD, Person, Stack
from tests.e2e.test_journeys import enrol

pytestmark = pytest.mark.e2e

#: A stale second factor comes back as 403 ``step_up_required`` on these;
#: the console then asks for a code and sends the request again.
STEP_UP_PATHS = (
    r"/api/auth/(password|recovery-codes|access/end|sessions/sign-out-others)$",
    r"/api/auth/users(/[^/]+)?(/[a-z-]+)?$",
    r"/api/settings/system/[^/]+$",
    r"/api/halts/\d+/resume$",
)


# ---- shared helpers -----------------------------------------------------------


def fresh_person(stack: Stack, role: str, email: str, name: str) -> Person:
    """A person of their own with a second factor, so a journey may change
    their password or codes without touching anyone else's sign-in."""
    person = stack.add_person(role, email, name)
    person.totp_secret = pyotp.random_base32()
    enrol(stack, person)
    return person


def sign_in(browse: Callable[..., Visit], person: Person) -> Visit:
    """Password, then a fresh code, landing on the first page after sign-in
    (Today). Written here rather than through ``browse(person)`` so the
    journey does not depend on the home page's greeting."""
    v = browse()
    sign_in_as(v, person)
    return v


def sign_in_as(v: Visit, person: Person, password: str | None = None) -> None:
    page = v.go("/login")
    page.get_by_label("Email").fill(person.email)
    page.get_by_label("Password").fill(password or person.password)
    page.get_by_role("button", name="Sign in").click()
    page.get_by_role("textbox", name="Code").fill(person.code())
    page.get_by_role("button", name="Continue").click()
    expect(page).not_to_have_url(re.compile(r"/(login|landing)"))
    expect(page.get_by_role("heading", level=1)).to_be_visible()
    v.person = person


def allow_step_up(v: Visit) -> None:
    """The 403 a stale second factor gets is part of the journey, not a fault."""
    for path in STEP_UP_PATHS:
        v.guard.expect_refusal(403, path, "a stale code asks for a fresh one")


def step_up_dialog(page: Page) -> Locator:
    return page.get_by_role("dialog", name="Confirm it is you")


def answer_step_up_if_asked(v: Visit, person: Person, done: Locator) -> None:
    """Wait for ``done``; if the console asks for a fresh code first (the
    sign-in code goes stale after 15 s on the e2e stack), give it one."""
    dialog = step_up_dialog(v.page)
    expect(done.or_(dialog).first).to_be_visible(timeout=30_000)
    if dialog.is_visible():
        dialog.get_by_label("Code from your authenticator app").fill(person.code())
        dialog.get_by_role("button", name="Confirm").click()
        expect(dialog).to_be_hidden()
    expect(done.first).to_be_visible(timeout=30_000)


def wait_until_code_is_stale(v: Visit) -> None:
    """The next sensitive action then has to ask for a fresh code."""
    for _ in range(40):
        if not v.api("GET", "/api/auth/me").json().get("mfa_fresh"):
            return
        v.page.wait_for_timeout(1_000)
    raise AssertionError("the second factor stayed fresh")


def toast(page: Page, text: str | re.Pattern[str]) -> Locator:
    return page.locator(".toast", has_text=text)


# ---- Profile: security ----------------------------------------------------------


def test_profile_changes_the_password_and_makes_recovery_codes_after_a_fresh_code(
    browse, stack, viewport
):
    person = fresh_person(stack, "trader", f"acct-{viewport}@e2e.test", f"Acct {viewport.title()}")
    v = sign_in(browse, person)
    allow_step_up(v)
    page = v.go("/profile")
    expect(page.get_by_role("heading", level=1)).to_have_text("Profile")
    v.check_page("profile")

    # The password form opens from a secondary button, and checks itself first.
    security = page.locator("#security")
    security.get_by_role("button", name="Change password…").click()
    form = page.locator("#password-form")
    form.get_by_role("button", name="Change password").click()
    expect(form).to_contain_text("Enter your current password.")
    expect(form).to_contain_text(re.compile(r"Use at least \d+ characters\."))
    new_password = f"a much longer {viewport} phrase for e2e"
    form.get_by_label("Current password").fill(person.password)
    form.get_by_label("New password", exact=True).fill(new_password)
    form.get_by_label("New password again").fill(new_password + "!")
    form.get_by_role("button", name="Change password").click()
    expect(form).to_contain_text("The two passwords differ.")
    form.get_by_label("New password again").fill(new_password)
    v.check_page("profile-password-form")
    form.get_by_role("button", name="Change password").click()
    answer_step_up_if_asked(v, person, toast(page, "Password changed"))
    person.password = new_password

    # Recovery codes: let the sign-in code go stale, so the console must ask.
    wait_until_code_is_stale(v)
    security.get_by_role("button", name="Make new codes").click()
    page.get_by_role("dialog", name="Make new recovery codes?").get_by_role(
        "button", name="Make new codes"
    ).click()
    dialog = step_up_dialog(page)
    expect(dialog).to_be_visible()
    code = dialog.get_by_label("Code from your authenticator app")
    expect(code).to_be_focused()
    v.check_page("profile-step-up")
    # REQ-ACCT-UX-10: Esc cancels, nothing is made, and focus goes back to the
    # button that asked, although it was busy while the prompt was open.
    page.keyboard.press("Escape")
    expect(dialog).to_be_hidden()
    expect(security.get_by_role("button", name="Make new codes")).to_be_focused()
    expect(security.locator("app-one-time-secret")).to_have_count(0)
    page.keyboard.press("Enter")
    page.get_by_role("dialog", name="Make new recovery codes?").get_by_role(
        "button", name="Make new codes"
    ).click()
    expect(dialog).to_be_visible()
    # A wrong code keeps the prompt open with the reason.
    v.guard.expect_refusal(401, r"/api/auth/mfa/verify$", "a wrong code is refused")
    dialog.get_by_label("Code from your authenticator app").fill("000000")
    dialog.get_by_role("button", name="Confirm").click()
    expect(dialog.get_by_role("alert")).to_be_visible()
    expect(code).to_be_focused()
    dialog.get_by_label("Code from your authenticator app").fill(person.code())
    dialog.get_by_role("button", name="Confirm").click()
    expect(dialog).to_be_hidden()
    codes = security.locator("app-one-time-secret")
    expect(codes).to_contain_text(re.compile(r"\w{4,}"))
    expect(security).to_contain_text("Shown once.")

    # The new password signs in; the old one no longer does.
    v2 = browse()
    v2.guard.expect_refusal(401, r"/api/auth/login$", "the old password is refused")
    page2 = v2.go("/login")
    page2.get_by_label("Email").fill(person.email)
    page2.get_by_label("Password").fill(PASSWORD)
    page2.get_by_role("button", name="Sign in").click()
    expect(page2.get_by_role("alert")).to_be_visible()
    sign_in_as(v2, person)


def _virtual_phone(v: Visit) -> None:
    """A virtual authenticator in this page, like a phone with a
    fingerprint reader that always says yes (Chromium's WebAuthn domain)."""
    cdp = v.context.new_cdp_session(v.page)
    cdp.send("WebAuthn.enable")
    cdp.send(
        "WebAuthn.addVirtualAuthenticator",
        {
            "options": {
                "protocol": "ctap2",
                "transport": "internal",
                "hasResidentKey": True,
                "hasUserVerification": True,
                "isUserVerified": True,
                "automaticPresenceSimulation": True,
            }
        },
    )


def test_passkey_sign_in(browse, stack, viewport):
    """REQ-ACCT-MFA-9, REQ-UX-PHONE-11: add a passkey on Profile, then sign
    in with the password and the fingerprint instead of a code. Passkeys
    need a host name, so this journey uses localhost, not 127.0.0.1."""
    person = fresh_person(stack, "trader", f"passkey-{viewport}@e2e.test", "Pia Passkey")
    v = browse()
    v.guard.expect_refusal(403, r"/api/auth/passkeys(/options)?$", "a stale code asks again")
    _virtual_phone(v)
    site = stack.base_url.replace("127.0.0.1", "localhost")
    page = v.page
    page.goto(site + "/login")
    page.get_by_label("Email").fill(person.email)
    page.get_by_label("Password").fill(person.password)
    page.get_by_role("button", name="Sign in").click()
    expect(page.get_by_role("button", name="Use passkey or fingerprint")).to_have_count(0)
    page.get_by_role("textbox", name="Code").fill(person.code())
    page.get_by_role("button", name="Continue").click()
    expect(page).not_to_have_url(re.compile(r"/(login|landing)"))

    page.goto(site + "/profile")
    security = page.locator("#security")
    expect(security.get_by_role("heading", name="Passkeys and fingerprint")).to_be_visible()
    security.get_by_label("Name for this device").fill(f"Pia's {viewport}")
    security.get_by_role("button", name="Add a passkey").click()
    answer_step_up_if_asked(v, person, toast(page, "Passkey"))
    expect(security.get_by_role("list", name="Your passkeys")).to_contain_text(f"Pia's {viewport}")
    v.check_page("profile-passkeys")

    # A new sign-in: the password, then the fingerprint, no code typed.
    # Leave the page first: it still polls, and a poll without its cookies is a 401.
    page.goto("about:blank")
    v.context.clear_cookies()
    page.goto(site + "/login")
    page.get_by_label("Email").fill(person.email)
    page.get_by_label("Password").fill(person.password)
    page.get_by_role("button", name="Sign in").click()
    page.get_by_role("button", name="Use passkey or fingerprint").click()
    expect(page).not_to_have_url(re.compile(r"/(login|landing)"))
    expect(page.get_by_role("heading", level=1)).to_be_visible()


def test_profile_creates_and_revokes_an_api_token(browse, stack, viewport):
    """Create, copy once and revoke, on desktop and on a phone with 44 px
    targets throughout (REQ-API-MOB-2)."""
    person = fresh_person(stack, "trader", f"tok-{viewport}@e2e.test", "Toki Token")
    v = sign_in(browse, person)
    page = v.go("/profile#tokens")
    page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    tokens = page.locator("#tokens")
    expect(tokens).to_contain_text("No API tokens")
    tokens.get_by_role("button", name="New token…").click()
    form = page.locator("#token-form")
    # Read and Trade up front, the rest under More permissions (F44).
    expect(form.get_by_role("group", name="What it may do")).to_contain_text("Read")
    name = f"e2e script {viewport}"
    form.get_by_label("Name").fill(name)
    v.check_page("profile-token-form")
    v.check_touch_targets("profile-token-form")
    form.get_by_role("button", name="Create token").click()
    secret = tokens.locator("app-one-time-secret")
    expect(secret).to_be_visible()
    row = tokens.get_by_role("list", name="Your tokens").locator("li", has_text=name)
    expect(row).to_be_visible()
    v.check_touch_targets("profile-token-created")

    # Copy once: the token lands on the clipboard and the button says so.
    secret.get_by_role("button", name="Copy").click()
    expect(secret.get_by_role("button", name="Copied")).to_be_visible()
    copied = page.evaluate("() => navigator.clipboard.readText()")
    assert copied.strip(), "the clipboard holds no token"

    row.get_by_role("button", name=f"Revoke {name}").click()
    page.get_by_role("dialog").get_by_role("button", name="Revoke token").click()
    expect(
        tokens.get_by_role("list", name="Your tokens").locator("li", has_text=name)
    ).to_have_count(0)
    listed = v.api("GET", "/api/auth/tokens").json()
    rows = listed if isinstance(listed, list) else listed["items"]
    assert all(t["name"] != name or t.get("revoked_at") for t in rows), rows


def test_profile_lists_signed_in_devices_and_signs_out_everywhere_else(browse, stack, viewport):
    """REQ-UX-SEC-3: a second browser shows in the list and Sign out
    everywhere else ends it; REQ-ACCT-AUTH-15: the sign-in reached the feed."""
    person = fresh_person(stack, "trader", f"dev-{viewport}@e2e.test", "Devi Device")
    v = sign_in(browse, person)
    allow_step_up(v)
    other = sign_in(browse, person)
    # Its background reads fail once it is signed out.
    other.guard.expect_refusal(401, r"/api/", "the other browser was signed out")
    page = v.go("/profile#sessions")
    devices = page.locator("#sessions")
    listed = devices.get_by_role("list", name="Signed-in devices").locator("li")
    expect(listed).to_have_count(2)
    expect(devices).to_contain_text("This device")
    v.check_page("profile-devices")
    devices.get_by_role("button", name="Sign out everywhere else").click()
    page.get_by_role("dialog").get_by_role("button", name="Sign out everywhere else").click()
    # REQ-ACCT-SESS-8: ending sessions wants a fresh code.
    answer_step_up_if_asked(v, person, toast(page, "1 browser signed out"))
    expect(listed).to_have_count(1)
    # REQ-ACCT-AUD-4: the security history under the list shows this sign-in.
    history = devices.get_by_role("list", name="Security history")
    expect(history).to_contain_text("Signed in with a code")
    assert other.api("GET", "/api/auth/me").status == 401
    feed = v.api("GET", "/api/alerts").json()
    items = feed if isinstance(feed, list) else feed["items"]
    assert any(a["title"] == "Your other sessions were signed out" for a in items), items


# ---- Profile: display -------------------------------------------------------------


def test_display_settings_on_profile_change_theme_dates_and_hide_amounts(browse, stack, viewport):
    v = sign_in(browse, stack.trader)
    # A trader's old Settings address lands on Profile, which holds Display now (F24).
    page = v.go("/settings")
    expect(page).to_have_url(re.compile(r"/profile"))
    page = v.go("/profile#display")
    display = page.locator("#display")
    expect(display.get_by_role("heading", name="Display")).to_be_visible()

    theme = display.get_by_role("radiogroup", name="Theme")
    theme.get_by_role("radio", name="Dark").click()
    expect(theme.get_by_role("radio", name="Dark")).to_have_attribute("aria-checked", "true")
    expect(page.locator("html")).to_have_attribute("data-theme", "dark")
    v.check_page("profile-display-dark")

    display.get_by_role("radio", name="2026-09-26").check()
    expect(display.locator("#pref-sample")).to_contain_text(re.compile(r"\d{4}-\d{2}-\d{2}"))
    hide = display.get_by_label("Hide money amounts on this device")
    hide.check()

    # Per-browser choices: they hold after a reload.
    page.reload()
    display = page.locator("#display")
    expect(page.locator("html")).to_have_attribute("data-theme", "dark")
    expect(display.get_by_label("Hide money amounts on this device")).to_be_checked()
    expect(display.get_by_role("radio", name="2026-09-26")).to_be_checked()

    # Back to how the trader had it, for the other journeys in this browser.
    display.get_by_label("Hide money amounts on this device").uncheck()
    display.get_by_role("radiogroup", name="Theme").get_by_role("radio", name="System").click()
    expect(page.locator("html")).not_to_have_attribute("data-theme", "dark")
    v.check_page("profile-display")


# ---- Notifications -----------------------------------------------------------------


def test_alert_settings_save_a_route_and_quiet_hours(browse, stack, viewport):
    person = fresh_person(stack, "trader", f"alerts-{viewport}@e2e.test", "Al Erts")
    v = sign_in(browse, person)
    page = v.go("/notifications/settings")
    expect(page.get_by_role("heading", level=1)).to_have_text("Alert settings")
    v.check_page("alert-settings")

    # Which alerts go where: one switch, kept by the server.
    matrix = page.locator("section", has=page.get_by_role("heading", name="Which alerts go where"))
    box = matrix.get_by_role("checkbox").first
    expect(box).to_be_enabled()
    name = box.evaluate("el => el.closest('label').innerText.trim()")
    was = box.is_checked()
    box.click()
    expect(box).to_be_checked(checked=not was)
    page.wait_for_load_state("networkidle")
    page.reload()
    again = page.get_by_role("checkbox", name=name, exact=True)
    expect(again).to_be_checked(checked=not was)

    # Quiet hours: both times or none.
    quiet = page.locator("section", has=page.get_by_role("heading", name="Quiet hours"))
    quiet.get_by_label(re.compile(r"^From")).fill("")
    quiet.get_by_role("button", name="Save quiet hours").click()
    expect(quiet.get_by_role("alert")).to_have_text("Pick both times, or turn quiet hours off.")
    quiet.get_by_label(re.compile(r"^From")).fill("22:00")
    quiet.get_by_label(re.compile(r"^Until")).fill("07:00")
    quiet.get_by_role("button", name="Save quiet hours").click()
    expect(toast(page, "Quiet from 22:00 until 07:00.")).to_be_visible()
    v.check_page("alert-settings-quiet")

    # Nothing outside the Inbox can send here, so there is nothing to test
    # (REQ-NOTIF-PREF-16).
    expect(page.get_by_test_id("outside-channels")).to_be_visible()
    expect(page.get_by_role("button", name="Send a test notification")).to_have_count(0)


def test_the_bell_menu_pauses_and_resumes_alerts(browse, stack, viewport):
    person = fresh_person(stack, "trader", f"bell-{viewport}@e2e.test", "Bel Pause")
    v = sign_in(browse, person)
    page = v.go("/notifications/price-alerts")
    bell = page.locator("[data-bell-button]")
    bell.click()
    menu = page.get_by_role("dialog", name="Notifications")
    expect(menu).to_be_visible()
    v.check_page("bell-menu")
    box = menu.bounding_box()
    assert box and box["x"] >= 0 and box["x"] + box["width"] <= page.viewport_size["width"]
    # Two taps: the bell, then how long. The menu closes and focus goes back.
    menu.get_by_role("button", name="For 1 hour").click()
    expect(menu).to_have_count(0)
    expect(bell).to_be_focused()
    bell.click()
    expect(menu.get_by_text(re.compile("^Alerts are paused until"))).to_be_visible()
    menu.get_by_role("button", name="Resume alerts now").click()
    expect(menu).to_have_count(0)
    bell.click()
    expect(menu.get_by_role("button", name="For 1 hour")).to_be_visible()
    page.keyboard.press("Escape")
    expect(menu).to_have_count(0)
    bell.click()
    menu.get_by_role("link", name="See all notifications").click()
    expect(page).to_have_url(re.compile(r"/notifications$"))


# ---- Help --------------------------------------------------------------------------


@pytest.mark.parametrize("who", ["admin", "trader"])
def test_help_task_cards_open_the_page_that_does_the_task(browse, stack, viewport, who):
    person = stack.admin if who == "admin" else stack.trader
    v = sign_in(browse, person)
    page = v.go("/help/glossary")
    tasks = page.locator("section", has=page.get_by_role("heading", name="How do I"))
    expect(tasks.locator("li.task")).to_have_count(9)
    expect(page.get_by_role("heading", name="Words and figures")).to_be_visible()
    v.check_page(f"help-{who}")

    cards = [
        ("Stop trading at once", "Open Stop and resume", r"/ops/halts$"),
        ("Know what to do when something stops", "Open the steps", r"/help/runbooks$"),
        ("Approve or reject a trade", "Open Approvals", r"/orders/approvals"),
        ("Follow a strategy", "Open Strategies", r"/strategies$"),
        ("Trade with real money", "Open Going live", r"/going-live"),
        ("Get alerts on my phone", "Set up alerts", r"/notifications/settings$"),
    ]
    for question, action, url in cards:
        page = v.go("/help/glossary")
        card = page.locator("li.task", has=page.get_by_role("heading", name=question))
        card.get_by_role("link", name=action).click()
        expect(page).to_have_url(re.compile(url))
        expect(page.get_by_role("heading", level=1)).to_be_visible()
        expect(page.get_by_role("heading", level=1)).not_to_have_text("No access")

    # REQ-UX-HELP-4: a task opens its own page of steps, which leads on to the console.
    page = v.go("/help/glossary")
    card = page.locator("li.task", has=page.get_by_role("heading", name="Test an idea"))
    card.get_by_role("link", name="Read the steps").click()
    expect(page).to_have_url(re.compile(r"/help/tasks/test$"))
    expect(page.get_by_role("heading", level=1)).to_have_text("Test an idea")
    expect(page.locator("ol.task-steps > li")).to_have_count(4)
    v.check_page(f"help-task-{who}")
    page.get_by_role("link", name="Open the Lab").click()
    expect(page).to_have_url(re.compile(r"/lab"))


# ---- What's new ----------------------------------------------------------------------


def test_whats_new_clears_its_dot_on_every_device(browse, stack, viewport):
    """REQ-UX-NEWS-1, -3, -4: the dot leads to the notes, reading them on one
    device clears the dot on another, and notes for admins stay with admins."""
    person = fresh_person(stack, "trader", f"news-{viewport}@e2e.test", "Nora News")
    v, other = sign_in(browse, person), sign_in(browse, person)
    avatar = "button[data-account-button]"
    expect(v.page.locator(f"{avatar} .unseen-dot")).to_be_visible()
    expect(other.page.locator(f"{avatar} .unseen-dot")).to_be_visible()

    if v.phone:
        v.open_nav().get_by_role("link", name="What's new").click()
    else:
        v.page.locator(avatar).click()
        v.page.locator("#account-menu").get_by_role("link", name="What's new").click()
    expect(v.page.get_by_role("heading", level=1)).to_have_text("What's new")
    # The page opens on the newest notes, and the 1.0 note is among the older ones.
    v.page.get_by_role("button", name="Show older updates").click()
    expect(v.page.get_by_role("heading", name="Welcome to Stonks 1.0")).to_be_visible()
    expect(v.page.get_by_text("Version 1.0", exact=True)).to_have_count(1)
    expect(v.page.get_by_text("For admins", exact=True)).to_have_count(0)
    expect(v.page.locator(f"{avatar} .unseen-dot")).to_have_count(0)
    v.check_page("whats-new")

    other.page.reload()
    expect(other.page.get_by_role("heading", level=1)).to_have_text("Today")
    expect(other.page.locator(avatar)).to_be_visible()
    other.page.wait_for_load_state("networkidle")
    expect(other.page.locator(f"{avatar} .unseen-dot")).to_have_count(0)

    v.page.get_by_role("link", name="Open Orders").first.click()
    expect(v.page).to_have_url(re.compile(r"/orders$"))
    v.guard.assert_clean()
