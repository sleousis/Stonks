"""One broker route from the first key to Stop trading, on a phone of
360 px, in English and Greek (REQ-LEAD-BRK-9):

- a key the broker refuses says so in one plain sentence;
- a good key connects, and its account gets a portfolio;
- the first order of that portfolio is approved;
- an order the broker refuses shows the plain reason;
- Stop trading stops it, and Resume starts it again.

Every step follows the phone rules (no sideways scroll, 44 px targets,
nothing on hover only) and passes axe. The broker is the test trading
provider, so nothing here reaches a real one.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, time, timedelta
from pathlib import Path

import pytest
from playwright.sync_api import Locator, Page, expect

from stonks.connections.words import LOGIN_REFUSED
from stonks.execution.refusals import SENTENCES
from stonks.store.state import SqliteState
from tests.e2e.conftest import Visit
from tests.e2e.phone_rules import phone_problems
from tests.e2e.test_journeys_execution_phone import lift_halts_after as lift_halts_after
from tests.e2e.test_journeys_money_keys import _follow
from tests.e2e.test_journeys_ux_shell import _tickets, _trader

pytestmark = pytest.mark.e2e

WIDTH = 360
REPO = Path(__file__).resolve().parents[2]
GREEK: dict[str, str] = json.loads(
    (REPO / "web/src/app/core/i18n/el.json").read_text(encoding="utf-8")
)
BROKER = "Test trading broker (development only)"
#: What the console says of an approved order, by the account that gets it.
GOES_TO = {
    "broker": "It goes to your broker before {time}.",
    "broker_paper": "It goes to your broker's paper account before {time}.",
}


@pytest.fixture
def viewport() -> str:
    """A phone context (touch on); the journey sets its own width."""
    return "phone"


class Speaks:
    """The console's own words in one language, from its catalogue."""

    def __init__(self, language: str) -> None:
        self.language = language

    def __call__(self, text: str, **values: str) -> str:
        out = GREEK[text] if self.language == "el" else text
        for name, value in values.items():
            out = out.replace("{" + name + "}", value)
        return out

    def whole(self, text: str) -> re.Pattern[str]:
        return re.compile(f"^{re.escape(self(text))}$")


def _follows_the_rules(v: Visit, step: str) -> None:
    assert phone_problems(v.page, widths=(WIDTH,)) == [], step
    v.check_page(f"route-{step}")


def _until(v: Visit, say: Speaks, done: Locator) -> None:
    """Wait for ``done`` and give a fresh code when the console asks."""
    dialog = v.page.get_by_role("dialog", name=say("Confirm it is you"))
    expect(done.or_(dialog).first).to_be_visible(timeout=30_000)
    if dialog.is_visible():
        assert v.person is not None
        dialog.get_by_label(say("Code from your authenticator app")).fill(v.person.code())
        dialog.get_by_role("button", name=say("Confirm"), exact=True).click()
        expect(dialog).to_be_hidden()
    expect(done.first).to_be_visible(timeout=30_000)


def _connect(v: Visit, say: Speaks) -> None:
    """Type a key the broker refuses, then a good one."""
    page = v.go("/connections")
    row = page.locator("li.provider", has_text=say(BROKER))
    expect(row).to_be_visible()
    _follows_the_rules(v, f"connections-{say.language}")
    row.get_by_role("button", name=say("Connect with keys")).click()
    sheet = page.get_by_role("dialog", name=say("Connect {broker}", broker=say(BROKER)))
    key = sheet.locator("#key-fake_trading-token")
    asked = page.get_by_role("dialog", name=say("Connect {broker}?", broker=say(BROKER)))

    def send(token: str) -> None:
        key.fill(token)
        sheet.get_by_role("button", name=say("Connect"), exact=True).click()
        asked.get_by_role("button", name=say("Connect"), exact=True).click()

    v.guard.expect_refusal(422, r"/api/connections", "the broker refuses this key")
    v.guard.expect_refusal(403, r"/api/connections", "a stale code asks for a fresh one")
    send("bad-key")
    refused = page.locator(".toast", has_text=say(LOGIN_REFUSED))
    _until(v, say, refused)
    _follows_the_rules(v, f"key-refused-{say.language}")

    send(f"phone-route-{say.language}")
    page.wait_for_url(re.compile(r"/connections/[^/]+$"), timeout=30_000)


def _its_portfolio(v: Visit, say: Speaks) -> str:
    """Connecting gives the account a portfolio of its own. Returns its id."""
    page = v.page
    account = page.locator("app-account-list li.account")
    expect(account).to_have_count(1)
    expect(account.get_by_role("button", name=say("Link again"), exact=True)).to_be_visible()
    _follows_the_rules(v, f"connection-{say.language}")
    accounts = v.api("GET", f"/api/connections/{page.url.rsplit('/', 1)[1]}/accounts").json()
    [pid] = [a["portfolio_id"] for a in accounts["items"]]
    return pid


def _approve_the_first_order(v: Visit, say: Speaks) -> None:
    page = v.go("/orders/approvals")
    ticket = page.locator("article.ticket")
    expect(ticket).to_have_count(1)
    [sends_to] = [t["sends_to"] for t in v.api("GET", "/api/tickets").json()["items"]]
    _follows_the_rules(v, f"approve-{say.language}")
    v.guard.expect_refusal(403, r"/api/tickets/approve$", "a stale code asks for a fresh one")
    ticket.get_by_role("button", name=say("Approve"), exact=True).click()
    done = say("{what} is approved.").split("{what}")
    toast = page.locator(".toast", has_text=max(done, key=len).strip())
    _until(v, say, toast)
    # It names the account the order goes to, real or paper (REQ-EXEC-TKT-20).
    expect(toast.first).to_contain_text(say(GOES_TO[sends_to]).split("{time}")[0].strip())
    expect(ticket).to_have_count(0)


def _refused_order(v: Visit, pid: str) -> None:
    """An order the broker refused, as every order path writes it."""
    now = datetime.now(UTC).isoformat()
    with SqliteState(v.stack.data_dir / "state.sqlite") as state:
        state.execute(
            "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status, state,"
            " status_reason, created_at, updated_at, portfolio_id)"
            " VALUES (?, 'BBB.US', 'buy', 5, 'market', 'rejected', 'rejected', ?, ?, ?, ?)",
            [f"{pid}:refused", SENTENCES["not_enough_money"], now, now, pid],
        )


def _read_the_refusal(v: Visit, say: Speaks) -> None:
    page = v.go("/orders")
    reason = page.locator("app-order-status .reason")
    expect(reason.first).to_contain_text(say(SENTENCES["not_enough_money"]))
    _follows_the_rules(v, f"refused-order-{say.language}")


def _stop_and_resume(v: Visit, say: Speaks) -> None:
    page: Page = v.page
    strip = page.locator("app-session-strip .strip")
    page.locator("app-session-strip").get_by_role("button", name=say("Stop trading")).click()
    sheet = page.get_by_role("dialog", name=say("Stop trading"))
    expect(sheet).to_be_visible()
    _follows_the_rules(v, f"stop-{say.language}")
    sheet.get_by_role("button", name=say("Stop trading")).click()
    expect(strip).to_have_attribute("data-tone", "kill")
    _follows_the_rules(v, f"stopped-{say.language}")
    strip.get_by_role("button", name=say("Resume")).click()
    ticket = page.get_by_role("dialog", name=say("Resume trading?"))
    ticket.get_by_role("button", name=say("Resume trading")).click()
    expect(strip).to_have_attribute("data-tone", "calm")


@pytest.mark.parametrize("language", ["en", "el"])
def test_a_broker_route_works_on_a_small_phone(browse, stack, language, lift_halts_after):
    say = Speaks(language)
    v = browse(_trader(stack, f"route-phone-{language}"))
    v.page.set_viewport_size({"width": WIDTH, "height": 800})
    saved = v.api("PUT", "/api/auth/me/language", data={"language": language})
    assert saved.status == 200, saved.text()

    _connect(v, say)
    expect(v.page.locator("html")).to_have_attribute("lang", language)
    pid = _its_portfolio(v, say)
    # Past midnight UTC it is still the day before in New York, so "Send by"
    # names the weekday there: its longest form, whatever time the test runs.
    tomorrow = datetime.now(UTC).date() + timedelta(days=1)
    _tickets(stack, pid, ["AAA.US"], closes=datetime.combine(tomorrow, time(1), tzinfo=UTC))
    _follow(v, pid)  # a paper follow, so Stop trading shows for this trader (FR-06)

    _approve_the_first_order(v, say)
    _refused_order(v, pid)
    _read_the_refusal(v, say)
    _stop_and_resume(v, say)
    v.guard.assert_clean()
