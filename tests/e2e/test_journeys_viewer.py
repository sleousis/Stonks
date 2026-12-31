"""A signed-in viewer on desktop and on a phone (REQ-ACCT-ROLE-14).

A viewer reads the catalog, market data and their own data, and may paper
trade on simulated books. They may not place an order by hand, approve a
ticket, use the kill switch or run the lab (REQ-ACCT-ROLE-4). The journey
checks both halves of that rule:

- the console hides or disables every trading control and says why;
- a request forced past the console is refused by the server with 403.

The axe and phone width sweep over every page a viewer can open lives in
``test_accessibility.py`` (REQ-UX-ROLE-6).
"""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import expect

from stonks.accounts import PortfolioRepository, Scope
from stonks.accounts.users import UserRepository
from stonks.store.state import SqliteState
from tests.e2e.conftest import Visit
from tests.e2e.stack import ACTIVE_IDS, Person, Stack
from tests.e2e.test_journeys_account import fresh_person
from tests.e2e.test_journeys_ux_shell import _tickets

pytestmark = pytest.mark.e2e

#: Pages a viewer has no right to, so the navigation never offers them.
HIDDEN_NAV = (
    "Strategy Studio",
    "Lab",
    "Universes",
    "Stop and resume",
    "Dashboard",
    "People",
    "Data",
)


def viewer(stack: Stack, tag: str) -> Person:
    """A viewer of their own with a second factor, so no journey shares one."""
    return fresh_person(stack, "viewer", f"viewer-{tag}@e2e.test", f"Vera {tag.title()}")


def viewer_portfolio(stack: Stack, person: Person, name: str) -> str:
    """A simulated book the viewer owns (paper.manage lets every role have one)."""
    with SqliteState(stack.data_dir / "state.sqlite") as state:
        user = UserRepository(state).get(person.user_id)
        return PortfolioRepository(state).create(Scope.for_user(user), name=name).id


def _forced(v: Visit, method: str, path: str, body: dict) -> int:
    """A write sent straight to the API with the viewer's own cookies."""
    return v.api(method, path, data=body).status


def test_a_viewer_sees_no_trading_controls_and_a_forced_request_is_refused(browse, stack, viewport):
    person = viewer(stack, f"journey-{viewport}")
    pid = viewer_portfolio(stack, person, f"Viewer book {viewport}")
    _tickets(stack, pid, ["AAA.US"])
    v = browse(person)
    page = v.page

    # The navigation offers no page the role cannot use, and no Stop trading.
    nav = v.open_nav()
    for name in HIDDEN_NAV:
        expect(nav.get_by_role("link", name=name, exact=True)).to_have_count(0)
    expect(nav.get_by_role("link", name="Strategies", exact=True)).to_be_visible()
    page.keyboard.press("Escape")
    v.go("/")
    expect(page.get_by_role("heading", level=1)).to_be_visible()
    expect(
        page.locator("app-session-strip").get_by_role("button", name="Stop trading")
    ).to_have_count(0)
    v.check_page("viewer-today")

    # New order: the ticket reads, but Review order is off and says why.
    v.go("/orders/new")
    expect(page.get_by_role("heading", level=1)).to_have_text("New order")
    expect(page.get_by_role("button", name="Review order")).to_be_disabled()
    expect(page.locator(".permission-note").first).to_be_visible()
    v.check_page("viewer-new-order")

    # Approvals: the waiting ticket shows with no Approve and no Reject.
    v.go("/orders/approvals")
    ticket = page.locator("article.ticket")
    expect(ticket).to_have_count(1)
    expect(ticket.get_by_role("button", name="Approve", exact=True)).to_have_count(0)
    expect(ticket.get_by_role("button", name="Reject", exact=True)).to_have_count(0)
    expect(page.get_by_role("button", name="Approve all")).to_have_count(0)
    v.check_page("viewer-approvals")

    # A strategy page offers no Approve and no Retire (admins only).
    v.go(f"/strategies/{ACTIVE_IDS['AAA.US']}")
    expect(page.get_by_role("heading", level=1)).to_be_visible()
    for name in ("Approve", "Retire", "Promote"):
        expect(page.get_by_role("button", name=name, exact=True)).to_have_count(0)
    # ... but offers Paper: pretend money is open to everyone (U-02).
    follow = page.locator("app-follow-panel")
    follow.get_by_role("radio", name=re.compile("^Paper")).check()
    expect(follow.get_by_role("button", name="Follow", exact=True)).to_be_enabled()
    expect(follow.locator(".permission-note")).to_have_count(0)
    v.check_page("viewer-strategy")

    # Forced past the console, every trading write is refused with 403.
    waiting = v.api("GET", "/api/tickets").json()["items"]
    ticket_id = next(t["id"] for t in waiting if t["status"] == "awaiting_approval")
    refused = {
        "manual order": _forced(
            v,
            "POST",
            "/api/orders/manual",
            {"portfolio_id": pid, "ticker": "AAA.US", "side": "buy", "quantity": 1},
        ),
        "kill switch": _forced(v, "POST", "/api/halts/kill", {"scope": "user"}),
        "approve ticket": _forced(v, "POST", "/api/tickets/approve", {"ticket_ids": [ticket_id]}),
        "reject ticket": _forced(
            v, "POST", f"/api/tickets/{ticket_id}/reject", {"reason": "forced by a viewer"}
        ),
        "auto follow": _forced(
            v,
            "POST",
            "/api/subscriptions",
            {"strategy_id": ACTIVE_IDS["AAA.US"], "portfolio_id": pid, "mode": "auto"},
        ),
        "approve follow": _forced(
            v,
            "POST",
            "/api/subscriptions",
            {"strategy_id": ACTIVE_IDS["BBB.US"], "portfolio_id": pid, "mode": "approve"},
        ),
        "lab run": _forced(
            v,
            "POST",
            "/api/lab/runs",
            {
                "strategy": {"name": "buy_and_hold"},
                "universe": ["AAA.US"],
                "start": "2025-01-02",
                "end": "2025-06-30",
            },
        ),
    }
    assert all(status == 403 for status in refused.values()), refused

    # Nothing moved: the ticket still waits and no halt or order exists.
    still = v.api("GET", "/api/tickets").json()["items"]
    assert any(t["id"] == ticket_id and t["status"] == "awaiting_approval" for t in still), still
    orders = v.api("GET", "/api/orders?origin=manual").json()["items"]
    assert orders == [], orders
