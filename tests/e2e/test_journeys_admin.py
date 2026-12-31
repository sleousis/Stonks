"""Admin journeys in the redesigned console: people (add, disable, enable,
reset a password and the second factor), System settings with the guarded
risk limits switch, Schedule, Data and Health.

Each journey runs on desktop and on a phone (the ``viewport`` fixture). The
people it adds are its own, and a system setting it changes is put back
afterwards, so the other journeys see the stack as seeded.
"""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import Visit, filter_long_table
from tests.e2e.stack import Person
from tests.e2e.test_journeys_account import (
    allow_step_up,
    answer_step_up_if_asked,
    sign_in,
    toast,
)
from tests.e2e.ticker_field import add_tickers, ticker_field

pytestmark = pytest.mark.e2e

RISK_SWITCH = "production.risk.enabled"


def _no_access(v: Visit, path: str) -> None:
    page = v.go(path)
    expect(page.get_by_role("heading", level=1)).to_have_text("No access")


# ---- People ------------------------------------------------------------------------


def _row(v: Visit, email: str):
    # an empty table says 'Nothing matches "<email>"', which is no person
    return v.page.locator("main tr:not(.empty-row)", has_text=email)


def _person_action(v: Visit, name: str, action: str) -> None:
    """Open the person's row detail and pick one of its actions."""
    page = v.page
    menu = page.get_by_role("group", name=f"Actions for {name}")
    if not menu.is_visible():
        page.get_by_role("button", name=f"Details for {name}").click()
    menu.get_by_role("button", name=re.compile(rf"^{re.escape(action)}")).click()


def _enrol_at_first_sign_in(v: Visit, person: Person, password: str) -> None:
    """Password, then setting up the authenticator app, as a person does at
    their first sign-in (and again after an admin resets their app). A first
    password an admin set is replaced next (REQ-ACCT-AUTH-12)."""
    page = v.go("/login")
    page.get_by_label("Email").fill(person.email)
    page.get_by_label("Password").fill(password)
    page.get_by_role("button", name="Sign in").click()
    key = page.locator(".secret code")
    expect(key).to_be_visible()
    person.totp_secret = re.sub(r"\s+", "", key.inner_text())
    person.last_step = -1
    page.get_by_role("textbox", name="Code from the app").fill(person.code())
    page.get_by_role("button", name="Confirm").click()
    page.get_by_label("I saved my recovery codes").check()
    page.get_by_role("button", name="Continue").click()
    heading = page.get_by_role("heading", level=1)
    expect(heading).not_to_have_text("Save your recovery codes")
    if heading.inner_text() == "Choose your own password":
        v.check_page("first-password")
        own = f"{password} of my own"
        page.get_by_label("The password you were given").fill(password)
        page.get_by_label("New password").fill(own)
        page.get_by_role("button", name="Set password").click()
        expect(heading).not_to_have_text("Choose your own password")
        person.password = own
    not_now = page.get_by_role("button", name="Not now")
    accept = page.get_by_role("button", name="Accept and continue")
    expect(heading.or_(not_now).first).to_be_visible()
    if not_now.is_visible():
        not_now.click()
    # An account an admin made accepts the notices once, at its first sign-in
    # (open sign-up, 5.8): the consent step comes after the codes.
    for _ in range(60):
        if accept.is_visible():
            notices = page.get_by_role("group", name="Notices to accept")
            for box in notices.get_by_role("checkbox").all():
                box.check()
            accept.click()
            break
        if "/login" not in page.url:
            break
        page.wait_for_timeout(250)
    expect(page).not_to_have_url(re.compile(r"/login"))
    expect(heading).to_be_visible()


def test_admin_adds_a_person_who_signs_in_then_disables_enables_and_resets_them(
    browse, stack, viewport
):
    admin = sign_in(browse, stack.admin)
    allow_step_up(admin)
    page = admin.go("/admin/users")
    expect(page.get_by_role("heading", level=1)).to_have_text("People")
    admin.check_page("users")
    # The table shows 50 people a page, and other tests add people too.
    filter_long_table(page, f"pat-{viewport}@e2e.test")

    # Add a person: the form checks every field before it sends anything.
    page.get_by_role("button", name="Add person").click()
    form = page.locator("#add-user")
    # An invite link is the default; this journey shares a first password.
    form.get_by_role("radio", name="First password").check()
    form.get_by_role("button", name="Add person").click()
    expect(form).to_contain_text("Enter a name.")
    expect(form).to_contain_text("Enter a valid email.")
    expect(form).to_contain_text(re.compile(r"Use at least \d+ characters\."))
    admin.check_page("users-add-errors")

    name = f"Pat {viewport.title()}"
    email = f"pat-{viewport}@e2e.test"
    password = f"first password for {viewport}"
    form.get_by_label("Name").fill(name)
    form.get_by_label("Email").fill(email)
    # One line per role, Trader picked first (ux-ease, flow 8).
    expect(form.get_by_role("radio", name=re.compile(r"^Trader"))).to_be_checked()
    form.get_by_role("textbox", name="First password").fill(password)
    form.get_by_role("button", name="Add person").click()
    row = _row(admin, email)
    answer_step_up_if_asked(admin, stack.admin, row)
    expect(row).to_contain_text("No authenticator")
    expect(row).to_contain_text("Never signed in")

    # The same email twice is refused, and the form stays open with it.
    admin.guard.expect_refusal(409, r"/api/auth/users$", "the email is taken")
    admin.guard.expect_refusal(422, r"/api/auth/users$", "the email is taken")
    page.get_by_role("button", name="Add person").click()
    form.get_by_label("Name").fill(name)
    form.get_by_label("Email").fill(email)
    form.get_by_role("radio", name="First password").check()
    form.get_by_role("textbox", name="First password").fill(password)
    form.get_by_role("button", name="Add person").click()
    # The code can go stale between the two adds: then a fresh one comes first.
    answer_step_up_if_asked(admin, stack.admin, page.locator(".toast[role='alert']"))
    expect(form).to_be_visible()
    expect(page.locator("main tr", has_text=email)).to_have_count(1)
    page.get_by_role("button", name="Close").click()

    # The person signs in for the first time and sets up their app.
    pat = Person(email, password, "", "", "trader")
    them = browse()
    _enrol_at_first_sign_in(them, pat, password)
    assert pat.password != password

    # Disable: they are signed out, and cannot sign in.
    page = admin.go("/admin/users")
    filter_long_table(page, email)
    # Active needs no pill (and shows once above the table when everyone is).
    expect(_row(admin, email)).not_to_contain_text("No authenticator")
    _person_action(admin, name, "Disable")
    dialog = page.get_by_role("dialog", name=f"Disable {name}?")
    expect(dialog).to_contain_text("pauses")
    # Their open console reads again (halts at once when its stream drops)
    # and is refused: disabling signed them out.
    them.guard.expect_refusal(401, r"/api/", "disabling signed this browser out")
    dialog.get_by_role("button", name="Disable").click()
    answer_step_up_if_asked(admin, stack.admin, _row(admin, email).get_by_text("Disabled"))
    assert them.api("GET", "/api/auth/me").status == 401

    them.guard.expect_refusal(401, r"/api/auth/login$", "a disabled person cannot sign in")
    them.guard.expect_refusal(403, r"/api/auth/login$", "a disabled person cannot sign in")
    login = them.go("/login")
    login.get_by_label("Email").fill(email)
    login.get_by_label("Password").fill(password)
    login.get_by_role("button", name="Sign in").click()
    expect(login.get_by_role("alert")).to_be_visible()
    expect(login).to_have_url(re.compile(r"/login"))

    # Enable again.
    _person_action(admin, name, "Enable")
    page.get_by_role("dialog", name=f"Enable {name}?").get_by_role("button", name="Enable").click()
    answer_step_up_if_asked(
        admin, stack.admin, page.locator(".toast", has_text=f"{name} is enabled")
    )

    # Reset the password and the authenticator app: they set up a new app
    # with the new password at their next sign-in.
    _person_action(admin, name, "Reset password")
    sheet = page.get_by_role("dialog", name=f"Reset the password for {name}?")
    reset = sheet.get_by_role("button", name="Reset password")
    expect(reset).to_be_disabled()
    sheet.get_by_role("button", name="Generate").click()
    generated = sheet.get_by_label("New password")
    expect(generated).not_to_have_value("")
    new_password = generated.input_value()
    assert len(new_password) >= 12, new_password
    reset.click()
    answer_step_up_if_asked(admin, stack.admin, toast(page, "Reset the password"))

    _person_action(admin, name, "Reset authenticator app")
    page.get_by_role("dialog", name=f"Reset the authenticator app for {name}?").get_by_role(
        "button", name="Reset authenticator app"
    ).click()
    answer_step_up_if_asked(admin, stack.admin, _row(admin, email).get_by_text("No authenticator"))
    admin.check_page("users-after")

    again = browse()
    _enrol_at_first_sign_in(again, pat, new_password)


def test_a_trader_cannot_manage_people_or_system_pages(browse, stack, viewport):
    v = sign_in(browse, stack.trader)
    for path in (
        "/admin/users",
        "/admin/audit",
        "/ops/settings",
        "/ops/schedule",
        "/ops/logs",
        "/health",
        "/data/backfill",
        "/data/filing-review",
    ):
        _no_access(v, path)
    v.check_page("no-access-trader")


def test_admin_filters_the_audit_log_and_exports_it(browse, stack, viewport):
    """REQ-UX-AUDIT-2: browse, filter by action group, export the CSV."""
    admin = sign_in(browse, stack.admin)
    page = admin.go("/admin/audit")
    expect(page.get_by_role("heading", name="Audit log")).to_be_visible()
    expect(page.locator("app-data-table").get_by_text("auth.mfa.verify").first).to_be_visible()
    page.get_by_label("Action", exact=True).select_option("auth.")
    page.get_by_role("button", name="Apply").click()
    expect(page.get_by_role("button", name="Clear")).to_be_visible()
    admin.check_page("audit-log")
    with page.expect_download() as download:
        page.get_by_role("button", name="Export CSV").click()
    assert download.value.suggested_filename.startswith("stonks-audit-")


# ---- System settings ----------------------------------------------------------------


@pytest.fixture
def restore_system_settings(stack):
    """Drop the overrides a journey made, so the next one sees the defaults."""
    yield
    from stonks.store.state import SqliteState

    with SqliteState(stack.data_dir / "state.sqlite") as state:
        state.execute("DELETE FROM settings_overrides WHERE key = ?", [RISK_SWITCH])


def test_system_settings_never_turns_risk_limits_off_and_turns_them_back_on_with_a_code(
    browse, stack, viewport, restore_system_settings
):
    """ACCT8: only TOML or the shell turns the risk layer off; the console
    can only turn it back on."""
    v = sign_in(browse, stack.admin)
    allow_step_up(v)
    # The old Settings tab for the system lands here.
    page = v.go("/settings?tab=system")
    expect(page).to_have_url(re.compile(r"/ops/settings"))
    expect(page.get_by_role("heading", level=1)).to_have_text("System settings")
    master = page.get_by_role("group", name="Risk limits")
    expect(master).to_contain_text("On")
    expect(master).to_contain_text("config file or the shell")
    expect(master.get_by_role("button")).to_have_count(0)
    v.check_page("system-settings")

    # The API refuses to turn them off too.
    refused = v.api(
        "PUT",
        f"/api/settings/system/{RISK_SWITCH}",
        data={"value": False, "reason": "e2e: never from the console"},
    )
    assert refused.status == 403

    # Off from the shell (the override store, as `stonks settings set` writes it).
    from stonks.config_overrides import OverrideStore
    from stonks.store.state import SqliteState

    with SqliteState(stack.data_dir / "state.sqlite") as state:
        OverrideStore(state).set(RISK_SWITCH, False, actor="shell", reason="e2e drill")
    page.reload()
    master = page.get_by_role("group", name="Risk limits")
    expect(master).to_contain_text("Off")

    # Back on: a reason, a plain confirm and a code.
    page.get_by_label("Reason for the change").fill(f"e2e drill over ({viewport})")
    master.get_by_role("button", name="Turn risk limits on…").click()
    page.get_by_role("dialog", name="Turn the risk limits back on?").get_by_role(
        "button", name="Turn risk limits on"
    ).click()
    answer_step_up_if_asked(v, stack.admin, toast(page, "Risk limits are on again."))
    expect(master).to_contain_text("On")
    saved = v.api("GET", "/api/settings/system").json()["items"]
    assert next(i for i in saved if i["key"] == RISK_SWITCH)["value"] is True


def _leave_by_the_account_menu(v: Visit) -> None:
    """An in-app link, so the router (not the browser) asks before leaving."""
    v.page.locator("button[data-account-button]").click()
    v.page.get_by_role("link", name="Profile").click()


def test_system_settings_asks_before_leaving_with_unsaved_edits(browse, stack, viewport):
    v = sign_in(browse, stack.admin)
    page = v.go("/ops/settings")
    risk = page.locator("details.group[open]").first
    field = risk.locator("input.input[type='text']").first
    expect(field).to_be_visible()
    field.fill("7")
    save = page.get_by_role("button", name=re.compile(r"^Save 1 change"))
    expect(save).to_be_enabled()

    # Leaving asks first; Stay keeps the edit.
    _leave_by_the_account_menu(v)
    dialog = page.get_by_role("dialog", name="Leave without saving?")
    dialog.get_by_role("button", name="Stay").click()
    expect(page).to_have_url(re.compile(r"/ops/settings"))
    expect(field).to_have_value("7")

    # With nothing left to save, the page lets go at once.
    page.get_by_role("button", name="Undo changes").click()
    expect(page.get_by_role("button", name="Save changes")).to_be_disabled()
    _leave_by_the_account_menu(v)
    expect(page).to_have_url(re.compile(r"/profile"))


# ---- Schedule, Data, Health ------------------------------------------------------------


def test_schedule_says_the_scheduler_is_stopped_and_runs_a_job_now(browse, stack, viewport):
    v = sign_in(browse, stack.admin)
    page = v.go("/ops/schedule")
    band = page.get_by_role("status").filter(has_text="Scheduler stopped")
    expect(band).to_contain_text("uv run stonks schedule run")
    expect(band.get_by_role("link", name=re.compile("How to run the scheduler"))).to_be_visible()
    v.check_page("schedule")

    # The trading run is its own ticket; nothing starts until it is confirmed.
    page.get_by_role("button", name="Run trading now…").click()
    ticket = page.get_by_role("dialog")
    expect(ticket).to_be_visible()
    ticket.get_by_role("button", name="Cancel").click()
    expect(ticket).to_be_hidden()

    # Any other job from the one picker.
    page.get_by_label("Run another job now").select_option("health")
    page.get_by_role("button", name="Run now", exact=True).click()
    ticket = page.get_by_role("dialog")
    # Every run by hand takes a reason for the audit log (REQ-OPS-XC-8).
    expect(ticket.get_by_role("button", name="Run now")).to_be_disabled()
    ticket.get_by_label("Reason").fill("e2e check by hand")
    ticket.get_by_role("button", name="Run now").click()
    expect(toast(page, "Started the")).to_be_visible()
    runs = page.locator("section", has=page.get_by_role("heading", name=re.compile("^Recent runs")))
    expect(runs.locator("tbody tr").first).to_be_visible(timeout=60_000)
    v.check_page("schedule-ran")


def test_data_shows_price_freshness_and_updates_prices_from_the_canned_source(
    browse, stack, viewport
):
    v = sign_in(browse, stack.admin)
    page = v.go("/data")
    expect(page.get_by_role("heading", level=1)).to_have_text("Data")
    expect(page.locator("app-page-header")).to_contain_text("fresh daily prices")
    v.check_page("data")

    panel = page.locator("section", has=page.get_by_role("heading", name="Update data"))
    panel.get_by_label("What").select_option("prices")
    panel.get_by_role("button", name="Update data").click()
    expect(panel.get_by_role("alert")).to_contain_text("Enter at least one ticker, or an exchange.")

    add_tickers(ticker_field(panel), ["AAA.US"])
    panel.get_by_role("button", name="Update data").click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_contain_text("AAA.US")
    dialog.get_by_label("Reason").fill("e2e update")
    dialog.get_by_role("button", name="Update data").click()
    expect(panel.locator("app-job-progress")).to_be_visible()
    expect(panel.locator(".job-result")).to_be_visible(timeout=120_000)
    v.check_page("data-updated")


def test_health_fails_the_scheduler_check_and_links_to_the_schedule(browse, stack, viewport):
    v = sign_in(browse, stack.admin)
    # The old Dashboard lands on Health, which holds its strategy counts (F22).
    page = v.go("/dashboard")
    expect(page).to_have_url(re.compile(r"/health"))
    overall = page.locator("#overall-title")
    expect(overall).to_contain_text("Scheduler stopped")
    checks = page.get_by_role("list", name="System checks")
    scheduler = checks.locator("li", has_text="Scheduler running")
    expect(scheduler).to_contain_text("Stopped")
    expect(page.get_by_role("heading", name="Strategies and runs")).to_be_visible()
    expect(page.locator("main")).not_to_contain_text("All good")
    v.check_page("health")

    page.get_by_role("link", name="Open schedule").click()
    expect(page).to_have_url(re.compile(r"/ops/schedule"))
    expect(page.get_by_role("heading", level=1)).to_have_text("Schedule and backups")


def test_an_invited_person_chooses_their_password_with_the_link(browse, stack, viewport):
    """REQ-UX-HELP-8: no password changes hands. The stack sends email, so
    the link goes to the person (the sheet that shows it once to the admin
    without email is in admin-users.page.spec.ts)."""
    admin = sign_in(browse, stack.admin)
    allow_step_up(admin)
    page = admin.go("/admin/users")
    email = f"ida-{viewport}@e2e.test"
    page.get_by_role("button", name="Add person").click()
    form = page.locator("#add-user")
    form.get_by_label("Name").fill("Ida Invited")
    form.get_by_label("Email").fill(email)
    admin.check_page("users-invite")
    form.get_by_role("button", name="Invite person").click()
    answer_step_up_if_asked(
        admin, stack.admin, toast(page, "An invite is on its way to Ida Invited")
    )
    expect(_row(admin, email)).to_contain_text("Invited")

    ida = browse()
    them = ida.go(f"/password/invite#t={stack.email_link(email, 'invite')}")
    expect(them.get_by_role("heading", level=1)).to_have_text("Choose your password")
    ida.check_page("invite")
    own = f"a phrase only Ida knows {viewport}"
    them.get_by_role("textbox", name="Password").fill(own)
    them.get_by_role("button", name="Set password").click()
    expect(them.get_by_role("heading", level=1)).to_have_text("Your account is ready")
    person = Person(email, own, "", "", "trader")
    _enrol_at_first_sign_in(ida, person, own)
    assert person.password == own
