"""From Create account to the first alert, on a small phone.

The owner's journey 1 (docs/requirements/README.md): a stranger creates an
account, confirms the email, sets up the authenticator app, follows a
strategy on a paper portfolio and turns on alerts, with no admin and no
broker. :class:`Thumb` counts every tap and adds up how long a person needs
(:data:`MODEL`), so the journey keeps its budget:

- Create account to the first alert: 15 taps and 10 minutes
  (REQ-UX-HELP-12);
- first sign-in to the first alert: 10 taps and 5 minutes (REQ-UX-HELP-10).

A tap is a touch of the page, of the link in the email, of Allow in the
browser's question or of Start in Telegram. Keys on the phone's own
keyboard are typing, and that includes its Next and Go keys. Taps inside
the authenticator app are not counted: they are part of its 45 seconds.

The module also walks the pages around that journey at 360 px: the waiting
screen, the password reset, a code and a recovery code (REQ-ACCT-UX-1,
REQ-ACCT-REG-19). It runs its own stack, with a Telegram bot whose sends
land in a file, and a push key pair. Nothing reaches a push service: the
browser's side of push is :data:`FAKE_PUSH`.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, field

import pytest
from playwright.sync_api import Locator, Page, ViewportSize, expect

from stonks.notify.webpush import generate_vapid_keys
from tests.e2e.conftest import Visit, serve_stack
from tests.e2e.fake_telegram import LOG_ENV
from tests.e2e.stack import Person, Stack

pytestmark = pytest.mark.e2e

#: The narrowest phone the console promises to work on.
SMALL_PHONE: ViewportSize = {"width": 360, "height": 740}
PASSWORD = "a quiet river at dawn"
NEW_PASSWORD = "seven slow boats went home"
BOT = "stonks_e2e_bot"

#: How long people take, in seconds, on the slow side.
MODEL = {
    "tap": 3.0,  # find it and touch it
    "key": 0.5,  # one character on a phone keyboard
    "screen": 15.0,  # read a new screen
    "email": 60.0,  # wait for the email, switch to the mail app
    "authenticator": 45.0,  # add the key in the app, come back with a code
    "telegram": 15.0,  # switch to Telegram and back
}

#: The browser's side of Web Push: permission, worker and subscription. It
#: notes each time the page asks for permission.
FAKE_PUSH = """
(() => {
  window.__asked = 0;
  let permission = 'default';
  class FakeNotification {
    static get permission() { return permission; }
    static async requestPermission() {
      window.__asked += 1;
      permission = window.__answer ?? 'granted';
      return permission;
    }
  }
  Object.defineProperty(window, 'Notification', { value: FakeNotification, configurable: true });
  const sub = {
    endpoint: 'https://fcm.googleapis.com/fcm/send/e2e-onboarding',
    toJSON() {
      return { endpoint: this.endpoint, keys: { p256dh: 'BA' + 'A'.repeat(85), auth: 'A'.repeat(22) } };
    },
    unsubscribe: async () => true,
  };
  let current = null;
  const registration = {
    active: { postMessage() {}, state: 'activated' },
    pushManager: {
      getSubscription: async () => current,
      subscribe: async () => (current = sub),
    },
    addEventListener() {},
    update: async () => {},
  };
  const worker = Object.assign(new EventTarget(), {
    controller: registration.active,
    ready: Promise.resolve(registration),
    register: async () => registration,
    getRegistration: async () => registration,
    getRegistrations: async () => [registration],
    startMessages() {},
  });
  Object.defineProperty(navigator, 'serviceWorker', { value: worker, configurable: true });
})();
"""

#: Controls under 44 px in either direction. A checkbox counts with its
#: label. A link inside a sentence is exempt, as in WCAG 2.5.8.
SMALL_TARGETS = """() => {
  const seen = (e) => {
    const b = e.getBoundingClientRect();
    // The skip link waits above the page until a keyboard reaches it.
    return b.width > 1 && b.height > 1 && b.bottom + scrollY > 0
      && e.checkVisibility({ visibilityProperty: true, opacityProperty: true })
      // The bar over every signed-in page is not part of this journey.
      && !e.closest('[aria-hidden=true], .visually-hidden, .chrome');
  };
  const inSentence = (e) =>
    e.tagName === 'A' && getComputedStyle(e).display === 'inline'
    && e.parentElement.textContent.trim() !== e.textContent.trim();
  return [...document.querySelectorAll('button, a, input, select, summary')]
    .filter((e) => seen(e) && !inSentence(e))
    .map((e) => (/^(checkbox|radio)$/.test(e.type) ? (e.closest('label') ?? e) : e))
    .map((e) => [e, e.getBoundingClientRect()])
    .filter(([, b]) => b.height < 43.5 || b.width < 43.5)
    .map(([e, b]) => `${e.tagName} "${(e.textContent || e.id).trim().slice(0, 40)}" `
      + `${Math.round(b.width)}x${Math.round(b.height)}`);
}"""


@pytest.fixture(scope="module")
def stack(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Stack]:
    """An install with a Telegram bot and push keys, and no broker."""
    keys = generate_vapid_keys()
    yield from serve_stack(
        tmp_path_factory,
        "onboarding",
        env={
            "STONKS_CONNECTIONS_ENABLED_PROVIDERS": None,
            "STONKS_TELEGRAM_BOT_TOKEN": "1:e2e-onboarding",
            LOG_ENV: str(tmp_path_factory.mktemp("telegram") / "sent.jsonl"),
            "STONKS_VAPID_PUBLIC_KEY": keys.public_key,
            "STONKS_VAPID_PRIVATE_KEY": keys.private_key,
            "STONKS_VAPID_SUBJECT": "mailto:ops@stonks-e2e.dev",
        },
        scheduler=f'\n[telegram]\nbot_username = "{BOT}"\n',
    )


# ---- one person on a phone ----------------------------------------------------------

#: What :func:`check_screen` found too small, so one run names every control.
_TOO_SMALL: list[str] = []


@pytest.fixture(autouse=True)
def every_target_fits_a_thumb() -> Iterator[None]:
    _TOO_SMALL.clear()
    yield
    assert not _TOO_SMALL, "targets under 44 px:\n" + "\n".join(_TOO_SMALL)


def small(v: Visit) -> Visit:
    """On the phone run, the smallest phone rather than the usual 375 px."""
    if v.phone:
        v.page.set_viewport_size(SMALL_PHONE)
    return v


def check_screen(v: Visit, name: str) -> None:
    """Axe, no sideways scroll, and on the phone 44 px targets at 360 px."""
    v.check_page(name)
    if v.phone:
        assert v.page.viewport_size == SMALL_PHONE
        _TOO_SMALL.extend(f"{name}: {t}" for t in v.page.evaluate(SMALL_TARGETS))


@dataclass
class Thumb:
    """Counts the taps of one person and the seconds they need."""

    v: Visit
    taps: list[str] = field(default_factory=list)
    seconds: float = 0.0
    #: Taps and seconds so far when the first sign-in started.
    first_sign_in: tuple[int, float] = (0, 0.0)

    @property
    def page(self) -> Page:
        return self.v.page

    def spend(self, what: str, times: int = 1) -> None:
        self.seconds += MODEL[what] * times

    def tap(self, target: Locator, what: str) -> None:
        expect(target).to_be_visible()
        expect(target).to_be_enabled()
        target.tap()
        self.tap_elsewhere(what)

    def tap_elsewhere(self, what: str) -> None:
        """A tap outside the page: the mail app, the browser, Telegram."""
        self.taps.append(what)
        self.spend("tap")

    def type(self, text: str) -> None:
        self.page.keyboard.type(text)
        self.spend("key", len(text))

    def next_key(self) -> None:
        self.page.keyboard.press("Tab")
        self.spend("key")

    def go_key(self) -> None:
        self.page.keyboard.press("Enter")
        self.spend("key")

    def screen(self, name: str, heading: str) -> None:
        """A new screen: read it, and check it as the phone shows it."""
        expect(self.page.get_by_role("heading", level=1)).to_have_text(heading)
        self.spend("screen")
        check_screen(self.v, f"onboarding-{name}")

    def within(self, taps: int, minutes: float, since: tuple[int, float] = (0, 0.0)) -> None:
        used = self.taps[since[0] :]
        assert len(used) <= taps, f"{len(used)} taps, the budget is {taps}: {used}"
        spent = self.seconds - since[1]
        assert spent <= minutes * 60, f"{spent:.0f} s, the budget is {minutes} minutes"


def sign_up_to_the_guide(t: Thumb, email: str) -> None:
    """Create account, the email, the first sign-in and the recovery codes,
    up to the setup guide with Follow a strategy open."""
    v, page = t.v, t.page
    v.go("/landing")
    t.tap(page.get_by_role("link", name="Create account").first, "Create account")
    t.screen("signup", "Create your Stonks account")
    t.tap(page.get_by_label("Email"), "the email field")
    t.type(email)
    t.next_key()
    t.type("Robin")
    t.next_key()
    t.type(PASSWORD)
    t.tap(page.locator("label", has_text="I accept the Terms"), "the one box")
    t.tap(page.get_by_role("button", name="Create account"), "Create account, the button")
    t.screen("sent", "Check your email")

    t.spend("email")
    token = v.stack.email_link(email)
    t.tap_elsewhere("the link in the email")
    v.go(f"/signup/verify#t={token}")
    t.screen("verify", "Confirm your email")
    t.tap(page.get_by_role("button", name="Confirm my email"), "Confirm my email")

    expect(page.get_by_text("Email confirmed.")).to_be_visible()
    t.first_sign_in = (len(t.taps), t.seconds)
    t.screen("login", "Sign in")
    t.tap(page.get_by_label("Email"), "the email field at sign-in")
    t.type(email)
    t.next_key()
    t.type(PASSWORD)
    t.go_key()

    t.screen("enrol", "Set up your authenticator app")
    # The link opens the authenticator app, which a test browser has none of.
    add = page.get_by_role("link", name="Add to authenticator app")
    expect(add).to_be_visible()
    assert (add.get_attribute("href") or "").startswith("otpauth://totp/")
    t.tap_elsewhere("Add to authenticator app")
    t.spend("authenticator")
    person = Person(email, PASSWORD, shown_secret(page), "", "trader")
    t.tap(page.get_by_role("textbox", name="Code from the app"), "the code field")
    t.type(person.code())
    t.go_key()

    t.screen("codes", "Save your recovery codes")
    t.tap(page.locator("label", has_text="I saved my recovery codes"), "I saved my recovery codes")
    t.tap(page.get_by_role("button", name="Continue"), "Continue")

    expect(page).to_have_url(re.compile(r"/welcome$"))
    expect(page.locator(".step.open .step-title")).to_have_text("Follow a strategy")
    t.screen("follow", "Get set up")


def follow_on_paper(t: Thumb) -> None:
    page = t.page
    expect(page.get_by_role("radio", name="Paper", exact=True)).to_be_checked()
    t.tap(page.locator(".follow-list button").first, "Follow")
    expect(page.locator(".step.open .step-title")).to_have_text("Turn on alerts")
    t.screen("alerts", "Get set up")
    subs = t.v.api("GET", "/api/subscriptions").json()["items"]
    assert [s["mode"] for s in subs] == ["paper"], subs
    books = t.v.api("GET", "/api/portfolios").json()["items"]
    assert [b["id"] for b in books] == [subs[0]["portfolio_id"]], books


def alerts_are_on(t: Thumb) -> None:
    expect(t.page.get_by_text("You are set up")).to_be_visible()
    guide = t.v.api("GET", "/api/onboarding").json()
    assert guide["complete"] is True, guide
    t.within(15, 10)  # REQ-UX-HELP-12
    t.within(10, 5, since=t.first_sign_in)  # REQ-UX-HELP-10


def shown_secret(page: Page) -> str:
    """The authenticator secret shown as text next to the QR code."""
    key = page.locator(".secret code")
    expect(key).to_be_visible()
    return re.sub(r"\s+", "", key.inner_text())


# ---- the budget ---------------------------------------------------------------------


@pytest.mark.parametrize("viewport", ["phone"], indirect=True)
def test_create_account_to_the_first_push_alert(browse, viewport):
    """REQ-UX-HELP-10 and REQ-UX-HELP-12 with push, and REQ-UX-PHONE-13: the
    browser is asked once, by the tap that needs it."""
    t = Thumb(small(browse()))
    page = t.page
    page.add_init_script(FAKE_PUSH)
    sign_up_to_the_guide(t, "push@stonks-e2e.dev")
    follow_on_paper(t)
    assert page.evaluate("window.__asked") == 0, "asked before anyone wanted alerts"
    t.tap(page.get_by_role("button", name="Turn on notifications"), "Turn on notifications")
    t.tap_elsewhere("Allow, in the browser's question")
    alerts_are_on(t)
    assert page.evaluate("window.__asked") == 1


@pytest.mark.parametrize("viewport", ["phone"], indirect=True)
def test_create_account_to_the_first_telegram_alert(browse, stack: Stack, viewport):
    """REQ-UX-HELP-10 and REQ-UX-HELP-12 with Telegram: one tap opens the
    bot with the code in the link, and the page sees the link by itself."""
    from stonks.store.state import SqliteState
    from stonks.telegram.links import LinkStore

    t = Thumb(small(browse()))
    page = t.page
    sign_up_to_the_guide(t, "telegram@stonks-e2e.dev")
    follow_on_paper(t)
    panel = page.locator("app-telegram-link")
    t.tap(panel.get_by_role("button", name="Get a link code"), "Get a link code")
    start = panel.get_by_role("link", name="Open Telegram")
    expect(start).to_be_visible()
    check_screen(t.v, "onboarding-telegram-code")
    href = start.get_attribute("href") or ""
    code = re.fullmatch(rf"https://t\.me/{BOT}\?start=(\w+)", href)
    assert code is not None, href
    t.tap_elsewhere("Open Telegram")
    t.spend("telegram")
    t.tap_elsewhere("Start, in Telegram")
    with SqliteState(stack.data_dir / "state.sqlite") as state:  # what the bot does with it
        LinkStore(state).redeem(code.group(1), "7001", "robin")
    page.evaluate("window.dispatchEvent(new Event('focus'))")  # back from Telegram
    alerts_are_on(t)


@pytest.mark.parametrize("viewport", ["phone"], indirect=True)
def test_a_refused_push_question_leaves_telegram_and_email(browse, stack: Stack, viewport):
    """REQ-UX-PHONE-13: no question on any first load, and after a refusal
    the other ways are named and Telegram is right there."""
    v = small(browse())
    page = v.page
    page.add_init_script(FAKE_PUSH + "window.__answer = 'denied';")
    for path in ("/landing", "/signup", "/login"):
        v.go(path)
        page.wait_for_load_state("networkidle")
        assert page.evaluate("window.__asked") == 0, path
    v.sign_in(stack.trader)
    for path in ("/", "/welcome?step=alerts", "/notifications/settings"):
        v.go(path)
        page.wait_for_load_state("networkidle")
        assert page.evaluate("window.__asked") == 0, path
    page.get_by_role("button", name="Turn on notifications").tap()
    expect(page.get_by_text("Notifications are blocked for this site.")).to_be_visible()
    expect(page.get_by_test_id("other-ways")).to_contain_text("Telegram or email")
    expect(page.get_by_role("button", name="Turn on notifications")).to_have_count(0)
    expect(page.get_by_role("button", name="Get a link code")).to_be_visible()
    assert page.evaluate("window.__asked") == 1


# ---- the pages around it ------------------------------------------------------------


def enrol(v: Visit, person: Person) -> str:
    """A first sign-in up to the recovery codes. Returns one of them."""
    page = v.go("/login")
    page.get_by_label("Email").fill(person.email)
    page.get_by_label("Password").fill(person.password)
    page.get_by_role("button", name="Sign in").click()
    person.totp_secret = shown_secret(page)
    if not v.phone:  # a phone cannot scan its own screen
        expect(page.locator("app-qr-code svg")).to_be_visible()
    check_screen(v, "login-enrol")
    page.get_by_role("textbox", name="Code from the app").fill(person.code())
    page.get_by_role("button", name="Confirm").click()
    codes = page.locator("app-one-time-secret .codes code")
    expect(codes.first).to_be_visible()
    check_screen(v, "login-codes")
    return codes.first.inner_text().strip()


def password_step(v: Visit, person: Person) -> Page:
    page = v.go("/login")
    page.get_by_label("Email").fill(person.email)
    page.get_by_label("Password").fill(person.password)
    page.get_by_role("button", name="Sign in").click()
    return page


def test_reset_a_password_then_sign_in_with_a_recovery_code(browse, stack: Stack, viewport):
    """REQ-ACCT-UX-1, REQ-ACCT-REG-19 and REQ-QUAL-TEST-7: the authenticator
    set-up, the reset by email, and the code and recovery code screens."""
    email = f"forgetful-{viewport}@stonks-e2e.dev"
    person = stack.add_person("trader", email, f"Forgetful {viewport.title()}")
    first = small(browse())
    recovery = enrol(first, person)
    # The reset ends every session, so the first browser's next reads are refused.
    first.guard.expect_refusal(401, r"/api/", "the reset signed this browser out")

    v = small(browse())
    page = v.go("/login")
    check_screen(v, "login-password")
    page.get_by_role("link", name="Forgot your password?").click()
    expect(page.get_by_role("heading", level=1)).to_have_text("Reset your password")
    check_screen(v, "password-forgot")
    page.get_by_label("Email").fill("not an address")
    page.get_by_role("button", name="Send link").click()
    expect(page.get_by_text("Enter an email address like name@example.com.")).to_be_visible()
    expect(page.get_by_label("Email")).to_have_value("not an address")
    check_screen(v, "password-forgot-error")
    page.get_by_label("Email").fill(email)
    page.get_by_role("button", name="Send link").click()
    expect(page.get_by_text("If that email has an account, we sent a link.")).to_be_visible()
    check_screen(v, "password-forgot-sent")

    for status in (401, 403, 409):
        v.guard.expect_refusal(status, r"/api/auth/password/reset$", "it has a second factor")
    page = v.go(f"/password/reset#t={stack.email_link(email, 'reset')}")
    expect(page.get_by_role("heading", level=1)).to_have_text("Choose a new password")
    new = page.get_by_label("New password", exact=True)
    new.fill("short")
    page.get_by_role("button", name="Set password").click()
    expect(page.locator("#reset-new-error")).to_have_text("Use at least 12 characters.")
    expect(new).to_have_value("short")
    check_screen(v, "password-reset-error")
    new.fill(NEW_PASSWORD)
    page.get_by_role("button", name="Set password").click()
    code = page.get_by_label("Code from your authenticator app")
    expect(code).to_be_visible()
    expect(new).to_have_value(NEW_PASSWORD)
    check_screen(v, "password-reset-code")
    code.fill(person.code())
    page.get_by_role("button", name="Set password").click()
    expect(page.get_by_role("heading", level=1)).to_have_text("Password changed")
    check_screen(v, "password-reset-done")

    person.password = NEW_PASSWORD
    page = password_step(v, person)
    expect(page.get_by_role("textbox", name="Code")).to_be_visible()
    check_screen(v, "login-verify")
    page.get_by_role("button", name="Lost your phone? Use a recovery code").click()
    entry = page.get_by_role("textbox", name="Recovery code")
    expect(entry).to_be_visible()
    check_screen(v, "login-recovery")
    entry.fill(recovery)
    page.get_by_role("button", name="Continue").click()
    expect(page.get_by_role("heading", level=1)).to_have_text("Today")


def test_the_sign_up_errors_waiting_and_expired_link_screens(browse, viewport):
    """REQ-ACCT-REG-19 at 360 px, and REQ-UX-STATE-5 for an expired link."""
    v = small(browse())
    page = v.go("/signup")
    page.get_by_label("Email").fill("robin at home")
    page.get_by_label("Name", exact=True).fill("Robin")
    page.get_by_label("Password", exact=True).fill("short")
    # Held as long as a person holds it: an error that shows up meanwhile must
    # not move the button away from under the pointer.
    page.get_by_role("button", name="Create account").click(delay=150)
    expect(page.locator("#su-email-error")).to_be_visible()
    expect(page.locator("#su-password-error")).to_be_visible()
    expect(page.locator("#su-accept-error")).to_be_visible()
    expect(page.get_by_label("Email")).to_have_value("robin at home")
    expect(page.get_by_label("Name", exact=True)).to_have_value("Robin")
    expect(page.get_by_label("Password", exact=True)).to_have_value("short")
    check_screen(v, "signup-errors")

    page = v.go("/signup/waiting")
    expect(page.get_by_role("heading", level=1)).to_have_text("Waiting for approval")
    check_screen(v, "signup-waiting-page")

    v.guard.expect_refusal(400, r"/api/auth/signup/verify$", "not a link we sent")
    page = v.go("/signup/verify#t=this-link-is-long-gone")
    page.get_by_role("button", name="Confirm my email").click()
    expect(page.get_by_role("heading", level=1)).to_have_text("Link expired")
    expect(page.get_by_role("button", name="Send new link")).to_be_visible()
    check_screen(v, "signup-link-expired")


def test_a_no_to_new_terms_leaves_reading_signing_out_and_deleting(browse, stack: Stack, viewport):
    """REQ-ACCT-REG-6: the terms are due, and this person does not accept."""
    email = f"careful-{viewport}@stonks-e2e.dev"
    person = stack.add_person("trader", email, f"Careful {viewport.title()}", notices=False)
    v = small(browse())
    page = v.page
    enrol(v, person)
    page.get_by_label("I saved my recovery codes").check()
    page.get_by_role("button", name="Continue").click()
    heading = page.get_by_role("heading", level=1)
    expect(heading).to_have_text("Before you continue")
    expect(page.get_by_role("button", name="Sign out")).to_be_visible()
    check_screen(v, "login-consent")

    page.get_by_role("button", name="Look around without accepting").click()
    expect(heading).not_to_have_text("Before you continue")
    v.open_nav().get_by_role("link", name="Watchlists").click()
    expect(heading).to_have_text("Watchlists")
    if v.phone:
        v.open_nav().get_by_role("link", name="What's new").click()
    else:
        page.locator("button[data-account-button]").click()
        page.locator("#account-menu").get_by_role("link", name="What's new").click()
    expect(heading).to_have_text("What's new")
    page.wait_for_load_state("networkidle")
    expect(heading).to_have_text("What's new")  # reading never asks again

    # After a fresh load it asks again, and the way to delete is one tap.
    page = v.go("/")
    expect(heading).to_have_text("Before you continue")
    page.get_by_role("button", name="Delete my account").click()
    expect(page.get_by_role("button", name="Delete my account…")).to_be_visible()


def test_download_my_data_then_ask_to_delete_and_keep_the_account(browse, stack: Stack, viewport):
    """REQ-QUAL-TEST-7 (export and deletion) and REQ-UX-STATE-5: signing in
    to an account that waits for deletion asks before it keeps it."""
    email = f"leaving-{viewport}@stonks-e2e.dev"
    person = stack.add_person("trader", email, f"Leaving {viewport.title()}")
    v = small(browse())
    page = v.page
    enrol(v, person)
    page.get_by_label("I saved my recovery codes").check()
    page.get_by_role("button", name="Continue").click()
    expect(page.get_by_role("heading", level=1)).to_have_text("Get set up")

    v.guard.expect_refusal(403, r"/api/account", "a stale code asks for a fresh one")
    page = v.go("/profile")
    section = page.locator("#data")
    section.get_by_role("button", name="Download my data").click()
    ready = section.get_by_role("link", name="Download", exact=True)
    wait_with_fresh_code(v, person, ready)
    with page.expect_download() as got:
        ready.click()
    assert got.value.path().stat().st_size > 0

    section.get_by_role("button", name="Delete my account").click()
    dialog = page.get_by_role("dialog", name="Delete your account?")
    expect(dialog).to_contain_text("Sign in within 7 days to keep your account.")
    confirm = dialog.get_by_role("button", name="Delete account")
    expect(confirm).to_be_disabled()
    dialog.get_by_label("Type DELETE to confirm").fill("DELETE")
    dialog.get_by_label("Current password").fill(person.password)
    confirm.click()
    wait_with_fresh_code(v, person, page.get_by_text("Your account will be deleted in 7 days."))
    due = deletion_day(stack, email)
    assert due is not None

    # A no leaves the plan alone and signs out.
    page = password_step(v, person)
    expect(page.get_by_role("heading", level=1)).to_have_text("Keep your account?")
    expect(page.get_by_test_id("keep-account")).to_have_text(
        re.compile(r"^Your account will be deleted on .*\d.*\. Keep it\?$")
    )
    check_screen(v, "login-keep-account")
    page.get_by_role("button", name="Delete it as planned").click()
    expect(page.get_by_label("Password")).to_be_visible()
    assert deletion_day(stack, email) == due

    # A yes goes on to the code, and only the finished sign-in keeps it.
    page = password_step(v, person)
    page.get_by_role("button", name="Keep my account").click()
    page.get_by_role("textbox", name="Code").fill(person.code())
    assert deletion_day(stack, email) == due
    page.get_by_role("button", name="Continue").click()
    expect(page.get_by_role("heading", level=1)).to_have_text("Today")
    assert deletion_day(stack, email) is None


def wait_with_fresh_code(v: Visit, person: Person, done: Locator) -> None:
    """Wait for ``done``, with a fresh code first when the console asks."""
    dialog = v.page.get_by_role("dialog", name="Confirm it is you")
    expect(done.or_(dialog).first).to_be_visible(timeout=60_000)
    if dialog.is_visible():
        dialog.get_by_label("Code from your authenticator app").fill(person.code())
        dialog.get_by_role("button", name="Confirm").click()
    expect(done.first).to_be_visible(timeout=60_000)


def deletion_day(stack: Stack, email: str) -> str | None:
    from stonks.store.state import SqliteState

    with SqliteState(stack.data_dir / "state.sqlite") as state:
        return state.sql("SELECT deletion_due_at FROM users WHERE email = ?", [email])[0][0]
