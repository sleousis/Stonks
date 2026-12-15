"""Open sign-up journeys (docs/design/open-signup.md): a stranger creates an
account, confirms the email, and signs in as a trader (paper, the lab and
screens at once, Owner S1) who sets up the authenticator app before
anything else; approval mode, where an admin approves the account from
People, New sign-ups, and has no say over their real money (Owner S10);
and closed mode, where the pages send strangers to an admin.

Each journey runs on desktop and on a phone (the ``viewport`` fixture) with
its own address. The stack queues account emails instead of sending them
(``STONKS_E2E_MAIL``, see ``serve.py``), and the journey reads the link from
the queue the way a person reads their inbox. Screenshots of each step go to
``STONKS_E2E_SHOTS`` when it is set.
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.request
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.conftest import Visit, filter_long_table
from tests.e2e.stack import Person, Stack
from tests.e2e.test_journeys_account import (
    allow_step_up,
    answer_step_up_if_asked,
    sign_in,
    toast,
)

pytestmark = pytest.mark.e2e

MODE = "accounts.signup.mode"
PER_IP = "accounts.signup.per_ip_per_hour"
NEW_PASSWORD = "a quiet river at dawn"
SHOTS = os.environ.get("STONKS_E2E_SHOTS")


# ---- helpers ----------------------------------------------------------------------


def shot(page: Page, name: str, viewport: str) -> None:
    """A full-page screenshot of one step, when the run asks for them."""
    if not SHOTS:
        return
    out = Path(SHOTS)
    out.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(out / f"{name}-{viewport}.png"), full_page=True)


def wait_for_mode(stack: Stack, mode: str) -> None:
    """The server re-reads console overrides every 2 s: wait until the
    public sign-up config says ``mode``."""
    for _ in range(40):
        with urllib.request.urlopen(stack.base_url + "/api/auth/signup", timeout=5) as resp:
            if json.loads(resp.read())["mode"] == mode:
                return
        time.sleep(0.25)
    raise AssertionError(f"sign-up never switched to {mode}")


@pytest.fixture
def signup_mode(stack: Stack) -> Iterator[Callable[[str], None]]:
    """``signup_mode("approval")`` for one journey; open again afterwards.
    Each journey signs up from 127.0.0.1, so the per-address limit is raised
    for the module (the limit has its own unit tests)."""
    stack.set_setting(PER_IP, 1000)

    def use(mode: str) -> None:
        stack.set_setting(MODE, mode)
        wait_for_mode(stack, mode)

    yield use
    stack.clear_setting(MODE)
    stack.clear_setting(PER_IP)
    wait_for_mode(stack, "open")


def fill_signup(page: Page, email: str, name: str) -> None:
    page.get_by_label("Email").fill(email)
    page.get_by_label("Name", exact=True).fill(name)
    page.get_by_label("Password", exact=True).fill(NEW_PASSWORD)
    page.get_by_label(re.compile("^I accept the Terms and the Privacy notice")).check()


def read_the_texts_in_place(page: Page) -> None:
    """REQ-ACCT-REG-6: the one box starts empty, and each text it names opens
    over the form, in letters as large and as dark as the form's own."""
    box = page.get_by_role("checkbox")
    expect(box).to_have_count(1)
    expect(box).not_to_be_checked()
    look = "e => { const s = getComputedStyle(e); return [parseFloat(s.fontSize), s.color]; }"
    size, ink = page.locator(".accept label").evaluate(look)
    for name in ("Terms", "Privacy notice", "Risk notice"):
        link = page.locator("#su-reads").get_by_role("link", name=name, exact=True)
        assert link.evaluate(look)[0] >= size, f"{name}: the link is smaller than the form"
        link.click()
        sheet = page.get_by_role("dialog")
        text = sheet.locator("app-legal-text p, app-legal-text li")
        expect(text.first).to_be_visible()
        looks = text.evaluate_all(f"es => es.map({look})")
        assert all(lk == [size, ink] for lk in looks), f"{name}: fine print {looks}"
        sheet.get_by_role("button", name="Close").click()
        expect(sheet).to_have_count(0)
    expect(page).to_have_url(re.compile(r"/signup$"))


def confirm_email(v: Visit, email: str) -> Page:
    """Open the link from the queued email and press Confirm my email."""
    token = v.stack.email_link(email)
    page = v.go(f"/signup/verify#t={token}")
    expect(page.get_by_role("heading", level=1)).to_have_text("Confirm your email")
    # The token leaves the address bar as soon as the page reads it.
    expect(page).to_have_url(re.compile(r"/signup/verify$"))
    page.get_by_role("button", name="Confirm my email").click()
    return page


def enrol_new_account(v: Visit, person: Person) -> None:
    """Password, then the authenticator app and the recovery codes: a
    self-service account has no session before its second factor."""
    page = v.go("/login")
    page.get_by_label("Email").fill(person.email)
    page.get_by_label("Password").fill(person.password)
    page.get_by_role("button", name="Sign in").click()
    key = page.locator(".secret code")
    expect(key).to_be_visible()
    shot(page, "signup-04-enrol", v.viewport)
    person.totp_secret = re.sub(r"\s+", "", key.inner_text())
    person.last_step = -1
    page.get_by_role("textbox", name="Code from the app").fill(person.code())
    page.get_by_role("button", name="Confirm").click()
    page.get_by_label("I saved my recovery codes").check()
    page.get_by_role("button", name="Continue").click()
    heading = page.get_by_role("heading", level=1)
    # A new person lands on the setup guide, which asks about alerts later.
    expect(heading).to_have_text("Get set up")
    expect(page).to_have_url(re.compile(r"/welcome$"))
    v.person = person


# ---- journeys ---------------------------------------------------------------------


def test_a_stranger_signs_up_confirms_and_signs_in_as_a_trader(
    browse, stack, viewport, signup_mode
):
    email = f"newcomer-{viewport}@stonks-e2e.dev"
    name = f"Newcomer {viewport.title()}"
    v = browse()

    # The landing page offers a way in next to Sign in.
    page = v.go("/landing")
    join = page.get_by_role("link", name="Create account")
    expect(join).to_be_visible()
    shot(page, "signup-00-landing", viewport)
    join.click()
    expect(page).to_have_url(re.compile(r"/signup$"))
    expect(page.get_by_role("heading", level=1)).to_have_text("Create your Stonks account")
    v.check_page("signup")

    # The form checks every field before it sends anything.
    page.get_by_role("button", name="Create account").click()
    expect(page.get_by_text("Enter an email address like name@example.com.")).to_be_visible()
    expect(page.get_by_text("Accept this to create an account.")).to_have_count(1)
    expect(page.get_by_label("Email")).to_be_focused()
    shot(page, "signup-01-errors", viewport)

    read_the_texts_in_place(page)

    fill_signup(page, email, name)
    shot(page, "signup-02-filled", viewport)
    page.get_by_role("button", name="Create account").click()
    expect(page.get_by_role("heading", level=1)).to_have_text("Check your email")
    expect(page.get_by_text(f"We sent a link to {email}.")).to_be_visible()
    v.check_page("signup-sent")
    shot(page, "signup-03-sent", viewport)

    # Until the email is confirmed, signing in says what is missing.
    v.guard.expect_refusal(403, r"/api/auth/login$", "email not confirmed yet")
    page = v.go("/login")
    page.get_by_label("Email").fill(email)
    page.get_by_label("Password").fill(NEW_PASSWORD)
    page.get_by_role("button", name="Sign in").click()
    expect(page.get_by_text("Confirm your email first.")).to_be_visible()

    page = confirm_email(v, email)
    expect(page.get_by_role("heading", level=1)).to_have_text("Sign in")
    expect(
        page.get_by_text("Email confirmed. Sign in to set up your authenticator app.")
    ).to_be_visible()
    v.check_page("signup-verified")
    shot(page, "signup-04-verified", viewport)

    # A used link says so instead of failing quietly.
    v.guard.expect_refusal(400, r"/api/auth/signup/verify$", "link already used")
    v.guard.expect_refusal(409, r"/api/auth/signup/verify$", "link already used")
    v.guard.expect_refusal(410, r"/api/auth/signup/verify$", "link already used")
    v.go("/login")  # a fresh page load, as opening the email link again would be
    again = confirm_email(v, email)
    expect(again.get_by_role("heading", level=1)).to_have_text("Link already used")
    expect(again.locator("a.btn-primary")).to_have_attribute("href", "/login")

    # First sign-in: the authenticator app comes before anything else.
    person = Person(email, NEW_PASSWORD, "", "", "trader")
    enrol_new_account(v, person)
    me = v.api("GET", "/api/auth/me").json()
    assert me["role"] == "trader", me
    # Every check is cleared and no admin has a part in it (REQ-ACCT-REG-20).
    money = v.api("GET", "/api/auth/me/real-money").json()
    assert money["unlocked"] is True and money["blockers"] == [], money
    shot(v.page, "signup-05-signed-in", viewport)

    # The same old link, now that they are signed in, leads to Today (REQ-UX-STATE-5).
    again = confirm_email(v, email)
    expect(again.get_by_text("You are signed in.")).to_be_visible()
    v.check_page("signup-link-used-signed-in")
    again.get_by_role("link", name="Go to Today").click()
    expect(again.get_by_role("heading", level=1)).to_have_text("Today")

    # A trader runs paper portfolios at once.
    page = v.go("/welcome?step=follow")
    expect(page.get_by_role("heading", level=1)).to_be_visible()
    shot(page, "signup-06-welcome", viewport)

    # Your data: quotas, the export and deleting the account.
    page = v.go("/profile")
    section = page.locator("#data")
    expect(section.get_by_role("heading", name="Your data")).to_be_visible()
    expect(section.get_by_role("button", name="Download my data")).to_be_visible()
    expect(section.get_by_role("button", name="Delete my account")).to_be_visible()
    section.scroll_into_view_if_needed()
    v.check_page("profile-your-data")
    shot(page, "signup-07-your-data", viewport)


def test_in_approval_mode_an_admin_approves_the_new_account(browse, stack, viewport, signup_mode):
    signup_mode("approval")
    email = f"waiting-{viewport}@stonks-e2e.dev"
    name = f"Waiting {viewport.title()}"
    v = browse()

    page = v.go("/signup")
    expect(page.get_by_role("heading", level=1)).to_have_text("Create your Stonks account")
    fill_signup(page, email, name)
    page.get_by_role("button", name="Create account").click()
    expect(page.get_by_role("heading", level=1)).to_have_text("Check your email")

    # Confirming the email leads to the wait, never into the app.
    page = confirm_email(v, email)
    expect(page).to_have_url(re.compile(r"/signup/waiting$"))
    expect(page.get_by_role("heading", level=1)).to_have_text("Waiting for approval")
    expect(page.get_by_text("An admin will review your account.")).to_be_visible()
    v.check_page("signup-waiting")
    shot(page, "approval-01-waiting", viewport)

    v.guard.expect_refusal(403, r"/api/auth/login$", "waiting for approval")
    page = v.go("/login")
    page.get_by_label("Email").fill(email)
    page.get_by_label("Password").fill(NEW_PASSWORD)
    page.get_by_role("button", name="Sign in").click()
    expect(page.get_by_text("Your account is waiting for an admin to approve it.")).to_be_visible()
    shot(page, "approval-02-sign-in-refused", viewport)

    # The admin sees the count on People and approves from New sign-ups.
    admin = sign_in(browse, stack.admin)
    allow_step_up(admin)
    apage = admin.go("/admin/users?view=signups")
    expect(apage.get_by_role("heading", level=1)).to_have_text("People")
    tab = apage.get_by_role("tab", name=re.compile(r"New sign-ups"))
    expect(tab).to_have_attribute("aria-selected", "true")
    row = apage.locator(".row", has_text=email)
    expect(row).to_contain_text("Waiting for approval")
    admin.check_page("people-new-signups")
    shot(apage, "approval-03-new-signups", viewport)
    row.get_by_role("button", name=f"Approve {name}").click()
    answer_step_up_if_asked(admin, stack.admin, toast(apage, f"Approved {name}"))
    expect(apage.locator(".row", has_text=email)).not_to_contain_text("Waiting for approval")
    shot(apage, "approval-04-approved", viewport)

    # Now the person signs in and sets up the authenticator app.
    person = Person(email, NEW_PASSWORD, "", "", "trader")
    enrol_new_account(browse(), person)

    # The admin sees them on People and has no say over their real money
    # (REQ-ACCT-REG-20).
    apage = admin.go("/admin/users")
    # The table shows 50 people a page, and other tests add people too.
    filter_long_table(apage, email)
    row = apage.locator("tbody tr", has=apage.locator(".who"), has_text=name)
    row.get_by_role("button", name=f"Details for {name}").click()
    actions = apage.get_by_role("group", name=f"Actions for {name}")
    expect(actions.get_by_role("button", name="Reset password")).to_be_visible()
    expect(actions.get_by_role("button", name=re.compile("real money", re.I))).to_have_count(0)


def test_in_closed_mode_strangers_are_sent_to_an_admin(browse, stack, viewport, signup_mode):
    signup_mode("closed")
    v = browse()
    page = v.go("/landing")
    expect(page.get_by_text("Need an account? Ask an admin.")).to_be_visible()
    expect(page.get_by_role("link", name="Create account")).to_have_count(0)
    shot(page, "closed-01-landing", viewport)

    page = v.go("/signup")
    expect(page.get_by_role("heading", level=1)).to_have_text("Sign-up is closed")
    expect(
        page.get_by_text("Sign-up is closed right now. Ask an admin for an account.")
    ).to_be_visible()
    expect(page.get_by_label("Email")).to_have_count(0)
    v.check_page("signup-closed")
    shot(page, "closed-02-signup", viewport)


def test_sign_up_that_closes_mid_form_keeps_what_was_typed(browse, stack, viewport, signup_mode):
    """REQ-UX-STATE-5: the form was open when an admin closed sign-up."""
    email = f"late-{viewport}@stonks-e2e.dev"
    v = browse()
    page = v.go("/signup")
    fill_signup(page, email, "Late")
    signup_mode("closed")
    v.guard.expect_refusal(403, r"/api/auth/signup$", "sign-up closed")
    page.get_by_role("button", name="Create account").click()
    expect(page.get_by_role("alert")).to_have_text(
        "Sign-up is closed right now. Ask an admin for an account."
    )
    expect(page.get_by_label("Email")).to_have_value(email)
    expect(page.get_by_label("Name", exact=True)).to_have_value("Late")
    expect(page.get_by_label("Password", exact=True)).to_have_value(NEW_PASSWORD)
    expect(page.get_by_role("checkbox")).to_be_checked()
    v.check_page("signup-closed-mid-form")
