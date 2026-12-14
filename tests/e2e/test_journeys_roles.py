"""Who sees what, through the console, on desktop and on a phone.

- A second trader never sees the first trader's portfolio, figures or name,
  on screen or in any answer the console fetched (REQ-UX-ROLE-8).
- An admin reads sums over everyone, never a person's holdings.
- A viewer asks for trader access, reads the reason when it is declined and
  can trade once it is granted (REQ-UX-ROLE-10).
- A viewer marks a notification read (REQ-NOTIF-FEED-5) and reads a halt
  with no control to stop, resume or clear it (REQ-PORT-UX-7).
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

import pytest
from playwright.sync_api import Response, expect

from stonks.production.halts import trip_halt
from stonks.store.state import SqliteState
from tests.e2e.conftest import Visit
from tests.e2e.stack import TRADER_PORTFOLIO_NAME, Person, Stack
from tests.e2e.test_journeys_account import (
    allow_step_up,
    answer_step_up_if_asked,
    fresh_person,
    toast,
)

pytestmark = pytest.mark.e2e

#: Every page that shows portfolios, money or people's names.
PERSONAL_PAGES = (
    "/",
    "/portfolios",
    "/insights",
    "/insights/risk",
    "/orders",
    "/orders/approvals",
    "/journal",
    "/ops/halts",
    "/strategies",
    "/notifications",
    "/profile",
)

NOTE = ".permission-note"


def _person(stack: Stack, role: str, tag: str, viewport: str) -> Person:
    return fresh_person(stack, role, f"{tag}-{viewport}@e2e.test", f"{tag.title()} {viewport}")


def _record_answers(v: Visit) -> list[tuple[str, str]]:
    """Every API answer the console gets from here on: (address, body)."""
    seen: list[tuple[str, str]] = []

    def keep(resp: Response) -> None:
        if "/api/" not in resp.url or "json" not in resp.headers.get("content-type", ""):
            return
        try:
            seen.append((resp.url, resp.text()))
        except Exception:  # the page moved on before the body arrived
            seen.append((resp.url, ""))

    v.page.on("requestfinished", lambda req: keep(r) if (r := req.response()) else None)
    return seen


def test_a_second_trader_never_sees_the_first_ones_portfolio_figures_or_name(
    browse, stack, viewport
):
    second = _person(stack, "trader", "second", viewport)
    private = {
        "portfolio id": stack.trader_portfolio,
        "portfolio name": TRADER_PORTFOLIO_NAME,
        "person id": stack.trader.user_id,
        "person name": "Tess Trader",
        "email": stack.trader.email,
        "figure": "4321",
        "figure on screen": "4,321",
    }
    # The first trader does see them: the names above are the real ones.
    first = browse(stack.trader)
    mine = first.api("GET", "/api/portfolios").text()
    assert stack.trader_portfolio in mine
    assert TRADER_PORTFOLIO_NAME in mine

    v = browse(second)
    answers = _record_answers(v)
    for path in PERSONAL_PAGES:
        page = v.go(path)
        expect(page.get_by_role("heading", level=1)).to_be_visible()
        page.wait_for_load_state("networkidle")
        shown = page.locator("body").inner_text()
        for what, text in private.items():
            assert text not in shown, f"{path} shows the first trader's {what}"
    assert len([body for _, body in answers if body]) > len(PERSONAL_PAGES)
    for url, body in answers:
        for what in ("portfolio id", "portfolio name", "person id", "person name", "email"):
            assert private[what] not in body, f"{url} carries the first trader's {what}"

    # Asked for by its address, the portfolio does not exist for them.
    for path in (
        f"/api/portfolios/{stack.trader_portfolio}/cash-flows",
        f"/api/portfolio?portfolio_id={stack.trader_portfolio}",
        f"/api/orders?portfolio_id={stack.trader_portfolio}",
    ):
        status = v.api("GET", path).status
        assert status in {403, 404}, f"{path} answered {status}"


def test_an_admin_reads_totals_and_never_a_persons_holdings(browse, stack, viewport):
    v = browse(stack.admin)
    answers = _record_answers(v)
    for path in ("/", "/insights", "/portfolios", "/orders"):
        page = v.go(path)
        expect(page.get_by_role("heading", level=1)).to_be_visible()
        page.wait_for_load_state("networkidle")
        shown = page.locator("body").inner_text()
        assert TRADER_PORTFOLIO_NAME not in shown, f"{path} names a trader's portfolio"
        assert "Tess Trader" not in shown, f"{path} names the trader"
    for url, body in answers:
        assert TRADER_PORTFOLIO_NAME not in body, f"{url} names a trader's portfolio"
        assert stack.trader_portfolio not in body, f"{url} carries a trader's portfolio"
    # The totals answer holds sums and counts, with no person in it.
    totals = [body for url, body in answers if "totals" in url and body]
    assert totals, "the console never asked for the totals"
    assert not any(stack.trader.user_id in body for body in totals)


def _ask_again_allowed(stack: Stack, person: Person) -> None:
    """As if the request was sent eight days ago."""
    with SqliteState(stack.data_dir / "state.sqlite") as state:
        state.execute(
            "UPDATE access_requests SET sent_at = ? WHERE user_id = ?",
            [(datetime.now(UTC) - timedelta(days=8)).isoformat(), person.user_id],
        )


def test_a_viewer_asks_for_trader_access_is_declined_then_made_a_trader(browse, stack, viewport):
    person = _person(stack, "viewer", "asker", viewport)
    name = f"Asker {viewport}"
    v = browse(person)
    page = v.go("/orders/new")
    page.locator(NOTE).get_by_role("button", name="Request trader access").first.click()

    page.locator(NOTE).get_by_role("link", name="You asked for trader access").first.click()
    section = page.locator("#access")
    expect(section).to_contain_text("Sent")
    expect(section).to_contain_text("You can ask again from")
    v.check_page("viewer-access-sent")

    # The admin is told, and finds the request above the people list.
    admin = browse(stack.admin)
    allow_step_up(admin)
    desk = admin.go("/notifications")
    expect(desk.get_by_text("Someone asks for trader access").first).to_be_visible()
    admin.go("/admin/users")
    waiting = desk.locator("app-access-requests li", has_text=name)
    expect(waiting).to_be_visible()
    admin.check_page("people-access-requests")
    waiting.get_by_role("button", name="Decline").click()
    dialog = desk.get_by_role("dialog")
    dialog.get_by_role("textbox").fill("Read the risk notice first.")
    dialog.get_by_role("button", name="Decline").click()
    answer_step_up_if_asked(admin, stack.admin, toast(desk, "is told why"))
    expect(waiting).to_have_count(0)

    page.reload()
    expect(section).to_contain_text("Declined")
    expect(section).to_contain_text("Read the risk notice first.")

    # A week later they ask once more, from the profile, and are granted.
    _ask_again_allowed(stack, person)
    v.go("/profile")
    section.get_by_role("button", name="Request trader access").click()
    expect(section).to_contain_text("Sent")
    admin.go("/admin/users")
    waiting.get_by_role("button", name="Make trader").click()
    desk.get_by_role("dialog").get_by_role("button", name="Change role").click()
    answer_step_up_if_asked(admin, stack.admin, toast(desk, f"{name} is now Trader"))
    expect(waiting).to_have_count(0)

    me = v.api("GET", "/api/auth/me").json()
    assert me["role"] == "trader", me
    assert me["access_request"]["status"] == "granted"


def test_a_viewer_marks_a_notification_read_and_cannot_touch_a_halt(browse, stack, viewport):
    person = _person(stack, "viewer", "reader", viewport)
    title = f"A signal for {viewport}"
    stack.notify(person, title, "Read me.")
    v = browse(person)
    page = v.go("/notifications")
    row = page.locator(".feed li", has_text=title)
    row.get_by_role("button", name="Mark read").click()
    expect(row.get_by_role("button", name="Mark read")).to_have_count(0)
    read = {n["title"]: n["read_at"] for n in v.api("GET", "/api/notifications").json()["items"]}
    assert read[title], "the server still has it unread"
    # The notice about this sign-in is still unread: the whole list goes at once.
    page.get_by_role("button", name="Mark all read").click()
    expect(toast(page, "Marked all read.")).to_be_visible()
    assert v.api("GET", "/api/notifications").json()["unread_count"] == 0

    # A halt on their own portfolios only, so no other journey stops trading.
    with SqliteState(stack.data_dir / "state.sqlite") as state:
        trip_halt(
            state,
            kind="kill",
            scope="user",
            user_id=person.user_id,
            reason=f"Checking the books {viewport}",
            actor="test:e2e",
        )
    page = v.go("/ops/halts")
    expect(page.locator(".halt", has_text=f"Checking the books {viewport}")).to_be_visible()
    for control in ("Stop trading", "Resume", "Clear"):
        buttons = page.locator("main").get_by_role("button", name=re.compile(f"^{control}"))
        expect(buttons).to_have_count(0)
    expect(page.locator(NOTE).last).to_contain_text("Stop trading")
    v.check_page("viewer-halts")
